"""Tests for reaching xAI directly (ADRs 0148 and 0157).

xAI is reached through a stand-in that answers `GET /v1/language-models`,
which names each model with its modalities and prices, and `POST
/v1/chat/completions` in OpenAI's shape, as xAI's API does. xAI gives a
price in ten-thousandths of a dollar per million tokens: 20000 is $2.
"""

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import JsonValue, SecretStr

from azathoth.providers import (
    XAI_API_KEY_VARIABLE,
    XAI_BASE_URL,
    XAI_PROVIDER,
    ModelCapability,
    ModelCatalog,
    ModelDiscoveryError,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    PricedModelDirectory,
    Prompt,
    ProviderModel,
    ProviderModelDirectory,
    XAIIntegration,
    XAIModelDirectory,
    XAIModelRegistryLoader,
    load_model_prices,
    model_metadata_from_provider_model,
    xai_chats,
)

KEY = SecretStr("test-xai-key")


def language_model(
    name: str,
    *,
    inputs: tuple[str, ...] = ("text",),
    outputs: tuple[str, ...] = ("text",),
    **prices: int,
) -> dict[str, JsonValue]:
    """Return one model as xAI's language-models listing gives it."""

    return {
        "id": name,
        "fingerprint": "fp_0000000000",
        "created": 1,
        "object": "model",
        "owned_by": "xai",
        "version": "1.0.0",
        "input_modalities": list(inputs),
        "output_modalities": list(outputs),
        "aliases": [f"{name}-latest"],
        **prices,
    }


LISTED: list[dict[str, JsonValue]] = [
    language_model(
        "grok-5",
        inputs=("text", "image"),
        prompt_text_token_price=20000,
        cached_prompt_text_token_price=5000,
        prompt_image_token_price=20000,
        completion_text_token_price=60000,
        search_price=0,
    ),
    language_model(
        "grok-code-fast-2",
        prompt_text_token_price=2000,
        cached_prompt_text_token_price=200,
        completion_text_token_price=15000,
    ),
    language_model(
        "grok-5-fast-reasoning",
        prompt_text_token_price=2000,
        cached_prompt_text_token_price=0,
        completion_text_token_price=5000,
    ),
    language_model("grok-5-preview"),
    language_model(
        "grok-5-free",
        prompt_text_token_price=0,
        completion_text_token_price=0,
    ),
    language_model("grok-imagine-image", outputs=("image",), prompt_text_token_price=2000),
]

CHATS = ["grok-5", "grok-5-fast-reasoning", "grok-5-free", "grok-5-preview", "grok-code-fast-2"]


