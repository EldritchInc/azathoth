"""Tests for discovering Anthropic's models (ADR 0147).

Anthropic is reached through a stand-in that answers `GET /v1/models` as its
documented API does: pages of models, each with its limits and what it can
take.
"""

import asyncio
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from azathoth.providers import (
    ANTHROPIC_BASE_URL,
    ANTHROPIC_PROVIDER,
    ANTHROPIC_VERSION,
    AnthropicConfiguration,
    AnthropicModelDirectory,
    ModelCapability,
    ModelDiscoveryError,
    ModelModality,
    ProviderModel,
    ProviderModelDirectory,
)

CONFIGURATION = AnthropicConfiguration(api_key=SecretStr("test-anthropic-key"))


def supported(
    value: bool,
) -> dict[str, bool]:
    """Return a capability's support, as the listing writes it."""

    return {"supported": value}


def listed_model(
    identifier: str,
    *,
    name: str,
    images: bool = True,
    pdfs: bool = True,
    structured: bool = True,
    max_input: int | None = 200_000,
    max_output: int | None = 64_000,
    lifecycle: str = "active",
    capabilities: bool = True,
) -> dict[str, Any]:
    """Return one model as the listing writes it."""

    return {
        "type": "model",
        "id": identifier,
        "display_name": name,
        "created_at": "2026-09-21T00:00:00Z",
        "lifecycle": lifecycle,
        "max_input_tokens": max_input,
        "max_tokens": max_output,
        "capabilities": (
            {
                "batch": supported(True),
                "citations": supported(True),
                "image_input": supported(images),
                "pdf_input": supported(pdfs),
                "structured_outputs": supported(structured),
                "thinking": {"supported": True, "types": {}},
            }
            if capabilities
            else None
        ),
    }


OPUS = listed_model("claude-opus-5-5", name="Claude Opus 5.5")

HAIKU = listed_model(
    "claude-haiku-5-5",
    name="Claude Haiku 5.5",
    pdfs=False,
    structured=False,
    max_output=32_000,
)

OLD = listed_model(
    "claude-legacy-1",
    name="Claude Legacy 1",
    images=False,
    pdfs=False,
    max_input=0,
    max_output=None,
    lifecycle="deprecated",
)

BARE = listed_model("claude-bare-1", name="Claude Bare 1", capabilities=False)

GONE = listed_model("claude-retired-1", name="Claude Retired 1", lifecycle="retired")

PAGES = [
    {
        "data": [OPUS, HAIKU],
        "has_more": True,
        "first_id": "claude-opus-5-5",
        "last_id": "claude-haiku-5-5",
    },
    {
        "data": [OLD, BARE, GONE],
        "has_more": False,
        "first_id": "claude-legacy-1",
        "last_id": "claude-retired-1",
    },
]


def anthropic(
    seen: list[httpx.Request],
    *,
    answer: httpx.Response | None = None,
) -> httpx.MockTransport:
    """Return a stand-in Anthropic that pages its models and records every request."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        if answer is not None:
            return answer

        after = request.url.params.get("after_id")

        return httpx.Response(200, json=PAGES[1] if after == "claude-haiku-5-5" else PAGES[0])

    return httpx.MockTransport(handler)


def listed(
    seen: list[httpx.Request] | None = None,
    **kwargs: Any,
) -> dict[str, ProviderModel]:
    """Return what the directory lists, by model."""

    directory = AnthropicModelDirectory(
        CONFIGURATION,
        transport=anthropic(seen if seen is not None else [], **kwargs),
    )

    return {model.model: model for model in asyncio.run(directory.models())}


def test_the_directory_is_anthropics() -> None:
    directory: ProviderModelDirectory = AnthropicModelDirectory(CONFIGURATION)

    assert directory.provider == ANTHROPIC_PROVIDER == "anthropic"
    assert CONFIGURATION.base_url == ANTHROPIC_BASE_URL == "https://api.anthropic.com/v1"


def test_every_page_is_read_with_the_key_and_the_version() -> None:
    seen: list[httpx.Request] = []

    listed(seen)

    assert [str(request.url) for request in seen] == [
        f"{ANTHROPIC_BASE_URL}/models?limit=1000",
        f"{ANTHROPIC_BASE_URL}/models?limit=1000&after_id=claude-haiku-5-5",
    ]
    assert all(request.headers["x-api-key"] == "test-anthropic-key" for request in seen)
    assert all(request.headers["anthropic-version"] == ANTHROPIC_VERSION for request in seen)


def test_retired_models_are_not_listed() -> None:
    assert sorted(listed()) == [
        "claude-bare-1",
        "claude-haiku-5-5",
        "claude-legacy-1",
        "claude-opus-5-5",
    ]


def test_a_model_is_described_as_its_listing_describes_it() -> None:
    opus = listed()["claude-opus-5-5"]

    assert opus.provider == "anthropic"
    assert opus.identifier == "anthropic/claude-opus-5-5"
    assert opus.display_name == "Claude Opus 5.5"
    assert opus.input_modalities == {ModelModality.TEXT, ModelModality.IMAGE, ModelModality.FILE}
    assert opus.output_modalities == {ModelModality.TEXT}
    assert opus.capabilities == {
        ModelCapability.TOOL_USE,
        ModelCapability.VISION,
        ModelCapability.STRUCTURED_OUTPUT,
    }
    assert opus.context_window_tokens == 200_000
    assert opus.maximum_output_tokens == 64_000


def test_what_a_model_cannot_take_is_left_out() -> None:
    haiku = listed()["claude-haiku-5-5"]

    assert haiku.input_modalities == {ModelModality.TEXT, ModelModality.IMAGE}
    assert haiku.capabilities == {ModelCapability.TOOL_USE, ModelCapability.VISION}
    assert haiku.maximum_output_tokens == 32_000

    legacy = listed()["claude-legacy-1"]

    assert legacy.input_modalities == {ModelModality.TEXT}
    assert legacy.context_window_tokens is None
    assert legacy.maximum_output_tokens is None


def test_a_model_listed_without_capabilities_is_a_text_model_with_tools() -> None:
    bare = listed()["claude-bare-1"]

    assert bare.input_modalities == {ModelModality.TEXT}
    assert bare.capabilities == {ModelCapability.TOOL_USE}


def test_anthropics_models_carry_no_price_of_their_own() -> None:
    assert all(model.pricing is None for model in listed().values())


def test_one_model_is_found_by_its_identifier() -> None:
    directory = AnthropicModelDirectory(CONFIGURATION, transport=anthropic([]))

    found = asyncio.run(directory.model("claude-haiku-5-5"))

    assert found is not None
    assert found.display_name == "Claude Haiku 5.5"
    assert asyncio.run(directory.model("claude-retired-1")) is None
    assert asyncio.run(directory.model("claude-nothing")) is None


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error"}}),
        httpx.Response(200, text="<html>bad gateway</html>"),
        httpx.Response(200, json={"has_more": False}),
    ],
    ids=["refused", "not json", "no data"],
)
def test_a_listing_that_cannot_be_read_is_a_discovery_error(
    answer: httpx.Response,
) -> None:
    with pytest.raises(ModelDiscoveryError, match="Anthropic"):
        listed(answer=answer)


def test_a_listing_that_pages_forever_is_a_discovery_error() -> None:
    page = {"data": [OPUS], "has_more": True, "last_id": "claude-opus-5-5"}

    with pytest.raises(ModelDiscoveryError, match="pages"):
        listed(answer=httpx.Response(200, json=page))
