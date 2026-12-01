"""Tests for reaching Google's Gemini models directly (ADR 0148).

Google is reached through a stand-in that answers its own listing,
`GET /v1beta/models`, and its OpenAI-compatible chat completions, as its
documented API does.
"""

import asyncio
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from azathoth.providers import (
    GEMINI_API_KEY_VARIABLE,
    GOOGLE_BASE_URL,
    GOOGLE_OPENAI_BASE_URL,
    GOOGLE_PROVIDER,
    GoogleIntegration,
    GoogleModelDirectory,
    GoogleModelRegistryLoader,
    ModelCatalog,
    ModelDiscoveryError,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    Prompt,
    ProviderModel,
    ProviderModelDirectory,
    google_chats,
    model_metadata_from_provider_model,
)


def model(
    name: str,
    *,
    display: str,
    methods: list[str] | None = None,
    input_limit: int | None = 1_048_576,
    output_limit: int | None = 65_536,
) -> dict[str, Any]:
    """Return one model as Google's listing writes it."""

    listed: dict[str, Any] = {
        "name": f"models/{name}",
        "version": "001",
        "displayName": display,
        "supportedGenerationMethods": methods
        if methods is not None
        else ["generateContent", "countTokens", "createCachedContent"],
    }

    if input_limit is not None:
        listed["inputTokenLimit"] = input_limit

    if output_limit is not None:
        listed["outputTokenLimit"] = output_limit

    return listed


PAGES = [
    {
        "models": [
            model("gemini-3.1-pro", display="Gemini 3.1 Pro"),
            model("gemini-3-flash", display="Gemini 3 Flash", output_limit=None),
            model("gemini-embedding-002", display="Gemini Embedding", methods=["embedContent"]),
        ],
        "nextPageToken": "page-2",
    },
    {
        "models": [
            model("gemini-3-flash-preview-tts", display="Gemini 3 Flash TTS"),
            model("gemini-3-flash-image", display="Gemini 3 Flash Image"),
            model("gemini-3-flash-native-audio", display="Gemini 3 Flash Native Audio"),
            model("gemini-3-flash-live", display="Gemini 3 Flash Live"),
            model("gemma-4-27b-it", display="Gemma 4 27B", input_limit=131_072, output_limit=0),
        ]
    },
]


