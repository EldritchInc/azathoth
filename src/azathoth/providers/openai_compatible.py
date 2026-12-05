"""Models reached through an OpenAI-shaped chat completions API.

Many providers answer `POST <base URL>/chat/completions` in OpenAI's shape:
gateways, local model servers, and several providers reached directly. This
module is what they share. A provider's integration names the provider,
its base URL and key, and whether it reads PDFs; this module sends prompts
and reads replies.

A prompt of text is sent as one user message of text. A prompt of parts is
sent as one user message of content parts, in order (ADR 0115): text as
`text`, an image as an `image_url` holding a data URL, and a PDF as a
`file` holding one, but only to a provider that reads them. A PDF for a
provider that does not is refused before any content is read, so a model
is never sent a document it would ignore.

A reply's cost is the provider's own when it reports one, and otherwise the
model's catalog price, with the prompt tokens the provider read from its
cache at the cached rate; with neither, it is unknown, never free.
"""

import base64
from time import perf_counter

import httpx
from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, ValidationError

from azathoth.costs import CostBasis
from azathoth.inputs import PDF_MEDIA_TYPE
from azathoth.providers.content import prompt_content_bytes
from azathoth.providers.exceptions import ModelExecutionError, UnsupportedModelRequestError
from azathoth.providers.models import ModelEffort, ModelPricing, ModelResponse, Prompt, TextPart
from azathoth.providers.pricing import estimated_cost
from azathoth.providers.refusals import refusal_message


class OpenAICompatibleConfiguration(BaseModel):
    """Where an OpenAI-shaped API is, and the key it takes.

    A server that takes no key, such as a local one, is given none, and is
    sent no `Authorization` header.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    base_url: str = Field(min_length=1)
    api_key: SecretStr | None = None
    timeout_seconds: float = Field(
        default=60.0,
        gt=0.0,
    )


class _Message(BaseModel):
    """A message of a chat completion."""

    model_config = ConfigDict(frozen=True)

    content: str | None = None


class _Choice(BaseModel):
    """A choice of a chat completion."""

    model_config = ConfigDict(frozen=True)

    message: _Message


class _PromptTokenDetails(BaseModel):
    """What a chat completion says of its prompt's tokens."""

    model_config = ConfigDict(frozen=True)

    cached_tokens: int | None = Field(default=None, ge=0)