def xai(
    seen: list[httpx.Request],
    *,
    listing: httpx.Response | None = None,
) -> httpx.MockTransport:
    """Return a stand-in xAI that records every request."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        if request.url.path.endswith("/language-models"):
            if listing is not None:
                return listing

            return httpx.Response(200, json={"models": LISTED})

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


@pytest.mark.parametrize(
    ("outputs", "chats"),
    [
        (["text"], True),
        (["text", "image"], True),
        (["image"], False),
        (["video"], False),
        ([], False),
    ],
)
def test_a_model_chats_when_it_answers_in_text(
    outputs: list[str],
    chats: bool,
) -> None:
    assert xai_chats(outputs) is chats


def test_the_directory_is_xais() -> None:
    directory: ProviderModelDirectory = XAIModelDirectory(KEY)

    assert directory.provider == XAI_PROVIDER == "xai"
    assert XAI_BASE_URL == "https://api.x.ai/v1"


def test_the_language_models_listing_is_read_with_the_key() -> None:
    seen: list[httpx.Request] = []

    listed(seen)

    (request,) = seen

    assert str(request.url) == f"{XAI_BASE_URL}/language-models"
    assert request.headers["Authorization"] == "Bearer test-xai-key"


def test_only_models_that_answer_in_text_are_listed() -> None:
    models = listed()

    assert sorted(models) == CHATS
    assert models["grok-5"].identifier == "xai/grok-5"
    assert models["grok-5"].display_name == "grok-5"
    assert all(found.output_modalities == {ModelModality.TEXT} for found in models.values())


def test_a_model_that_reads_images_says_so() -> None:
    models = listed()

    assert models["grok-5"].input_modalities == {ModelModality.TEXT, ModelModality.IMAGE}
    assert models["grok-5"].capabilities == {ModelCapability.VISION}
    assert models["grok-code-fast-2"].input_modalities == {ModelModality.TEXT}
    assert models["grok-code-fast-2"].capabilities == frozenset()


def test_a_model_is_priced_as_xai_prices_it_in_dollars_per_million_tokens() -> None:
    models = listed()

    assert models["grok-5"].pricing == ModelPricing(
        input_usd_per_million_tokens=2.0,
        output_usd_per_million_tokens=6.0,
        cached_input_usd_per_million_tokens=0.5,
    )
    assert models["grok-code-fast-2"].pricing == ModelPricing(
        input_usd_per_million_tokens=0.2,
        output_usd_per_million_tokens=1.5,
        cached_input_usd_per_million_tokens=0.02,
    )


def test_a_cached_price_of_nothing_charges_cached_tokens_in_full() -> None:
    assert listed()["grok-5-fast-reasoning"].pricing == ModelPricing(
        input_usd_per_million_tokens=0.2,
        output_usd_per_million_tokens=0.5,
    )


@pytest.mark.parametrize("name", ["grok-5-preview", "grok-5-free"])
def test_a_model_xai_gives_no_price_or_a_price_of_nothing_is_unpriced(
    name: str,
) -> None:
    assert listed()[name].pricing is None


def test_the_prices_document_fills_in_only_what_xai_leaves_unpriced(
    tmp_path: Path,
) -> None:
    document: dict[str, Any] = {
        "version": 1,
        "models": {
            name: {"input_usd_per_million_tokens": 9, "output_usd_per_million_tokens": 9}
            for name in ("xai/grok-5", "xai/grok-5-preview")
        },
    }
    path = tmp_path / "prices.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    directory = PricedModelDirectory(
        XAIModelDirectory(KEY, transport=xai([])), load_model_prices(path)
    )

    models = {found.model: found for found in asyncio.run(directory.models())}

    assert models["grok-5"].pricing == listed()["grok-5"].pricing
    assert models["grok-5-preview"].pricing == ModelPricing(
        input_usd_per_million_tokens=9.0, output_usd_per_million_tokens=9.0
    )


def test_one_model_is_found_by_its_identifier() -> None:
    directory = XAIModelDirectory(KEY, transport=xai([]))

    found = asyncio.run(directory.model("grok-5"))

    assert found is not None
    assert found.pricing is not None
    assert asyncio.run(directory.model("grok-imagine-image")) is None
    assert asyncio.run(directory.model("grok-5-latest")) is None


@pytest.mark.parametrize(
    "listing",
    [
        httpx.Response(400, json={"error": "Incorrect API key provided"}),
        httpx.Response(200, text="<html>bad gateway</html>"),
        httpx.Response(200, json={"object": "list"}),
        httpx.Response(200, json={"models": [{"id": "grok-5"}]}),
        httpx.Response(
            200,
            json={"models": [language_model("grok-5", prompt_text_token_price=-1)]},
        ),
    ],
    ids=["refused", "not json", "no models", "no modalities", "negative price"],
)
def test_a_listing_that_cannot_be_read_is_a_discovery_error(
    listing: httpx.Response,
) -> None:
    with pytest.raises(ModelDiscoveryError, match="xAI"):
        listed(listing=listing)


def test_a_grok_model_completes_through_chat_completions_at_xais_own_price() -> None:
    seen: list[httpx.Request] = []
    found = listed()["grok-5"]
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
    assert reply.estimated_cost_usd == pytest.approx((200 * 2.0 + 800 * 0.5 + 100 * 6.0) / 1e6)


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
