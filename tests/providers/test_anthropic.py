"""Tests for running Anthropic's models directly (ADR 0147).

Anthropic is reached through a stand-in that answers `POST /v1/messages` as
its documented API does.
"""

import asyncio
import base64
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from azathoth.inputs import ContentRef, content_bytes_digest
from azathoth.providers import (
    ANTHROPIC_API_KEY_VARIABLE,
    ANTHROPIC_BASE_URL,
    ANTHROPIC_VERSION,
    DEFAULT_ANTHROPIC_MAX_TOKENS,
    AnthropicConfiguration,
    AnthropicIntegration,
    AnthropicLanguageModel,
    AnthropicModelRegistryLoader,
    ContentPart,
    ModelCatalog,
    ModelExecutionError,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    ModelResponse,
    NativeCitation,
    Prompt,
    TextPart,
    UnsupportedModelRequestError,
    anthropic_request,
    giving_prompt_content,
)

CONFIGURATION = AnthropicConfiguration(api_key=SecretStr("test-anthropic-key"))

MODEL = "claude-sonnet-5"

PDF = b"%PDF-1.7\n%%EOF\n"

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"

PRICE = ModelPricing(
    input_usd_per_million_tokens=3.0,
    output_usd_per_million_tokens=15.0,
    cached_input_usd_per_million_tokens=0.3,
    cache_write_input_usd_per_million_tokens=3.75,
)


def handle(
    content: bytes,
    media_type: str,
) -> ContentRef:
    """Return the handle of some content."""

    return ContentRef(
        digest=content_bytes_digest(content),
        media_type=media_type,
        size_bytes=len(content),
    )


DOCUMENT = handle(PDF, "application/pdf")

PHOTO = handle(PNG, "image/png")

GIVEN = {DOCUMENT.digest: PDF, PHOTO.digest: PNG}


def sent_content(
    body: dict[str, Any],
) -> Any:
    """Return the content of a request's one message."""

    return json.loads(json.dumps(body))["messages"][0]["content"]


def encoded(
    content: bytes,
) -> str:
    """Return content as Anthropic is sent it."""

    return base64.b64encode(content).decode("ascii")


def message(
    *,
    content: list[dict[str, Any]] | None = None,
    usage: dict[str, Any] | None = None,
    stop_reason: str = "end_turn",
) -> dict[str, Any]:
    """Return a reply as Anthropic writes it."""

    return {
        "id": "msg_01",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-20261001",
        "content": content if content is not None else [{"type": "text", "text": "positive"}],
        "stop_reason": stop_reason,
        "usage": usage if usage is not None else {"input_tokens": 1000, "output_tokens": 100},
    }


def complete(
    answer: httpx.Response | Exception,
    prompt: Prompt | None = None,
    *,
    pricing: ModelPricing | None = PRICE,
    max_tokens: int = 64_000,
    reads_pdfs: bool = True,
) -> tuple[ModelResponse, list[httpx.Request]]:
    """Complete one prompt against the stand-in, and return the reply and its requests."""

    seen: list[httpx.Request] = []

    async def handler(sent: httpx.Request) -> httpx.Response:
        seen.append(sent)

        if isinstance(answer, Exception):
            raise answer

        return answer

    model = AnthropicLanguageModel(
        CONFIGURATION,
        model=MODEL,
        max_tokens=max_tokens,
        pricing=pricing,
        reads_pdfs=reads_pdfs,
        transport=httpx.MockTransport(handler),
    )

    with giving_prompt_content(GIVEN):
        reply = asyncio.run(model.complete(prompt or Prompt(text="Classify this.")))

    return reply, seen


#
# Requests
#


def test_a_prompt_of_text_is_one_user_message_with_the_models_output_limit() -> None:
    assert anthropic_request(MODEL, Prompt(text="Classify this."), max_tokens=64_000) == {
        "model": MODEL,
        "max_tokens": 64_000,
        "messages": [{"role": "user", "content": "Classify this."}],
    }