class _Usage(BaseModel):
    """What a chat completion used, and what it cost when the provider says."""

    model_config = ConfigDict(frozen=True)

    prompt_tokens: int = Field(ge=0)
    prompt_tokens_details: _PromptTokenDetails | None = None
    completion_tokens: int = Field(ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    cost: float | None = Field(default=None, ge=0.0)


class _Completion(BaseModel):
    """The part of a chat completion Azathoth reads."""

    model_config = ConfigDict(frozen=True)

    model: str | None = None
    choices: tuple[_Choice, ...] = Field(min_length=1)
    usage: _Usage


class OpenAICompatibleLanguageModel:
    """Complete prompts with one model of a provider whose API is OpenAI-shaped."""

    def __init__(
        self,
        configuration: OpenAICompatibleConfiguration,
        *,
        provider: str,
        model: str,
        request_model: str | None = None,
        pricing: ModelPricing | None = None,
        reads_pdfs: bool = False,
        effort: ModelEffort | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create a model; `pricing` is its catalog price, used when the provider reports no cost.

        `request_model` is the name the provider knows the model by, when it
        is not `model`, as a local server's model is named after its server.
        `effort` is sent as `reasoning_effort` on every request (ADR 0152).

        Raises:
            ValueError: The provider or the model is not named.
        """

        if not provider:
            raise ValueError("The provider must not be empty.")

        if not model:
            raise ValueError("The model must not be empty.")

        self._configuration = configuration
        self._provider = provider
        self._model = model
        self._request_model = request_model or model
        self._pricing = pricing
        self._reads_pdfs = reads_pdfs
        self._effort = effort
        self._transport = transport

    @property
    def effort(
        self,
    ) -> ModelEffort | None:
        """Return the effort the model is asked for on every request, if any."""

        return self._effort

    def at_effort(
        self,
        effort: ModelEffort,
    ) -> "OpenAICompatibleLanguageModel":
        """Return the same model, asked for an effort on every request (ADR 0152)."""

        return OpenAICompatibleLanguageModel(
            self._configuration,
            provider=self._provider,
            model=self._model,
            request_model=self._request_model,
            pricing=self._pricing,
            reads_pdfs=self._reads_pdfs,
            effort=effort,
            transport=self._transport,
        )

    @property
    def identifier(
        self,
    ) -> str:
        """Return the provider-qualified model identifier."""

        return f"{self._provider}/{self._model}"

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Complete a rendered prompt.

        Raises:
            UnsupportedModelRequestError: The prompt asks for native
                citations, or shows a PDF the provider does not read.
            PromptContentError: The prompt shows content whose bytes were not
                given; nothing is sent.
            ModelExecutionError: The request failed, or its reply is not a
                completion.
        """

        body = openai_compatible_request(
            self._request_model,
            prompt,
            identifier=self.identifier,
            reads_pdfs=self._reads_pdfs,
            effort=self._effort,
        )
        started_at = perf_counter()

        try:
            response = await self._send(body)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ModelExecutionError(
                f"The request for model {self.identifier!r} failed with status "
                f"{exc.response.status_code}.{refusal_message(exc.response, sent=body)}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ModelExecutionError(f"The request for model {self.identifier!r} failed.") from exc

        latency_ms = round((perf_counter() - started_at) * 1000)

        try:
            completion = _Completion.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ModelExecutionError(
                f"Model {self.identifier!r} returned an invalid response."
            ) from exc

        text = completion.choices[0].message.content

        if text is None:
            raise ModelExecutionError(f"Model {self.identifier!r} returned no text.")

        usage = completion.usage
        details = usage.prompt_tokens_details
        cached = details.cached_tokens if details is not None else None
        cached_prompt_tokens = cached or 0
        cost = usage.cost
        basis: CostBasis | None = "billed"

        if cost is None:
            cost = estimated_cost(
                self._pricing,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                cached_prompt_tokens=cached_prompt_tokens,
            )
            basis = None if cost is None else "estimated"

        return ModelResponse(
            text=text,
            provider=self._provider,
            model=self._model,
            resolved_model=completion.model,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            cached_prompt_tokens=cached_prompt_tokens,
            total_tokens=(
                usage.total_tokens
                if usage.total_tokens is not None
                else usage.prompt_tokens + usage.completion_tokens
            ),
            latency_ms=latency_ms,
            estimated_cost_usd=cost,
            cost_basis=basis,
        )

    async def _send(
        self,
        body: dict[str, JsonValue],
    ) -> httpx.Response:
        """Send one chat completion request."""

        headers: dict[str, str] = {}

        if self._configuration.api_key is not None:
            headers["Authorization"] = f"Bearer {self._configuration.api_key.get_secret_value()}"

        async with httpx.AsyncClient(
            base_url=f"{self._configuration.base_url.rstrip('/')}/",
            timeout=self._configuration.timeout_seconds,
            transport=self._transport,
            headers=headers,
        ) as client:
            return await client.post(
                "chat/completions",
                json=body,
            )


def openai_compatible_request(
    model: str,
    prompt: Prompt,
    *,
    identifier: str,
    reads_pdfs: bool,
    effort: ModelEffort | None = None,
) -> dict[str, JsonValue]:
    """Return the chat completion request that sends one prompt to one model.

    `identifier` is the model's provider-qualified identifier, as errors
    name it. An `effort` is sent as `reasoning_effort` (ADR 0152); without
    one, the request is as it always was.

    Raises:
        UnsupportedModelRequestError: The prompt asks for native citations,
            or shows a PDF and the provider does not read them.
        PromptContentError: The prompt shows content whose bytes were not
            given.
    """

    if prompt.native_citations:
        raise UnsupportedModelRequestError(
            f"Model {identifier!r} cannot return native citations; cite segments in the reply "
            "instead."
        )

    if not reads_pdfs and any(shown.media_type == PDF_MEDIA_TYPE for shown in prompt.contents()):
        raise UnsupportedModelRequestError(
            f"Model {identifier!r} is not sent PDFs by its provider; give it the document's "
            "text instead."
        )

    content: JsonValue = prompt.text

    if prompt.parts:
        parts: list[JsonValue] = []
        documents = 0

        for part in prompt.parts:
            if isinstance(part, TextPart):
                parts.append({"type": "text", "text": part.text})
                continue

            shown = part.content
            data = base64.b64encode(prompt_content_bytes(shown, model=identifier))
            url = f"data:{shown.media_type};base64,{data.decode('ascii')}"

            if shown.media_type == PDF_MEDIA_TYPE:
                documents += 1
                parts.append(
                    {
                        "type": "file",
                        "file": {"filename": f"document-{documents}.pdf", "file_data": url},
                    }
                )
            else:
                parts.append({"type": "image_url", "image_url": {"url": url}})

        content = parts

    body: dict[str, JsonValue] = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
    }

    if effort is not None:
        body["reasoning_effort"] = effort.value

    return body


__all__ = [
    "OpenAICompatibleConfiguration",
    "OpenAICompatibleLanguageModel",
    "openai_compatible_request",
]
