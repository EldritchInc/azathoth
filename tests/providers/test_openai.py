"""Tests for reaching OpenAI directly (ADR 0148).

OpenAI is reached through a stand-in that answers `GET /v1/models` and
`POST /v1/chat/completions` as its documented API does.
"""

import asyncio
import json

import httpx
import pytest

from azathoth.providers import (
    OPENAI_API_KEY_VARIABLE,
    OPENAI_BASE_URL,
    OPENAI_PROVIDER,
    ModelCatalog,
    ModelDiscoveryError,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    OpenAIIntegration,
    OpenAIModelDirectory,
    OpenAIModelRegistryLoader,
    Prompt,
    ProviderModel,
    ProviderModelDirectory,
    model_metadata_from_provider_model,
    openai_chats,
    openai_configuration,
)

CONFIGURATION = openai_configuration("test-openai-key")

LISTED = [
    "gpt-5.5",
    "gpt-5.5-mini",
    "o5",
    "chatgpt-5-latest",
    "text-embedding-3-small",
    "tts-1-hd",
    "whisper-1",
    "dall-e-3",
    "gpt-image-2",
    "omni-moderation-latest",
    "text-moderation-stable",
    "gpt-5-realtime",
    "gpt-5-realtime-preview-2026-06-01",
    "gpt-5-transcribe",
    "gpt-5-mini-tts",
    "gpt-5-audio-preview",
    "babbage-002",
    "davinci-002",
]

CHATS = ["chatgpt-5-latest", "gpt-5.5", "gpt-5.5-mini", "o5"]


def openai(
    seen: list[httpx.Request],
    *,
    listing: httpx.Response | None = None,
) -> httpx.MockTransport:
    """Return a stand-in OpenAI that records every request."""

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
                        {"id": name, "object": "model", "created": 1, "owned_by": "openai"}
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
                    "prompt_tokens_details": {"cached_tokens": 600},
                },
            },
        )

    return httpx.MockTransport(handler)


def listed(
    seen: list[httpx.Request] | None = None,
    **kwargs: httpx.Response,
) -> dict[str, ProviderModel]:
    """Return what the directory lists, by model."""

    directory = OpenAIModelDirectory(
        CONFIGURATION,
        transport=openai(seen if seen is not None else [], **kwargs),
    )

    return {model.model: model for model in asyncio.run(directory.models())}


#
# Which models chat
#


@pytest.mark.parametrize("name", CHATS)
def test_a_chat_model_is_one(
    name: str,
) -> None:
    assert openai_chats(name)


@pytest.mark.parametrize("name", sorted(set(LISTED) - set(CHATS)))
def test_a_model_of_a_family_that_does_not_chat_is_not_one(
    name: str,
) -> None:
    assert not openai_chats(name)


#
# Discovery
#


def test_the_directory_is_openais() -> None:
    directory: ProviderModelDirectory = OpenAIModelDirectory(CONFIGURATION)

    assert directory.provider == OPENAI_PROVIDER == "openai"
    assert CONFIGURATION.base_url == OPENAI_BASE_URL == "https://api.openai.com/v1"


def test_the_listing_is_read_with_the_key() -> None:
    seen: list[httpx.Request] = []

    listed(seen)

    (request,) = seen

    assert str(request.url) == f"{OPENAI_BASE_URL}/models"
    assert request.headers["Authorization"] == "Bearer test-openai-key"


def test_models_that_chat_and_models_that_embed_are_listed() -> None:
    models = listed()

    assert sorted(models) == sorted([*CHATS, "text-embedding-3-small"])
    assert models["text-embedding-3-small"].output_modalities == {ModelModality.EMBEDDINGS}


def test_a_model_is_named_and_described_only_as_far_as_the_listing_says() -> None:
    model = listed()["gpt-5.5"]

    assert model.identifier == "openai/gpt-5.5"
    assert model.display_name == "gpt-5.5"
    assert model.input_modalities == {ModelModality.TEXT}
    assert model.output_modalities == {ModelModality.TEXT}
    assert model.capabilities == frozenset()
    assert model.context_window_tokens is None
    assert model.pricing is None


def test_one_model_is_found_by_its_identifier() -> None:
    directory = OpenAIModelDirectory(CONFIGURATION, transport=openai([]))

    found = asyncio.run(directory.model("o5"))

    assert found is not None
    assert found.identifier == "openai/o5"
    assert asyncio.run(directory.model("whisper-1")) is None


@pytest.mark.parametrize(
    "listing",
    [
        httpx.Response(401, json={"error": {"message": "Incorrect API key"}}),
        httpx.Response(200, text="<html>bad gateway</html>"),
        httpx.Response(200, json={"object": "list"}),
    ],
    ids=["refused", "not json", "no data"],
)
def test_a_listing_that_cannot_be_read_is_a_discovery_error(
    listing: httpx.Response,
) -> None:
    with pytest.raises(ModelDiscoveryError, match="OpenAI"):
        listed(listing=listing)


#
# Running
#


def test_an_openai_model_completes_through_chat_completions_at_its_declared_price() -> None:
    seen: list[httpx.Request] = []
    model = listed()["gpt-5.5"]
    priced = model.model_copy(
        update={
            "pricing": ModelPricing(
                input_usd_per_million_tokens=2.0,
                output_usd_per_million_tokens=8.0,
                cached_input_usd_per_million_tokens=0.5,
            )
        }
    )
    catalog = ModelCatalog(
        models=(
            model_metadata_from_provider_model(priced),
            ModelMetadata(provider="openrouter", model="openai/gpt-5.5", display_name="Test"),
        )
    )
    registry = OpenAIModelRegistryLoader(CONFIGURATION, transport=openai(seen)).load_registry(
        catalog
    )

    assert registry.identifiers == ("openai/gpt-5.5",)

    runnable = registry.get("openai/gpt-5.5")

    assert runnable is not None

    reply = asyncio.run(runnable.complete(Prompt(text="Classify this.")))

    (request,) = seen

    assert str(request.url) == f"{OPENAI_BASE_URL}/chat/completions"
    assert json.loads(request.content)["model"] == "gpt-5.5"
    assert reply.provider == "openai"
    assert reply.cached_prompt_tokens == 600
    assert reply.estimated_cost_usd == pytest.approx((400 * 2.0 + 600 * 0.5 + 100 * 8.0) / 1e6)


#
# The integration
#


@pytest.mark.parametrize(
    ("environment", "enabled"),
    [
        ({OPENAI_API_KEY_VARIABLE: "sk-example"}, True),
        ({OPENAI_API_KEY_VARIABLE: ""}, False),
        ({}, False),
    ],
)
def test_openai_is_on_when_its_key_is_set(
    environment: dict[str, str],
    enabled: bool,
) -> None:
    assert OpenAIIntegration().enabled(environment) is enabled


def test_the_integration_reaches_openai_with_its_key() -> None:
    integration = OpenAIIntegration()

    assert integration.name == "openai"
    assert integration.variables == (OPENAI_API_KEY_VARIABLE,)
    assert integration.directory({OPENAI_API_KEY_VARIABLE: "sk-example"}).provider == "openai"

    with pytest.raises(ValueError, match="OpenAI is off"):
        integration.directory({})
