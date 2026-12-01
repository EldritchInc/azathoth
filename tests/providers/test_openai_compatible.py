"""Tests for models reached through an OpenAI-shaped chat completions API."""

import asyncio
import base64
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from azathoth.inputs import ContentRef, content_bytes_digest
from azathoth.providers import (
    ContentPart,
    ModelExecutionError,
    ModelPricing,
    ModelResponse,
    OpenAICompatibleConfiguration,
    OpenAICompatibleLanguageModel,
    Prompt,
    PromptContentError,
    TextPart,
    UnsupportedModelRequestError,
    estimated_cost,
    giving_prompt_content,
    openai_compatible_request,
)

PROVIDER = "example"

MODEL = "vendor/model-1"

IDENTIFIER = f"{PROVIDER}/{MODEL}"

BASE_URL = "https://api.example.test/v1"

PDF = b"%PDF-1.7\n%%EOF\n"

OTHER_PDF = b"%PDF-1.7\n% another\n%%EOF\n"

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"

PRICE = ModelPricing(
    input_usd_per_million_tokens=2.0,
    output_usd_per_million_tokens=8.0,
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

OTHER_DOCUMENT = handle(OTHER_PDF, "application/pdf")

PHOTO = handle(PNG, "image/png")

GIVEN = {
    DOCUMENT.digest: PDF,
    OTHER_DOCUMENT.digest: OTHER_PDF,
    PHOTO.digest: PNG,
}


def data_url(
    content: bytes,
    media_type: str,
) -> str:
    """Return the data URL some content is sent in."""

    return f"data:{media_type};base64,{base64.b64encode(content).decode('ascii')}"


def request(
    prompt: Prompt,
    *,
    reads_pdfs: bool = False,
) -> dict[str, Any]:
    """Return the request one prompt is sent as, with every test content given."""

    with giving_prompt_content(GIVEN):
        return openai_compatible_request(
            MODEL,
            prompt,
            identifier=IDENTIFIER,
            reads_pdfs=reads_pdfs,
        )


def reply(
    *,
    content: str | None = "positive",
    usage: dict[str, Any] | None = None,
    model: str | None = "vendor/model-1-2026-10",
) -> dict[str, Any]:
    """Return a chat completion reply."""

    body: dict[str, Any] = {
        "id": "completion-1",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
        "usage": usage
        if usage is not None
        else {"prompt_tokens": 1000, "completion_tokens": 250, "total_tokens": 1250},
    }

    if model is not None:
        body["model"] = model

    return body


def complete(
    answer: httpx.Response | Exception,
    *,
    api_key: str | None = "test-key",
    base_url: str = BASE_URL,
    pricing: ModelPricing | None = None,
    prompt: Prompt | None = None,
) -> tuple[ModelResponse, list[httpx.Request]]:
    """Complete one prompt against a stand-in server, and return the reply and its requests."""

    seen: list[httpx.Request] = []

    async def handler(sent: httpx.Request) -> httpx.Response:
        seen.append(sent)

        if isinstance(answer, Exception):
            raise answer

        return answer

    model = OpenAICompatibleLanguageModel(
        OpenAICompatibleConfiguration(
            base_url=base_url,
            api_key=SecretStr(api_key) if api_key is not None else None,
        ),
        provider=PROVIDER,
        model=MODEL,
        pricing=pricing,
        transport=httpx.MockTransport(handler),
    )

    response = asyncio.run(model.complete(prompt or Prompt(text="Classify this.")))

    return response, seen


#
# Requests
#


def test_a_prompt_of_text_is_one_user_message_of_text() -> None:
    assert request(Prompt(text="Classify this.")) == {
        "model": MODEL,
        "messages": [{"role": "user", "content": "Classify this."}],
    }


def test_text_and_an_image_are_sent_as_parts_in_order() -> None:
    prompt = Prompt(
        parts=(
            TextPart(text="What is in the picture?"),
            ContentPart(content=PHOTO),
            TextPart(text="Answer in one word."),
        )
    )

    assert request(prompt)["messages"] == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "What is in the picture?"},
                {"type": "image_url", "image_url": {"url": data_url(PNG, "image/png")}},
                {"type": "text", "text": "Answer in one word."},
            ],
        }
    ]


def test_pdfs_are_sent_as_numbered_files_to_a_provider_that_reads_them() -> None:
    prompt = Prompt(
        parts=(
            TextPart(text="Compare them."),
            ContentPart(content=DOCUMENT),
            ContentPart(content=OTHER_DOCUMENT),
        )
    )

    content = request(prompt, reads_pdfs=True)["messages"][0]["content"]

    assert content[1:] == [
        {
            "type": "file",
            "file": {
                "filename": "document-1.pdf",
                "file_data": data_url(PDF, "application/pdf"),
            },
        },
        {
            "type": "file",
            "file": {
                "filename": "document-2.pdf",
                "file_data": data_url(OTHER_PDF, "application/pdf"),
            },
        },
    ]


def test_a_pdf_is_refused_before_anything_is_read_when_the_provider_does_not_read_them() -> None:
    prompt = Prompt(parts=(TextPart(text="Summarize."), ContentPart(content=DOCUMENT)))

    with pytest.raises(UnsupportedModelRequestError, match=IDENTIFIER):
        openai_compatible_request(MODEL, prompt, identifier=IDENTIFIER, reads_pdfs=False)