def test_content_is_sent_in_order_with_one_cache_breakpoint_after_the_last_of_it() -> None:
    prompt = Prompt(
        parts=(
            TextPart(text="Here is a chart and a report."),
            ContentPart(content=PHOTO),
            ContentPart(content=DOCUMENT),
            TextPart(text="What do they agree on?"),
        )
    )

    with giving_prompt_content(GIVEN):
        content = sent_content(anthropic_request(MODEL, prompt, max_tokens=1000))

    assert content == [
        {"type": "text", "text": "Here is a chart and a report."},
        {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": encoded(PNG)},
        },
        {
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": encoded(PDF)},
            "title": "document-1",
            "cache_control": {"type": "ephemeral"},
        },
        {"type": "text", "text": "What do they agree on?"},
    ]


def test_a_prompt_of_text_alone_marks_no_cache_breakpoint() -> None:
    body = anthropic_request(MODEL, Prompt(text="Classify this."), max_tokens=1000)

    assert "cache_control" not in json.dumps(body)


def test_documents_are_cited_when_the_prompt_asks() -> None:
    prompt = Prompt(
        parts=(TextPart(text="Cite it."), ContentPart(content=DOCUMENT)),
        native_citations=True,
    )

    with giving_prompt_content(GIVEN):
        content = sent_content(anthropic_request(MODEL, prompt, max_tokens=1000))

    assert content[1]["citations"] == {"enabled": True}


def test_a_pdf_is_refused_before_anything_is_read_for_a_model_that_does_not_read_them() -> None:
    prompt = Prompt(parts=(TextPart(text="Summarize."), ContentPart(content=DOCUMENT)))

    with pytest.raises(UnsupportedModelRequestError, match=f"anthropic/{MODEL}"):
        anthropic_request(MODEL, prompt, max_tokens=1000, reads_pdfs=False)


#
# Replies
#


def test_a_reply_is_read_and_priced_from_the_catalog() -> None:
    reply, seen = complete(httpx.Response(200, json=message()))

    (sent,) = seen

    assert str(sent.url) == f"{ANTHROPIC_BASE_URL}/messages"
    assert sent.headers["x-api-key"] == "test-anthropic-key"
    assert sent.headers["anthropic-version"] == ANTHROPIC_VERSION
    assert reply.text == "positive"
    assert reply.provider == "anthropic"
    assert reply.model == MODEL
    assert reply.resolved_model == "claude-sonnet-5-20261001"
    assert (reply.prompt_tokens, reply.completion_tokens, reply.total_tokens) == (1000, 100, 1100)
    assert reply.estimated_cost_usd == pytest.approx((1000 * 3.0 + 100 * 15.0) / 1_000_000)
    assert reply.cost_basis == "estimated"


def test_tokens_read_from_and_written_to_the_cache_are_counted_as_azathoth_counts_them() -> None:
    usage = {
        "input_tokens": 50,
        "output_tokens": 100,
        "cache_read_input_tokens": 8_000,
        "cache_creation_input_tokens": 2_000,
    }

    reply, _ = complete(httpx.Response(200, json=message(usage=usage)))

    assert reply.prompt_tokens == 10_050
    assert reply.cached_prompt_tokens == 8_000
    assert reply.cache_write_prompt_tokens == 2_000
    assert reply.total_tokens == 10_150
    assert reply.estimated_cost_usd == pytest.approx(
        (50 * 3.0 + 8_000 * 0.3 + 2_000 * 3.75 + 100 * 15.0) / 1_000_000
    )


def test_an_unpriced_model_costs_an_unknown_amount() -> None:
    reply, _ = complete(httpx.Response(200, json=message()), pricing=None)

    assert reply.estimated_cost_usd is None
    assert reply.cost_basis is None


def test_the_answer_is_the_text_of_every_text_block_and_nothing_else() -> None:
    content: list[dict[str, Any]] = [
        {"type": "thinking", "thinking": "Let me see.", "signature": "sig"},
        {"type": "text", "text": "The report "},
        {"type": "text", "text": "agrees."},
    ]

    reply, _ = complete(httpx.Response(200, json=message(content=content)))

    assert reply.text == "The report agrees."


