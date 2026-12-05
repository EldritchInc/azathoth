"""Tests that a refused model request says what the provider said.

A refused request used to say only its status, so "failed with status 404"
was all a person learned when OpenAI answered that a model is only served by
its Responses API. The provider's own message is now repeated, on one line and
cut short, unless it quotes the request: a prompt never reaches an error
through it.
"""

import asyncio
import json

import httpx
import pytest

from azathoth.providers import (
    ModelCatalog,
    ModelExecutionError,
    OpenAIModelDirectory,
    OpenAIModelRegistryLoader,
    Prompt,
    model_metadata_from_provider_model,
    openai_configuration,
)
from azathoth.providers.refusals import (
    MESSAGE_LIMIT,
    QUOTED_WINDOW,
    WITHHELD,
    refusal_message,
)

RESPONSES_ONLY = "This model is only supported in v1/responses and not in v1/chat/completions."

PROMPT = "Classify the sentiment of this deeply private customer complaint about billing."


def refused(
    body: object,
    status: int = 400,
) -> httpx.Response:
    """Return a provider's refusal with a JSON body."""

    return httpx.Response(status, json=body)


@pytest.mark.parametrize(
    "body",
    [
        {"error": {"message": RESPONSES_ONLY, "type": "invalid_request_error", "code": None}},
        {"type": "error", "error": {"type": "not_found_error", "message": RESPONSES_ONLY}},
        [{"error": {"code": 404, "message": RESPONSES_ONLY, "status": "NOT_FOUND"}}],
        {"message": RESPONSES_ONLY},
        {"error": RESPONSES_ONLY},
    ],
    ids=["openai", "anthropic", "google", "top level", "bare error"],
)
def test_the_providers_message_is_repeated_whatever_its_shape(
    body: object,
) -> None:
    assert refusal_message(refused(body), sent={}) == f' The provider said: "{RESPONSES_ONLY}"'


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503, text="<html>unavailable</html>"),
        refused({"error": {"type": "overloaded_error"}}),
        refused({"error": {"message": "   "}}),
        refused([1, 2, 3]),
    ],
    ids=["not json", "no message", "blank message", "no error"],
)
def test_a_refusal_without_a_message_adds_nothing(
    response: httpx.Response,
) -> None:
    assert refusal_message(response, sent={}) == ""


def test_a_message_is_put_on_one_line_and_cut_short() -> None:
    long = "Rate limit reached.\n\n" + "Please slow down. " * 40

    said = refusal_message(refused({"error": {"message": long}}, 429), sent={})

    assert "\n" not in said
    assert said.startswith(' The provider said: "Rate limit reached. Please slow down.')
    assert said.endswith('…"')
    assert len(said) <= len(' The provider said: ""') + MESSAGE_LIMIT


def test_a_message_that_quotes_the_request_is_withheld() -> None:
    sent = {"model": "gpt-5.5", "messages": [{"role": "user", "content": PROMPT}]}
    quoting = f"Invalid content: '{PROMPT[: QUOTED_WINDOW + 5]}' is not allowed."

    assert refusal_message(refused({"error": {"message": quoting}}), sent=sent) == WITHHELD


def test_a_message_sharing_only_a_few_words_with_the_request_is_repeated() -> None:
    sent = {"messages": [{"role": "user", "content": PROMPT}]}
    message = "The customer complaint field is not supported."

    assert refusal_message(refused({"error": {"message": message}}), sent=sent).endswith(
        f'"{message}"'
    )


def test_an_openai_model_served_only_by_responses_says_so() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "gpt-5.5", "object": "model", "owned_by": "openai"}]},
            )

        assert PROMPT in json.loads(request.content)["messages"][-1]["content"]

        return httpx.Response(
            404,
            json={
                "error": {
                    "message": RESPONSES_ONLY,
                    "type": "invalid_request_error",
                    "param": "model",
                    "code": None,
                }
            },
        )

    transport = httpx.MockTransport(handler)
    configuration = openai_configuration("test-openai-key")
    (model,) = asyncio.run(OpenAIModelDirectory(configuration, transport=transport).models())
    registry = OpenAIModelRegistryLoader(configuration, transport=transport).load_registry(
        ModelCatalog(models=(model_metadata_from_provider_model(model),))
    )
    runnable = registry.get("openai/gpt-5.5")

    assert runnable is not None

    with pytest.raises(ModelExecutionError) as raised:
        asyncio.run(runnable.complete(Prompt(text=PROMPT)))

    assert str(raised.value) == (
        "The request for model 'openai/gpt-5.5' failed with status 404. "
        f'The provider said: "{RESPONSES_ONLY}"'
    )
    assert PROMPT not in str(raised.value)
