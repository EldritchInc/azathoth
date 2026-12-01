"""Tests for reaching NanoGPT directly (ADR 0148).

NanoGPT is reached through a stand-in that answers its detailed listing,
`GET /api/v1/models?detailed=true`, and its OpenAI-shaped chat completions,
as its documented API does.
"""

import asyncio
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from azathoth.providers import (
    NANOGPT_API_KEY_VARIABLE,
    NANOGPT_BASE_URL,
    NANOGPT_PROVIDER,
    ModelCapability,
    ModelCatalog,
    ModelDiscoveryError,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    NanoGPTIntegration,
    NanoGPTModelDirectory,
    NanoGPTModelRegistryLoader,
    Prompt,
    ProviderModel,
    ProviderModelDirectory,
    model_metadata_from_provider_model,
)

KEY = SecretStr("test-nanogpt-key")


def model(
    identifier: str,
    *,
    name: str,
    capabilities: dict[str, bool] | None = None,
    pricing: dict[str, Any] | None = None,
    available: bool = True,
    max_output: int | None = 128_000,
) -> dict[str, Any]:
    """Return one model as NanoGPT's detailed listing writes it."""

    listed: dict[str, Any] = {
        "id": identifier,
        "object": "model",
        "created": 1790640000,
        "owned_by": identifier.split("/", 1)[0],
        "name": name,
        "context_length": 1_050_000,
        "max_output_tokens": max_output,
        "supported_service_tiers": [],
        "capabilities": capabilities
        if capabilities is not None
        else {
            "vision": True,
            "video_input": False,
            "audio_input": False,
            "reasoning": True,
            "tool_calling": True,
            "parallel_tool_calls": True,
            "structured_output": True,
            "pdf_upload": True,
            "batch_api": False,
        },
        "pricing": pricing
        if pricing is not None
        else {
            "prompt": 2,
            "completion": 10,
            "cacheReadInputPer1kTokens": 0.0001,
            "cacheWriteInputPer1kTokens": 0.0025,
            "currency": "USD",
            "unit": "per_million_tokens",
        },
    }

    if not available:
        listed["available"] = False

    return listed


LISTING = {
    "object": "list",
    "data": [
        model("openai/gpt-6.1-sol", name="GPT 6.1 Sol"),
        model(
            "meta-llama/llama-5-70b",
            name="Llama 5 70B",
            capabilities={"vision": False, "tool_calling": False},
            pricing={
                "prompt": 0.2,
                "completion": 0.6,
                "currency": "USD",
                "unit": "per_million_tokens",
            },
            max_output=None,
        ),
        model(
            "example/odd-units",
            name="Odd Units",
            pricing={"prompt": 2, "completion": 10, "currency": "USD", "unit": "per_token"},
        ),
        model("example/unpriced", name="Unpriced", pricing={}),
        model("example/paused-tee", name="Paused TEE", available=False),
    ],
}