def google(
    seen: list[httpx.Request],
    *,
    listing: httpx.Response | None = None,
) -> httpx.MockTransport:
    """Return a stand-in Google that records every request."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        if request.url.path.endswith("/models"):
            if listing is not None:
                return listing

            token = request.url.params.get("pageToken")

            return httpx.Response(200, json=PAGES[1] if token == "page-2" else PAGES[0])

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


def directory(
    seen: list[httpx.Request] | None = None,
    **kwargs: httpx.Response,
) -> GoogleModelDirectory:
    """Return a directory over the stand-in."""

    return GoogleModelDirectory(
        SecretStr("test-gemini-key"),
        transport=google(seen if seen is not None else [], **kwargs),
    )


def listed(
    seen: list[httpx.Request] | None = None,
    **kwargs: httpx.Response,
) -> dict[str, ProviderModel]:
    """Return what the directory lists, by model."""

    return {found.model: found for found in asyncio.run(directory(seen, **kwargs).models())}


#
# Which models chat
#


@pytest.mark.parametrize(
    ("name", "methods", "chats"),
    [
        ("gemini-3.1-pro", ["generateContent"], True),
        ("gemma-4-27b-it", ["generateContent"], True),
        ("gemini-embedding-002", ["embedContent"], False),
        ("gemini-3-flash-preview-tts", ["generateContent"], False),
        ("gemini-3-flash-image", ["generateContent"], False),
        ("gemini-3-flash-native-audio", ["generateContent"], False),
        ("gemini-3-flash-live", ["generateContent"], False),
    ],
)
def test_a_model_chats_when_it_generates_content_and_is_not_of_a_family_that_does_not(
    name: str,
    methods: list[str],
    chats: bool,
) -> None:
    assert google_chats(name, methods) is chats


#
# Discovery
#


def test_the_directory_is_googles() -> None:
    found: ProviderModelDirectory = directory()

    assert found.provider == GOOGLE_PROVIDER == "google"
    assert GOOGLE_BASE_URL == "https://generativelanguage.googleapis.com/v1beta"
    assert f"{GOOGLE_BASE_URL}/openai" == GOOGLE_OPENAI_BASE_URL


def test_every_page_of_the_listing_is_read_with_the_key() -> None:
    seen: list[httpx.Request] = []

    listed(seen)

    assert [str(request.url) for request in seen] == [
        f"{GOOGLE_BASE_URL}/models?pageSize=1000",
        f"{GOOGLE_BASE_URL}/models?pageSize=1000&pageToken=page-2",
    ]
    assert all(request.headers["x-goog-api-key"] == "test-gemini-key" for request in seen)


def test_models_that_chat_and_models_that_embed_are_listed() -> None:
    models = listed()

    assert sorted(models) == [
        "gemini-3-flash",
        "gemini-3.1-pro",
        "gemini-embedding-002",
        "gemma-4-27b-it",
    ]
    assert models["gemini-embedding-002"].output_modalities == {ModelModality.EMBEDDINGS}


def test_a_model_is_described_as_the_listing_describes_it() -> None:
    models = listed()
    pro = models["gemini-3.1-pro"]

    assert pro.identifier == "google/gemini-3.1-pro"
    assert pro.display_name == "Gemini 3.1 Pro"
    assert pro.input_modalities == {ModelModality.TEXT}
    assert pro.context_window_tokens == 1_048_576
    assert pro.maximum_output_tokens == 65_536
    assert pro.pricing is None
    assert models["gemini-3-flash"].maximum_output_tokens is None
    assert models["gemma-4-27b-it"].maximum_output_tokens is None


def test_one_model_is_found_by_its_identifier() -> None:
    found = asyncio.run(directory().model("gemma-4-27b-it"))

    assert found is not None
    assert found.identifier == "google/gemma-4-27b-it"
    embedding = asyncio.run(directory().model("gemini-embedding-002"))

    assert embedding is not None
    assert embedding.output_modalities == {ModelModality.EMBEDDINGS}


@pytest.mark.parametrize(
    "listing",
    [
        httpx.Response(400, json={"error": {"code": 400, "message": "API key not valid."}}),
        httpx.Response(200, text="<html>bad gateway</html>"),
        httpx.Response(200, json={"models": [{"displayName": "No name"}]}),
    ],
    ids=["refused", "not json", "unnamed model"],
)
def test_a_listing_that_cannot_be_read_is_a_discovery_error(
    listing: httpx.Response,
) -> None:
    with pytest.raises(ModelDiscoveryError, match="Google"):
        listed(listing=listing)


def test_a_listing_with_no_models_lists_none() -> None:
    assert listed(listing=httpx.Response(200, json={})) == {}


def test_a_listing_that_pages_forever_is_a_discovery_error() -> None:
    page = {"models": [], "nextPageToken": "again"}

    with pytest.raises(ModelDiscoveryError, match="pages"):
        listed(listing=httpx.Response(200, json=page))


#
# Running
#


def test_a_gemini_model_completes_through_googles_openai_compatible_endpoint() -> None:
    seen: list[httpx.Request] = []
    found = listed()["gemini-3.1-pro"].model_copy(
        update={
            "pricing": ModelPricing(
                input_usd_per_million_tokens=2.0,
                output_usd_per_million_tokens=12.0,
            )
        }
    )
    catalog = ModelCatalog(
        models=(
            model_metadata_from_provider_model(found),
            ModelMetadata(provider="openrouter", model="google/gemini-3.1-pro", display_name="T"),
        )
    )
    registry = GoogleModelRegistryLoader(
        SecretStr("test-gemini-key"),
        transport=google(seen),
    ).load_registry(catalog)

    assert registry.identifiers == ("google/gemini-3.1-pro",)

    runnable = registry.get("google/gemini-3.1-pro")

    assert runnable is not None

    reply = asyncio.run(runnable.complete(Prompt(text="Classify this.")))

    (request,) = seen

    assert str(request.url) == f"{GOOGLE_OPENAI_BASE_URL}/chat/completions"
    assert request.headers["Authorization"] == "Bearer test-gemini-key"
    assert json.loads(request.content)["model"] == "gemini-3.1-pro"
    assert reply.provider == "google"
    assert reply.estimated_cost_usd == pytest.approx((1000 * 2.0 + 100 * 12.0) / 1e6)


#
# The integration
#


@pytest.mark.parametrize(
    ("environment", "enabled"),
    [
        ({GEMINI_API_KEY_VARIABLE: "gm-key"}, True),
        ({GEMINI_API_KEY_VARIABLE: ""}, False),
        ({}, False),
    ],
)
def test_google_is_on_when_its_key_is_set(
    environment: dict[str, str],
    enabled: bool,
) -> None:
    assert GoogleIntegration().enabled(environment) is enabled


def test_the_integration_reaches_google_with_its_key() -> None:
    integration = GoogleIntegration()

    assert integration.name == "google"
    assert integration.variables == (GEMINI_API_KEY_VARIABLE,)
    assert integration.directory({GEMINI_API_KEY_VARIABLE: "gm-key"}).provider == "google"

    with pytest.raises(ValueError, match="Google is off"):
        integration.directory({})
