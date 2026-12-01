"""Tests for reaching xAI directly (ADR 0148).

xAI is reached through a stand-in that answers `GET /v1/models` and
`POST /v1/chat/completions` in OpenAI's shape, as xAI's API does.
"""

import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr

from azathoth.providers import (
    XAI_API_KEY_VARIABLE,
    XAI_BASE_URL,
    XAI_PROVIDER,
    ModelCatalog,
    ModelDiscoveryError,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    Prompt,
    ProviderModel,
    ProviderModelDirectory,
    XAIIntegration,
    XAIModelDirectory,
    XAIModelRegistryLoader,
    model_metadata_from_provider_model,
    xai_chats,
)

KEY = SecretStr("test-xai-key")

LISTED = [
    "grok-5",
    "grok-5-fast-reasoning",
    "grok-code-fast-2",
    "grok-imagine-image",
    "grok-imagine-video",
    "grok-2-image-1212",
]

CHATS = ["grok-5", "grok-5-fast-reasoning", "grok-code-fast-2"]


def xai(
    seen: list[httpx.Request],
    *,
    listing: httpx.Response | None = None,
) -> httpx.MockTransport:
    """Return a stand-in xAI that records every request."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        if request.url.path.endswith("/models"):
            if listing is not None:
                return listing

            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {"id": name, "object": "model", "created": 1, "owned_by": "xai"}
                        for name in LISTED
                    ],
                },
            )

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
                    "prompt_tokens_details": {"cached_tokens": 800},
                },
            },
        )

    return httpx.MockTransport(handler)


def listed(
    seen: list[httpx.Request] | None = None,
    **kwargs: httpx.Response,
) -> dict[str, ProviderModel]:
    """Return what the directory lists, by model."""

    directory = XAIModelDirectory(KEY, transport=xai(seen if seen is not None else [], **kwargs))

    return {found.model: found for found in asyncio.run(directory.models())}


@pytest.mark.parametrize("name", CHATS)
def test_a_grok_model_chats(
    name: str,
) -> None:
    assert xai_chats(name)


@pytest.mark.parametrize("name", sorted(set(LISTED) - set(CHATS)))
def test_a_model_that_draws_or_films_does_not(
    name: str,
) -> None:
    assert not xai_chats(name)


def test_the_directory_is_xais() -> None:
    directory: ProviderModelDirectory = XAIModelDirectory(KEY)

    assert directory.provider == XAI_PROVIDER == "xai"
    assert XAI_BASE_URL == "https://api.x.ai/v1"


def test_the_listing_is_read_with_the_key() -> None:
    seen: list[httpx.Request] = []

    listed(seen)

    (request,) = seen

    assert str(request.url) == f"{XAI_BASE_URL}/models"
    assert request.headers["Authorization"] == "Bearer test-xai-key"


def test_only_models_that_chat_are_listed_as_text_models_with_no_price_of_their_own() -> None:
    models = listed()

    assert sorted(models) == CHATS
    assert models["grok-5"].identifier == "xai/grok-5"
    assert models["grok-5"].input_modalities == {ModelModality.TEXT}
    assert all(found.pricing is None for found in models.values())


def test_one_model_is_found_by_its_identifier() -> None:
    directory = XAIModelDirectory(KEY, transport=xai([]))

    found = asyncio.run(directory.model("grok-5"))

    assert found is not None
    assert asyncio.run(directory.model("grok-imagine-image")) is None


@pytest.mark.parametrize(
    "listing",
    [
        httpx.Response(400, json={"error": "Incorrect API key provided"}),
        httpx.Response(200, text="<html>bad gateway</html>"),
        httpx.Response(200, json={"object": "list"}),
    ],
    ids=["refused", "not json", "no data"],
)
def test_a_listing_that_cannot_be_read_is_a_discovery_error(
    listing: httpx.Response,
) -> None:
    with pytest.raises(ModelDiscoveryError, match="xAI"):
        listed(listing=listing)


def test_a_grok_model_completes_through_chat_completions_with_cached_tokens_priced_apart() -> None:
    seen: list[httpx.Request] = []
    found = listed()["grok-5"].model_copy(
        update={
            "pricing": ModelPricing(
                input_usd_per_million_tokens=3.0,
                output_usd_per_million_tokens=15.0,
                cached_input_usd_per_million_tokens=0.75,
            )
        }
    )
    catalog = ModelCatalog(
        models=(
            model_metadata_from_provider_model(found),
            ModelMetadata(provider="openrouter", model="x-ai/grok-5", display_name="T"),
        )
    )
    registry = XAIModelRegistryLoader(KEY, transport=xai(seen)).load_registry(catalog)

    assert registry.identifiers == ("xai/grok-5",)

    runnable = registry.get("xai/grok-5")

    assert runnable is not None

    reply = asyncio.run(runnable.complete(Prompt(text="Classify this.")))

    assert str(seen[0].url) == f"{XAI_BASE_URL}/chat/completions"
    assert reply.provider == "xai"
    assert reply.cached_prompt_tokens == 800
    assert reply.estimated_cost_usd == pytest.approx((200 * 3.0 + 800 * 0.75 + 100 * 15.0) / 1e6)


@pytest.mark.parametrize(
    ("environment", "enabled"),
    [({XAI_API_KEY_VARIABLE: "xai-key"}, True), ({XAI_API_KEY_VARIABLE: ""}, False), ({}, False)],
)
def test_xai_is_on_when_its_key_is_set(
    environment: dict[str, str],
    enabled: bool,
) -> None:
    assert XAIIntegration().enabled(environment) is enabled


def test_the_integration_reaches_xai_with_its_key() -> None:
    integration = XAIIntegration()

    assert integration.name == "xai"
    assert integration.variables == (XAI_API_KEY_VARIABLE,)
    assert integration.directory({XAI_API_KEY_VARIABLE: "xai-key"}).provider == "xai"

    with pytest.raises(ValueError, match="xAI is off"):
        integration.directory({})