def nanogpt(
    seen: list[httpx.Request],
    *,
    listing: httpx.Response | None = None,
) -> httpx.MockTransport:
    """Return a stand-in NanoGPT that records every request."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        if request.url.path.endswith("/models"):
            return listing if listing is not None else httpx.Response(200, json=LISTING)

        body = json.loads(request.content)

        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "choices": [{"message": {"role": "assistant", "content": "positive"}}],
                "usage": {
                    "prompt_tokens": 1000,
                    "completion_tokens": 100,
                    "total_tokens": 1100,
                    "prompt_tokens_details": {"cached_tokens": 500},
                },
            },
        )

    return httpx.MockTransport(handler)


def listed(
    seen: list[httpx.Request] | None = None,
    **kwargs: httpx.Response,
) -> dict[str, ProviderModel]:
    """Return what the directory lists, by model."""

    directory = NanoGPTModelDirectory(
        KEY, transport=nanogpt(seen if seen is not None else [], **kwargs)
    )

    return {found.model: found for found in asyncio.run(directory.models())}


#
# Discovery
#


def test_the_directory_is_nanogpts() -> None:
    directory: ProviderModelDirectory = NanoGPTModelDirectory(KEY)

    assert directory.provider == NANOGPT_PROVIDER == "nanogpt"
    assert NANOGPT_BASE_URL == "https://api.nano-gpt.com/api/v1"


def test_the_detailed_listing_is_read_with_the_key() -> None:
    seen: list[httpx.Request] = []

    listed(seen)

    (request,) = seen

    assert str(request.url) == f"{NANOGPT_BASE_URL}/models?detailed=true"
    assert request.headers["Authorization"] == "Bearer test-nanogpt-key"


def test_paused_models_are_not_listed() -> None:
    assert sorted(listed()) == [
        "example/odd-units",
        "example/unpriced",
        "meta-llama/llama-5-70b",
        "openai/gpt-6.1-sol",
    ]


def test_a_model_is_described_as_the_listing_describes_it() -> None:
    sol = listed()["openai/gpt-6.1-sol"]

    assert sol.identifier == "nanogpt/openai/gpt-6.1-sol"
    assert sol.display_name == "GPT 6.1 Sol"
    assert sol.input_modalities == {ModelModality.TEXT, ModelModality.IMAGE, ModelModality.FILE}
    assert sol.capabilities == {
        ModelCapability.VISION,
        ModelCapability.TOOL_USE,
        ModelCapability.STRUCTURED_OUTPUT,
    }
    assert sol.context_window_tokens == 1_050_000
    assert sol.maximum_output_tokens == 128_000

    llama = listed()["meta-llama/llama-5-70b"]

    assert llama.input_modalities == {ModelModality.TEXT}
    assert llama.capabilities == frozenset()
    assert llama.maximum_output_tokens is None


def test_prices_are_nanogpts_own_with_its_cache_rates_per_million() -> None:
    pricing = listed()["openai/gpt-6.1-sol"].pricing

    assert pricing is not None
    assert pricing.input_usd_per_million_tokens == 2.0
    assert pricing.output_usd_per_million_tokens == 10.0
    assert pricing.cached_input_usd_per_million_tokens == pytest.approx(0.1)
    assert pricing.cache_write_input_usd_per_million_tokens == pytest.approx(2.5)
    assert listed()["meta-llama/llama-5-70b"].pricing == ModelPricing(
        input_usd_per_million_tokens=0.2,
        output_usd_per_million_tokens=0.6,
    )


def test_a_price_in_a_unit_azathoth_does_not_know_or_with_nothing_is_no_price() -> None:
    models = listed()

    assert models["example/odd-units"].pricing is None
    assert models["example/unpriced"].pricing is None


def test_one_model_is_found_by_its_identifier() -> None:
    directory = NanoGPTModelDirectory(KEY, transport=nanogpt([]))

    found = asyncio.run(directory.model("openai/gpt-6.1-sol"))

    assert found is not None
    assert asyncio.run(directory.model("example/paused-tee")) is None


@pytest.mark.parametrize(
    "listing",
    [
        httpx.Response(500, json={"error": "unavailable"}),
        httpx.Response(200, text="<html>bad gateway</html>"),
        httpx.Response(200, json={"object": "list"}),
    ],
    ids=["refused", "not json", "no data"],
)
def test_a_listing_that_cannot_be_read_is_a_discovery_error(
    listing: httpx.Response,
) -> None:
    with pytest.raises(ModelDiscoveryError, match="NanoGPT"):
        listed(listing=listing)


#
# Running
#


def test_a_nanogpt_model_completes_through_chat_completions_at_its_own_price() -> None:
    seen: list[httpx.Request] = []
    catalog = ModelCatalog(
        models=(
            model_metadata_from_provider_model(listed()["openai/gpt-6.1-sol"]),
            ModelMetadata(provider="openrouter", model="openai/gpt-6.1-sol", display_name="T"),
        )
    )
    registry = NanoGPTModelRegistryLoader(KEY, transport=nanogpt(seen)).load_registry(catalog)

    assert registry.identifiers == ("nanogpt/openai/gpt-6.1-sol",)

    runnable = registry.get("nanogpt/openai/gpt-6.1-sol")

    assert runnable is not None

    reply = asyncio.run(runnable.complete(Prompt(text="Classify this.")))

    (request,) = seen

    assert str(request.url) == f"{NANOGPT_BASE_URL}/chat/completions"
    assert json.loads(request.content)["model"] == "openai/gpt-6.1-sol"
    assert reply.provider == "nanogpt"
    assert reply.cached_prompt_tokens == 500
    assert reply.estimated_cost_usd == pytest.approx((500 * 2.0 + 500 * 0.1 + 100 * 10.0) / 1e6)


#
# The integration
#


@pytest.mark.parametrize(
    ("environment", "enabled"),
    [
        ({NANOGPT_API_KEY_VARIABLE: "ng-key"}, True),
        ({NANOGPT_API_KEY_VARIABLE: ""}, False),
        ({}, False),
    ],
)
def test_nanogpt_is_on_when_its_key_is_set(
    environment: dict[str, str],
    enabled: bool,
) -> None:
    assert NanoGPTIntegration().enabled(environment) is enabled


def test_the_integration_reaches_nanogpt_with_its_key() -> None:
    integration = NanoGPTIntegration()

    assert integration.name == "nanogpt"
    assert integration.variables == (NANOGPT_API_KEY_VARIABLE,)
    assert integration.directory({NANOGPT_API_KEY_VARIABLE: "ng-key"}).provider == "nanogpt"

    with pytest.raises(ValueError, match="NanoGPT is off"):
        integration.directory({})
