"""Tests that cached prompt tokens are recorded and priced at their own rate."""

import asyncio
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from azathoth.providers import (
    ModelPricing,
    ModelResponse,
    OpenAICompatibleConfiguration,
    OpenAICompatibleLanguageModel,
    OpenRouterConfiguration,
    OpenRouterLanguageModel,
    Prompt,
    ProviderModel,
    estimated_cost,
)

PRICE = ModelPricing(
    input_usd_per_million_tokens=2.0,
    output_usd_per_million_tokens=8.0,
)

CACHED_PRICE = ModelPricing(
    input_usd_per_million_tokens=2.0,
    output_usd_per_million_tokens=8.0,
    cached_input_usd_per_million_tokens=0.2,
)


def response(
    **changes: Any,
) -> ModelResponse:
    """Return a model response, with any field changed."""

    fields: dict[str, Any] = {
        "text": "positive",
        "provider": "example",
        "model": "model-1",
        "prompt_tokens": 1000,
        "completion_tokens": 250,
        "total_tokens": 1250,
        "latency_ms": 12,
        "estimated_cost_usd": None,
    }
    fields.update(changes)

    return ModelResponse(**fields)


def completion(
    usage: dict[str, Any],
) -> httpx.MockTransport:
    """Return a transport that answers every request with one completion using `usage`."""

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "model-1",
                "choices": [{"message": {"role": "assistant", "content": "positive"}}],
                "usage": usage,
            },
            request=request,
        )

    return httpx.MockTransport(handler)


#
# Prices
#


def test_a_price_without_a_cached_rate_serializes_as_it_always_did() -> None:
    assert PRICE.model_dump() == {
        "input_usd_per_million_tokens": 2.0,
        "output_usd_per_million_tokens": 8.0,
    }
    assert "cached" not in PRICE.model_dump_json(exclude_none=False)


def test_a_price_with_a_cached_rate_says_it() -> None:
    assert CACHED_PRICE.model_dump()["cached_input_usd_per_million_tokens"] == 0.2


def test_a_cached_rate_is_never_negative() -> None:
    with pytest.raises(ValidationError):
        ModelPricing(
            input_usd_per_million_tokens=1.0,
            output_usd_per_million_tokens=1.0,
            cached_input_usd_per_million_tokens=-0.1,
        )


def test_a_models_fingerprint_does_not_change_for_a_price_without_a_cached_rate() -> None:
    model = ProviderModel(
        provider="example",
        model="model-1",
        display_name="Model 1",
        pricing=PRICE,
    )

    assert "cached" not in model.model_dump_json(exclude_none=False)
    assert json.loads(model.model_dump_json())["pricing"] == {
        "input_usd_per_million_tokens": 2.0,
        "output_usd_per_million_tokens": 8.0,
    }


#
# Responses
#


def test_a_response_with_no_cached_tokens_serializes_as_it_always_did() -> None:
    plain = response()

    assert plain.cached_prompt_tokens == 0
    assert "cached_prompt_tokens" not in plain.model_dump()
    assert "cached_prompt_tokens" not in plain.model_dump_json()


def test_a_response_with_cached_tokens_says_how_many() -> None:
    cached = response(cached_prompt_tokens=800)

    assert cached.model_dump()["cached_prompt_tokens"] == 800
    assert ModelResponse.model_validate_json(cached.model_dump_json()) == cached


@pytest.mark.parametrize("cached", [-1, 1001])
def test_cached_tokens_are_some_of_the_prompts_tokens(
    cached: int,
) -> None:
    with pytest.raises(ValidationError):
        response(cached_prompt_tokens=cached)


#
# Pricing a call
#


def test_cached_tokens_are_priced_at_the_cached_rate() -> None:
    cost = estimated_cost(
        CACHED_PRICE,
        prompt_tokens=1000,
        completion_tokens=250,
        cached_prompt_tokens=800,
    )

    assert cost == pytest.approx((200 * 2.0 + 800 * 0.2 + 250 * 8.0) / 1_000_000)


def test_cached_tokens_without_a_cached_rate_are_priced_in_full() -> None:
    cost = estimated_cost(
        PRICE,
        prompt_tokens=1000,
        completion_tokens=250,
        cached_prompt_tokens=800,
    )

    assert cost == pytest.approx((1000 * 2.0 + 250 * 8.0) / 1_000_000)


def test_more_cached_tokens_than_prompt_tokens_cannot_be_priced() -> None:
    with pytest.raises(ValueError, match="cached or written"):
        estimated_cost(CACHED_PRICE, prompt_tokens=10, completion_tokens=0, cached_prompt_tokens=11)


#
# Providers
#


def test_an_openai_shaped_reply_says_and_prices_its_cached_tokens() -> None:
    model = OpenAICompatibleLanguageModel(
        OpenAICompatibleConfiguration(base_url="https://api.example.test/v1"),
        provider="example",
        model="model-1",
        pricing=CACHED_PRICE,
        transport=completion(
            {
                "prompt_tokens": 1000,
                "completion_tokens": 250,
                "total_tokens": 1250,
                "prompt_tokens_details": {"cached_tokens": 800},
            }
        ),
    )

    reply = asyncio.run(model.complete(Prompt(text="Classify this.")))

    assert reply.cached_prompt_tokens == 800
    assert reply.estimated_cost_usd == pytest.approx(
        (200 * 2.0 + 800 * 0.2 + 250 * 8.0) / 1_000_000
    )
    assert reply.cost_basis == "estimated"


@pytest.mark.parametrize(
    "details",
    [None, {}, {"cached_tokens": None}],
    ids=["null", "empty", "null count"],
)
def test_an_openai_shaped_reply_without_a_cached_count_has_none_cached(
    details: dict[str, Any] | None,
) -> None:
    model = OpenAICompatibleLanguageModel(
        OpenAICompatibleConfiguration(base_url="https://api.example.test/v1"),
        provider="example",
        model="model-1",
        transport=completion(
            {"prompt_tokens": 10, "completion_tokens": 5, "prompt_tokens_details": details}
        ),
    )

    assert asyncio.run(model.complete(Prompt(text="Classify this."))).cached_prompt_tokens == 0


def test_openrouter_says_how_many_tokens_it_read_from_cache() -> None:
    model = OpenRouterLanguageModel(
        OpenRouterConfiguration(
            api_key=SecretStr("test-openrouter-key"),
            base_url="https://openrouter.test/api/v1",
        ),
        "model-1",
        transport=completion(
            {
                "prompt_tokens": 1000,
                "completion_tokens": 250,
                "total_tokens": 1250,
                "cost": 0.0021,
                "prompt_tokens_details": {"cached_tokens": 600},
            }
        ),
    )

    reply = asyncio.run(model.complete(Prompt(text="Classify this.")))

    assert reply.cached_prompt_tokens == 600
    assert reply.estimated_cost_usd == 0.0021
    assert reply.cost_basis == "billed"
