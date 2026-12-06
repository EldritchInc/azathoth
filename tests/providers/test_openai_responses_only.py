"""Tests that OpenAI's models served only by its Responses API are not listed.

Azathoth reaches OpenAI through chat completions. OpenAI serves some families
only through its Responses API, and answers a chat completion naming one of
them with a 404, so listing them let the optimizer choose a model that could
never run. OpenAI's own API reference names them `ResponsesOnlyModel`.
"""

import asyncio
from pathlib import Path

import httpx
import pytest

from azathoth.providers import OpenAIModelDirectory, openai_chats, openai_configuration

RESPONSES_ONLY = [
    "o1-pro",
    "o1-pro-2025-03-19",
    "o3-pro",
    "o3-pro-2025-06-10",
    "o3-deep-research",
    "o4-mini-deep-research-2025-06-26",
    "computer-use-preview",
    "computer-use-preview-2025-03-11",
    "gpt-5-pro",
    "gpt-5-pro-2025-10-06",
    "gpt-5.2-pro",
    "gpt-5.5-pro-2026-04-23",
    "gpt-5-codex",
    "gpt-5.1-codex-max",
    "gpt-5.3-codex",
    "gpt-daybreak-blue-latest",
    "gpt-5.6-cyber",
    "gpt-6-cyber",
    "gpt-rosalind-research",
    "gpt-6-rosalind",
    "gpt-6.2-astra-law",
    "gpt-6-astra-healthcare",
    "gpt-6.1-sol-healthcare",
]
"""Models OpenAI serves only through its Responses API, as its reference names them."""

CHAT = [
    "gpt-5.5",
    "gpt-5-mini",
    "gpt-5.4-nano",
    "gpt-6-astra",
    "gpt-6.1-terra",
    "gpt-5.6-sol",
    "gpt-5-search-api",
    "o3",
    "chat-latest",
    "gpt-4o",
]
"""Models that chat, some sharing a family with a model served only by Responses."""


LIVE = ["gpt-live-1", "gpt-live-1.1"]
"""OpenAI's live models, which chat completions, Responses, realtime and completions all refuse."""


@pytest.mark.parametrize("name", LIVE)
def test_a_live_model_is_not_one_that_chats(
    name: str,
) -> None:
    assert not openai_chats(name)


@pytest.mark.parametrize("name", RESPONSES_ONLY)
def test_a_model_served_only_by_responses_is_not_one_that_chats(
    name: str,
) -> None:
    assert not openai_chats(name)


@pytest.mark.parametrize("name", CHAT)
def test_its_siblings_that_chat_still_do(
    name: str,
) -> None:
    assert openai_chats(name)


def test_discovery_leaves_them_out() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {"id": name, "object": "model", "created": 1, "owned_by": "openai"}
                    for name in (*RESPONSES_ONLY, *LIVE, *CHAT)
                ],
            },
        )

    directory = OpenAIModelDirectory(
        openai_configuration("test-openai-key"), transport=httpx.MockTransport(handler)
    )

    assert sorted(model.model for model in asyncio.run(directory.models())) == sorted(CHAT)


PROJECT_ROOT = Path(__file__).parents[2]


def test_the_guide_and_readme_say_which_models_are_left_out() -> None:
    guide = " ".join((PROJECT_ROOT / "docs" / "openai.md").read_text(encoding="utf-8").split())
    readme = " ".join(
        (PROJECT_ROOT / "src" / "azathoth" / "providers" / "README.md")
        .read_text(encoding="utf-8")
        .split()
    )

    assert "only through its Responses API" in guide
    assert "`gpt-live-1`" in guide
    assert "failed with status 404" in guide
    assert "`RESPONSES_ONLY_WORDS`" in readme
    assert "`RESPONSES_ONLY_MARKERS`" in readme
    assert "`refusal_message`" in readme
