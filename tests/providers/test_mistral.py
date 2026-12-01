"""Tests for reaching Mistral directly (ADR 0148).

Mistral is reached through a stand-in that answers `GET /v1/models` and
`POST /v1/chat/completions` as its documented API does.
"""

import asyncio
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from azathoth.providers import (
    MISTRAL_API_KEY_VARIABLE,
    MISTRAL_BASE_URL,
    MISTRAL_PROVIDER,
    MistralIntegration,
    MistralModelDirectory,
    MistralModelRegistryLoader,
    ModelCapability,
    ModelCatalog,
    ModelDiscoveryError,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    Prompt,
    ProviderModel,
    ProviderModelDirectory,
    model_metadata_from_provider_model,
)

KEY = SecretStr("test-mistral-key")


def model(
    identifier: str,
    *,
    name: str | None = None,
    chat: bool = True,
    vision: bool = False,
    tools: bool = True,
    context: int | None = 131_072,
) -> dict[str, Any]:
    """Return one model as Mistral's listing writes it."""

    listed: dict[str, Any] = {
        "id": identifier,
        "object": "model",
        "created": 1,
        "owned_by": "mistralai",
        "capabilities": {
            "completion_chat": chat,
            "completion_fim": False,
            "function_calling": tools,
            "fine_tuning": False,
            "vision": vision,
            "classification": False,
        },
        "aliases": [],
        "deprecation": None,
        "type": "base",
    }

    if name is not None:
        listed["name"] = name

    if context is not None:
        listed["max_context_length"] = context

    return listed


LISTING = {
    "object": "list",
    "data": [
        model("mistral-large-latest", name="Mistral Large", vision=True),
        model("ministral-8b-latest", name="Ministral 8B", tools=False, context=0),
        model("mistral-embed", name="Mistral Embed", chat=False, tools=False, context=8192),
        model("codestral-latest", context=None),
    ],
}


def mistral(
    seen: list[httpx.Request],
    *,
    listing: httpx.Response | None = None,
) -> httpx.MockTransport:
    """Return a stand-in Mistral that records every request."""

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
                "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100},
            },
        )

    return httpx.MockTransport(handler)


def listed(
    seen: list[httpx.Request] | None = None,
    **kwargs: httpx.Response,
) -> dict[str, ProviderModel]:
    """Return what the directory lists, by model."""

    directory = MistralModelDirectory(
        KEY, transport=mistral(seen if seen is not None else [], **kwargs)
    )

    return {found.model: found for found in asyncio.run(directory.models())}


#
# Discovery
#


def test_the_directory_is_mistrals() -> None:
    directory: ProviderModelDirectory = MistralModelDirectory(KEY)

    assert directory.provider == MISTRAL_PROVIDER == "mistral"
    assert MISTRAL_BASE_URL == "https://api.mistral.ai/v1"


def test_the_listing_is_read_with_the_key() -> None:
    seen: list[httpx.Request] = []

    listed(seen)

    (request,) = seen

    assert str(request.url) == f"{MISTRAL_BASE_URL}/models"
    assert request.headers["Authorization"] == "Bearer test-mistral-key"


def test_models_that_chat_and_models_that_embed_are_listed() -> None:
    models = listed()

    assert sorted(models) == [
        "codestral-latest",
        "ministral-8b-latest",
        "mistral-embed",
        "mistral-large-latest",
    ]
    assert models["mistral-embed"].output_modalities == {ModelModality.EMBEDDINGS}


def test_a_model_is_described_as_the_listing_describes_it() -> None:
    models = listed()
    large = models["mistral-large-latest"]

    assert large.identifier == "mistral/mistral-large-latest"
    assert large.display_name == "Mistral Large"
    assert large.input_modalities == {ModelModality.TEXT, ModelModality.IMAGE}
    assert large.capabilities == {ModelCapability.TOOL_USE, ModelCapability.VISION}
    assert large.context_window_tokens == 131_072
    assert large.pricing is None

    small = models["ministral-8b-latest"]

    assert small.input_modalities == {ModelModality.TEXT}
    assert small.capabilities == frozenset()
    assert small.context_window_tokens is None

    assert models["codestral-latest"].display_name == "codestral-latest"
    assert models["codestral-latest"].context_window_tokens is None


def test_one_model_is_found_by_its_identifier() -> None:
    directory = MistralModelDirectory(KEY, transport=mistral([]))

    found = asyncio.run(directory.model("codestral-latest"))

    assert found is not None
    assert found.identifier == "mistral/codestral-latest"
    embedding = asyncio.run(directory.model("mistral-embed"))

    assert embedding is not None
    assert embedding.output_modalities == {ModelModality.EMBEDDINGS}


@pytest.mark.parametrize(
    "listing",
    [
        httpx.Response(401, json={"message": "Unauthorized"}),
        httpx.Response(200, text="<html>bad gateway</html>"),
        httpx.Response(200, json={"object": "list"}),
    ],
    ids=["refused", "not json", "no data"],
)
def test_a_listing_that_cannot_be_read_is_a_discovery_error(
    listing: httpx.Response,
) -> None:
    with pytest.raises(ModelDiscoveryError, match="Mistral"):
        listed(listing=listing)


#
# Running
#


def test_a_mistral_model_completes_through_chat_completions_at_its_declared_price() -> None:
    seen: list[httpx.Request] = []
    found = listed()["mistral-large-latest"].model_copy(
        update={
            "pricing": ModelPricing(
                input_usd_per_million_tokens=2.0,
                output_usd_per_million_tokens=6.0,
            )
        }
    )
    catalog = ModelCatalog(
        models=(
            model_metadata_from_provider_model(found),
            ModelMetadata(provider="openrouter", model="mistralai/large", display_name="T"),
        )
    )
    registry = MistralModelRegistryLoader(KEY, transport=mistral(seen)).load_registry(catalog)

    assert registry.identifiers == ("mistral/mistral-large-latest",)

    runnable = registry.get("mistral/mistral-large-latest")

    assert runnable is not None

    reply = asyncio.run(runnable.complete(Prompt(text="Classify this.")))

    (request,) = seen

    assert str(request.url) == f"{MISTRAL_BASE_URL}/chat/completions"
    assert json.loads(request.content)["model"] == "mistral-large-latest"
    assert reply.provider == "mistral"
    assert reply.estimated_cost_usd == pytest.approx((1000 * 2.0 + 100 * 6.0) / 1e6)


#
# The integration
#


@pytest.mark.parametrize(
    ("environment", "enabled"),
    [
        ({MISTRAL_API_KEY_VARIABLE: "ms-key"}, True),
        ({MISTRAL_API_KEY_VARIABLE: ""}, False),
        ({}, False),
    ],
)
def test_mistral_is_on_when_its_key_is_set(
    environment: dict[str, str],
    enabled: bool,
) -> None:
    assert MistralIntegration().enabled(environment) is enabled


def test_the_integration_reaches_mistral_with_its_key() -> None:
    integration = MistralIntegration()

    assert integration.name == "mistral"
    assert integration.variables == (MISTRAL_API_KEY_VARIABLE,)
    assert integration.directory({MISTRAL_API_KEY_VARIABLE: "ms-key"}).provider == "mistral"

    with pytest.raises(ValueError, match="Mistral is off"):
        integration.directory({})