def test_anthropics_citations_are_the_replys_native_citations() -> None:
    content: list[dict[str, Any]] = [
        {"type": "text", "text": "Revenue grew "},
        {
            "type": "text",
            "text": "by 12% in Q3",
            "citations": [
                {
                    "type": "page_location",
                    "cited_text": "Revenue rose 12% in the third quarter.",
                    "document_index": 0,
                    "document_title": "document-1",
                    "start_page_number": 4,
                    "end_page_number": 6,
                },
                {
                    "type": "char_location",
                    "cited_text": "Q3 closed strong.",
                    "document_index": 1,
                    "start_char_index": 10,
                    "end_char_index": 27,
                },
                {"type": "page_location", "cited_text": "", "document_index": 0},
            ],
        },
    ]

    reply, _ = complete(httpx.Response(200, json=message(content=content)))

    assert reply.text == "Revenue grew by 12% in Q3"
    assert reply.citations == (
        NativeCitation(
            document=0,
            quote="Revenue rose 12% in the third quarter.",
            pages=(4, 5),
            supports="by 12% in Q3",
        ),
        NativeCitation(document=1, quote="Q3 closed strong.", supports="by 12% in Q3"),
    )


#
# Failures
#


def test_a_refusal_is_an_execution_error() -> None:
    with pytest.raises(ModelExecutionError, match="refused"):
        complete(httpx.Response(200, json=message(stop_reason="refusal", content=[])))


def test_a_refused_request_says_its_status_and_anthropics_error_type() -> None:
    body = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}

    with pytest.raises(ModelExecutionError, match=r"status 529 \(overloaded_error\)"):
        complete(httpx.Response(529, json=body))


def test_an_unreachable_api_is_an_execution_error() -> None:
    with pytest.raises(ModelExecutionError, match=f"anthropic/{MODEL}"):
        complete(httpx.ConnectError("connection refused"))


@pytest.mark.parametrize(
    "body",
    [{"content": [{"type": "text", "text": "x"}]}, {"usage": {"input_tokens": 1}}],
    ids=["no usage", "no content"],
)
def test_a_reply_that_is_not_a_message_is_an_execution_error(
    body: dict[str, Any],
) -> None:
    with pytest.raises(ModelExecutionError, match="invalid response"):
        complete(httpx.Response(200, json=body))


#
# The registry and the integration
#


def test_the_registry_runs_each_anthropic_model_at_its_limit_and_price() -> None:
    catalog = ModelCatalog(
        models=(
            ModelMetadata(
                provider="anthropic",
                model="claude-opus-5-5",
                display_name="Claude Opus 5.5",
                input_modalities=frozenset({ModelModality.TEXT, ModelModality.FILE}),
                maximum_output_tokens=128_000,
                pricing=PRICE,
            ),
            ModelMetadata(provider="anthropic", model="claude-bare-1", display_name="Bare"),
            ModelMetadata(provider="openrouter", model="openai/gpt-test", display_name="Test"),
        )
    )
    seen: list[httpx.Request] = []

    async def handler(sent: httpx.Request) -> httpx.Response:
        seen.append(sent)

        return httpx.Response(200, json=message())

    registry = AnthropicModelRegistryLoader(
        CONFIGURATION,
        transport=httpx.MockTransport(handler),
    ).load_registry(catalog)

    assert registry.identifiers == ("anthropic/claude-opus-5-5", "anthropic/claude-bare-1")

    for identifier in registry.identifiers:
        model = registry.get(identifier)

        assert model is not None

        asyncio.run(model.complete(Prompt(text="Classify this.")))

    assert [json.loads(sent.content)["max_tokens"] for sent in seen] == [
        128_000,
        DEFAULT_ANTHROPIC_MAX_TOKENS,
    ]


@pytest.mark.parametrize(
    ("environment", "enabled"),
    [
        ({ANTHROPIC_API_KEY_VARIABLE: "sk-ant-example"}, True),
        ({ANTHROPIC_API_KEY_VARIABLE: ""}, False),
        ({}, False),
    ],
)
def test_anthropic_is_on_when_its_key_is_set(
    environment: dict[str, str],
    enabled: bool,
) -> None:
    assert AnthropicIntegration().enabled(environment) is enabled


def test_the_integration_reaches_anthropic_with_its_key() -> None:
    integration = AnthropicIntegration()

    assert integration.name == "anthropic"
    assert integration.variables == (ANTHROPIC_API_KEY_VARIABLE,)
    assert integration.directory({ANTHROPIC_API_KEY_VARIABLE: "sk-ant"}).provider == "anthropic"

    with pytest.raises(ValueError, match="Anthropic is off"):
        integration.directory({})