def test_native_citations_are_refused() -> None:
    prompt = Prompt(
        parts=(TextPart(text="Cite it."), ContentPart(content=DOCUMENT)),
        native_citations=True,
    )

    with pytest.raises(UnsupportedModelRequestError, match="native citations"):
        request(prompt, reads_pdfs=True)


def test_content_whose_bytes_were_not_given_is_refused() -> None:
    prompt = Prompt(parts=(TextPart(text="Look."), ContentPart(content=PHOTO)))

    with pytest.raises(PromptContentError, match=IDENTIFIER):
        openai_compatible_request(MODEL, prompt, identifier=IDENTIFIER, reads_pdfs=False)


#
# Replies
#


def test_a_reply_is_read_with_the_providers_billed_cost() -> None:
    usage = {"prompt_tokens": 7, "completion_tokens": 1, "total_tokens": 8, "cost": 0.000012}

    response, seen = complete(httpx.Response(200, json=reply(usage=usage)), pricing=PRICE)

    assert response.text == "positive"
    assert response.provider == PROVIDER
    assert response.model == MODEL
    assert response.resolved_model == "vendor/model-1-2026-10"
    assert (response.prompt_tokens, response.completion_tokens, response.total_tokens) == (
        7,
        1,
        8,
    )
    assert response.estimated_cost_usd == 0.000012
    assert response.cost_basis == "billed"
    assert response.latency_ms >= 0

    (sent,) = seen

    assert str(sent.url) == f"{BASE_URL}/chat/completions"
    assert sent.headers["Authorization"] == "Bearer test-key"
    assert json.loads(sent.content) == {
        "model": MODEL,
        "messages": [{"role": "user", "content": "Classify this."}],
    }


def test_a_reply_without_a_cost_is_priced_from_the_catalog() -> None:
    response, _ = complete(httpx.Response(200, json=reply()), pricing=PRICE)

    assert response.estimated_cost_usd == pytest.approx((1000 * 2.0 + 250 * 8.0) / 1_000_000)
    assert response.cost_basis == "estimated"


def test_a_reply_without_a_cost_or_a_price_costs_an_unknown_amount() -> None:
    response, _ = complete(httpx.Response(200, json=reply()))

    assert response.estimated_cost_usd is None
    assert response.cost_basis is None


def test_a_reply_without_a_total_adds_its_tokens() -> None:
    usage = {"prompt_tokens": 10, "completion_tokens": 5}

    response, _ = complete(httpx.Response(200, json=reply(usage=usage)))

    assert response.total_tokens == 15


def test_a_reply_without_a_model_name_resolves_to_none() -> None:
    response, _ = complete(httpx.Response(200, json=reply(model=None)))

    assert response.resolved_model is None


def test_a_server_without_a_key_is_sent_no_authorization() -> None:
    _, seen = complete(httpx.Response(200, json=reply()), api_key=None)

    assert "Authorization" not in seen[0].headers


def test_a_base_url_ending_in_a_slash_is_reached_the_same() -> None:
    _, seen = complete(httpx.Response(200, json=reply()), base_url=f"{BASE_URL}/")

    assert str(seen[0].url) == f"{BASE_URL}/chat/completions"


#
# Failures
#


def test_a_refused_request_says_its_status() -> None:
    with pytest.raises(ModelExecutionError, match="status 503"):
        complete(httpx.Response(503, json={"error": {"message": "overloaded"}}))


def test_an_unreachable_server_is_an_execution_error() -> None:
    with pytest.raises(ModelExecutionError, match=IDENTIFIER):
        complete(httpx.ConnectError("connection refused"))


@pytest.mark.parametrize(
    "body",
    [
        {"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
        {"choices": [{"message": {"content": "x"}}]},
        {"usage": {"prompt_tokens": 1, "completion_tokens": 1}},
    ],
    ids=["no choices", "no usage", "nothing"],
)
def test_a_reply_that_is_not_a_completion_is_an_execution_error(
    body: dict[str, Any],
) -> None:
    with pytest.raises(ModelExecutionError, match="invalid response"):
        complete(httpx.Response(200, json=body))


def test_a_reply_that_is_not_json_is_an_execution_error() -> None:
    with pytest.raises(ModelExecutionError, match="invalid response"):
        complete(httpx.Response(200, text="<html>bad gateway</html>"))


def test_a_reply_with_no_text_is_an_execution_error() -> None:
    with pytest.raises(ModelExecutionError, match="no text"):
        complete(httpx.Response(200, json=reply(content=None)))


#
# Pricing
#


def test_a_call_is_priced_per_million_tokens() -> None:
    assert estimated_cost(PRICE, prompt_tokens=500_000, completion_tokens=100_000) == (
        pytest.approx(1.8)
    )


def test_an_unpriced_call_has_no_cost() -> None:
    assert estimated_cost(None, prompt_tokens=10, completion_tokens=10) is None


def test_the_model_must_be_named() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        OpenAICompatibleLanguageModel(
            OpenAICompatibleConfiguration(base_url=BASE_URL),
            provider=PROVIDER,
            model="",
        )
