"""Tests that tokens written to a provider's cache are priced at their own rate (ADR 0146)."""

import asyncio
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from azathoth.providers import (
    AI_GATEWAY_BASE_URL,
    AIGatewayModelDirectory,
    ModelPricing,
    ModelResponse,
    OpenAICompatibleConfiguration,
    ProviderModel,
    estimated_cost,
)

PRICE = ModelPricing(
    input_usd_per_million_tokens=3.0,
    output_usd_per_million_tokens=15.0,
    cached_input_usd_per_million_tokens=0.3,
    cache_write_input_usd_per_million_tokens=3.75,
)


def response(
    **changes: Any,
) -> ModelResponse:
    """Return a model response, with any field changed."""

    fields: dict[str, Any] = {
        "text": "positive",
        "provider": "anthropic",
        "model": "claude-sonnet-5",
        "prompt_tokens": 10_000,
        "completion_tokens": 500,
        "total_tokens": 10_500,
        "latency_ms": 12,
        "estimated_cost_usd": None,
    }
    fields.update(changes)

    return ModelResponse(**fields)


#
# Prices
#


def test_a_price_without_a_write_rate_serializes_as_it_always_did() -> None:
    plain = ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0)

    assert plain.model_dump() == {
        "input_usd_per_million_tokens": 3.0,
        "output_usd_per_million_tokens": 15.0,
    }
    assert "write" not in plain.model_dump_json(exclude_none=False)


def test_a_price_with_a_write_rate_says_it() -> None:
    assert PRICE.model_dump()["cache_write_input_usd_per_million_tokens"] == 3.75
    assert ModelPricing.model_validate_json(PRICE.model_dump_json()) == PRICE


def test_a_write_rate_is_never_negative() -> None:
    with pytest.raises(ValidationError):
        ModelPricing(
            input_usd_per_million_tokens=1.0,
            output_usd_per_million_tokens=1.0,
            cache_write_input_usd_per_million_tokens=-1.0,
        )


def test_a_models_fingerprint_does_not_change_for_a_price_without_a_write_rate() -> None:
    model = ProviderModel(
        provider="example",
        model="model-1",
        display_name="Model 1",
        pricing=ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0),
    )

    assert "write" not in model.model_dump_json(exclude_none=False)


#
# Responses
#


def test_a_response_with_no_tokens_written_serializes_as_it_always_did() -> None:
    plain = response()

    assert plain.cache_write_prompt_tokens == 0
    assert "cache_write_prompt_tokens" not in plain.model_dump()


def test_a_response_with_tokens_written_says_how_many() -> None:
    written = response(cached_prompt_tokens=2_000, cache_write_prompt_tokens=6_000)

    assert written.model_dump()["cache_write_prompt_tokens"] == 6_000
    assert ModelResponse.model_validate_json(written.model_dump_json()) == written


@pytest.mark.parametrize(
    ("cached", "written"),
    [(0, -1), (0, 10_001), (5_000, 5_001)],
    ids=["negative", "more than the prompt", "more than the prompt with those cached"],
)
def test_tokens_cached_and_written_are_some_of_the_prompts_tokens(
    cached: int,
    written: int,
) -> None:
    with pytest.raises(ValidationError):
        response(cached_prompt_tokens=cached, cache_write_prompt_tokens=written)


#
# Pricing a call
#


def test_tokens_written_are_priced_at_the_write_rate() -> None:
    cost = estimated_cost(
        PRICE,
        prompt_tokens=10_000,
        completion_tokens=500,
        cached_prompt_tokens=2_000,
        cache_write_prompt_tokens=6_000,
    )

    assert cost == pytest.approx(
        (2_000 * 3.0 + 2_000 * 0.3 + 6_000 * 3.75 + 500 * 15.0) / 1_000_000
    )


def test_tokens_written_without_a_write_rate_are_priced_in_full() -> None:
    price = ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0)

    cost = estimated_cost(
        price,
        prompt_tokens=10_000,
        completion_tokens=500,
        cache_write_prompt_tokens=6_000,
    )

    assert cost == pytest.approx((10_000 * 3.0 + 500 * 15.0) / 1_000_000)


def test_more_tokens_cached_and_written_than_prompt_tokens_cannot_be_priced() -> None:
    with pytest.raises(ValueError, match="cached or written"):
        estimated_cost(
            PRICE,
            prompt_tokens=10,
            completion_tokens=0,
            cached_prompt_tokens=6,
            cache_write_prompt_tokens=5,
        )


#
# The AI Gateway's catalog
#


def test_the_gateway_catalog_gives_the_write_rate() -> None:
    catalog = {
        "object": "list",
        "data": [
            {
                "id": "anthropic/claude-sonnet-5",
                "name": "Claude Sonnet 5",
                "type": "language",
                "pricing": {
                    "input": "0.000003",
                    "output": "0.000015",
                    "input_cache_read": "0.0000003",
                    "input_cache_write": "0.00000375",
                },
            }
        ],
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=catalog)

    directory = AIGatewayModelDirectory(
        OpenAICompatibleConfiguration(base_url=AI_GATEWAY_BASE_URL, api_key=SecretStr("key")),
        transport=httpx.MockTransport(handler),
    )

    (model,) = asyncio.run(directory.models())

    assert model.pricing is not None
    assert model.pricing.cache_write_input_usd_per_million_tokens == pytest.approx(3.75)
    recorded = json.loads(model.model_dump_json())["pricing"]

    assert recorded["cache_write_input_usd_per_million_tokens"] == pytest.approx(3.75)
