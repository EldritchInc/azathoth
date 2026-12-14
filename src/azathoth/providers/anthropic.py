"""Anthropic, reached directly (ADR 0147).

`ANTHROPIC_API_KEY` turns Anthropic on. Its models are listed from
`GET /v1/models`, every page of it, as `anthropic/<id>`. What each can take
comes from its listing: `image_input` is vision and image input, `pdf_input`
is file input, and `structured_outputs` is structured output; every model
uses tools. Its limits are `max_input_tokens` and `max_tokens`. Retired
models are not listed.

Anthropic's listing names no price, so its models are priced by the prices
document (ADR 0146), or not at all.

A prompt is sent to `POST /v1/messages` as one user message: text, images as
base64 image blocks, and PDFs as base64 document blocks, cited when the
prompt asks for native citations (ADR 0116). A prompt that shows content
marks one cache breakpoint after the last of it, so a document asked many
questions is read from Anthropic's cache. Anthropic's `input_tokens` counts
only the tokens neither read from nor written to its cache; a reply's prompt
tokens are all three, with those read and written counted apart.
"""

import base64
from time import perf_counter
from typing import Any, Final, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, ValidationError

from azathoth.inputs import PDF_MEDIA_TYPE
from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.content import prompt_content_bytes
from azathoth.providers.exceptions import (
    ModelDiscoveryError,
    ModelExecutionError,
    UnsupportedModelRequestError,
)
from azathoth.providers.model_timeouts import HOSTED_MODEL_TIMEOUT_SECONDS
from azathoth.providers.models import (
    ModelCapability,
    ModelEffort,
    ModelModality,
    ModelPricing,
    ModelResponse,
    NativeCitation,
    Prompt,
    TextPart,
)
from azathoth.providers.pricing import estimated_cost
from azathoth.providers.provider_models import ProviderModel
from azathoth.providers.refusals import discovery_failure, refusal_message
from azathoth.providers.registry import LanguageModelRegistry

ANTHROPIC_PROVIDER: Final = "anthropic"
"""The provider of every Anthropic model reached directly, as in `anthropic/<id>`."""

ANTHROPIC_API_KEY_VARIABLE: Final = "ANTHROPIC_API_KEY"
"""The variable whose value is an Anthropic API key; setting it turns Anthropic on."""

ANTHROPIC_BASE_URL: Final = "https://api.anthropic.com/v1"
"""Where Anthropic's API is."""

ANTHROPIC_VERSION: Final = "2023-06-01"
"""The version of Anthropic's API every request names, in `anthropic-version`."""

PAGE_SIZE: Final = 1000
"""The most models one page of the listing holds."""

RETIRED: Final = "retired"
"""The lifecycle of a model no longer available for use."""

DEFAULT_ANTHROPIC_MAX_TOKENS: Final = 8192
"""The output limit a call asks for when its model's listing gives none."""

DISCOVERY_TIMEOUT_SECONDS: Final = 30.0
"""How long one page of the listing is given, however long a call is."""

REFUSAL: Final = "refusal"
"""The stop reason of a reply Anthropic declined to give."""

CACHE_BREAKPOINT: Final[dict[str, JsonValue]] = {"type": "ephemeral"}
"""What marks the end of the part of a prompt Anthropic may cache."""


class AnthropicConfiguration(BaseModel):
    """What Azathoth needs to call Anthropic."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_key: SecretStr
    base_url: str = Field(default=ANTHROPIC_BASE_URL, min_length=1)
    timeout_seconds: float = Field(default=HOSTED_MODEL_TIMEOUT_SECONDS, gt=0.0)
    """How long a call is given: long, since a model may write up to its output limit."""

    def headers(
        self,
    ) -> dict[str, str]:
        """Return the headers every request to Anthropic carries."""

        return {
            "x-api-key": self.api_key.get_secret_value(),
            "anthropic-version": ANTHROPIC_VERSION,
        }


class _Support(BaseModel):
    """Whether a model supports one capability."""

    model_config = ConfigDict(frozen=True)

    supported: bool = False


class _Effort(BaseModel):
    """Which effort levels a model takes, of those Azathoth asks for (ADR 0152)."""

    model_config = ConfigDict(frozen=True)

    supported: bool = False
    low: _Support = _Support()
    medium: _Support = _Support()
    high: _Support = _Support()

    @property
    def efforts(
        self,
    ) -> frozenset[ModelEffort]:
        """Return the efforts the model takes: none unless it takes effort at all."""

        if not self.supported:
            return frozenset()

        levels = {
            ModelEffort.LOW: self.low,
            ModelEffort.MEDIUM: self.medium,
            ModelEffort.HIGH: self.high,
        }

        return frozenset(effort for effort, support in levels.items() if support.supported)


class _Capabilities(BaseModel):
    """The part of a model's capabilities Azathoth reads."""

    model_config = ConfigDict(frozen=True)

    image_input: _Support = _Support()
    pdf_input: _Support = _Support()
    structured_outputs: _Support = _Support()
    effort: _Effort = _Effort()


class _Model(BaseModel):
    """One model of Anthropic's listing."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    display_name: str | None = None
    lifecycle: str | None = None
    max_input_tokens: int | None = None
    max_tokens: int | None = None
    capabilities: _Capabilities | None = None


class _Page(BaseModel):
    """One page of Anthropic's listing."""

    model_config = ConfigDict(frozen=True)

    data: tuple[_Model, ...]
    has_more: bool = False
    last_id: str | None = None


class AnthropicModelDirectory:
    """Discover the models Anthropic serves."""

    def __init__(
        self,
        configuration: AnthropicConfiguration,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._configuration = configuration
        self._transport = transport

    @property
    def provider(
        self,
    ) -> str:
        """Return Anthropic's provider identifier."""

        return ANTHROPIC_PROVIDER

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return every model Anthropic lists that is not retired, every page of them.

        Raises:
            ModelDiscoveryError: A page could not be read, or the listing
                pages without end.
        """

        models: list[ProviderModel] = []
        after: str | None = None

        async with httpx.AsyncClient(
            base_url=f"{self._configuration.base_url.rstrip('/')}/",
            timeout=min(self._configuration.timeout_seconds, DISCOVERY_TIMEOUT_SECONDS),
            transport=self._transport,
            headers=self._configuration.headers(),
        ) as client:
            while True:
                page = await _page(client, after)

                models.extend(
                    _normalize(model) for model in page.data if model.lifecycle != RETIRED
                )

                if not page.has_more:
                    return tuple(models)

                if page.last_id is None or page.last_id == after:
                    raise ModelDiscoveryError(
                        "Anthropic's model listing pages without end; its models were not read."
                    )

                after = page.last_id

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one model Anthropic lists, or None when it lists none by that identifier.

        Raises:
            ModelDiscoveryError: The listing could not be read.
        """

        if not identifier:
            raise ValueError("Anthropic model identifier must not be empty.")

        return next((model for model in await self.models() if model.model == identifier), None)


class _Citation(BaseModel):
    """One citation Anthropic returned of a document the prompt showed."""

    model_config = ConfigDict(frozen=True)

    type: str = ""
    cited_text: str = ""
    document_index: int | None = Field(default=None, ge=0)
    start_page_number: int | None = None
    end_page_number: int | None = None

    def native(
        self,
        supports: str,
    ) -> NativeCitation | None:
        """Return the citation, provider-neutral, or None when it names no text of a document.

        Anthropic's `end_page_number` is exclusive; a native citation names
        the last page the text lies on.
        """

        if self.document_index is None or not self.cited_text:
            return None

        pages: tuple[int, int] | None = None

        if self.type == "page_location" and self.start_page_number is not None:
            end = self.end_page_number
            last = self.start_page_number if end is None else max(self.start_page_number, end - 1)
            pages = (self.start_page_number, last)

        return NativeCitation(
            document=self.document_index,
            quote=self.cited_text,
            pages=pages,
            supports=supports,
        )


class _Block(BaseModel):
    """One block of a reply's content; its text blocks are the answer."""

    model_config = ConfigDict(frozen=True)

    type: str
    text: str | None = None
    citations: tuple[_Citation, ...] | None = None


class _Usage(BaseModel):
    """What a call used, as Anthropic counts it."""

    model_config = ConfigDict(frozen=True)

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_input_tokens: int | None = Field(default=None, ge=0)
    cache_creation_input_tokens: int | None = Field(default=None, ge=0)


class _Message(BaseModel):
    """The part of Anthropic's reply Azathoth reads."""

    model_config = ConfigDict(frozen=True)

    model: str | None = None
    content: tuple[_Block, ...]
    stop_reason: str | None = None
    usage: _Usage


class AnthropicLanguageModel:
    """Complete prompts with one of Anthropic's models, through its Messages API."""

    def __init__(
        self,
        configuration: AnthropicConfiguration,
        *,
        model: str,
        max_tokens: int = DEFAULT_ANTHROPIC_MAX_TOKENS,
        pricing: ModelPricing | None = None,
        reads_pdfs: bool = True,
        effort: ModelEffort | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create a model; `max_tokens` is the output limit each call asks for.

        `effort` is sent as `output_config.effort` on every call (ADR 0152).

        Raises:
            ValueError: The model is not named, or the limit is not positive.
        """

        if not model:
            raise ValueError("Anthropic model must not be empty.")

        if max_tokens <= 0:
            raise ValueError("An Anthropic call's output limit must be positive.")

        self._configuration = configuration
        self._model = model
        self._max_tokens = max_tokens
        self._pricing = pricing
        self._reads_pdfs = reads_pdfs
        self._effort = effort
        self._transport = transport

    @property
    def effort(
        self,
    ) -> ModelEffort | None:
        """Return the effort the model is asked for on every call, if any."""

        return self._effort

    def at_effort(
        self,
        effort: ModelEffort,
    ) -> "AnthropicLanguageModel":
        """Return the same model, asked for an effort on every call (ADR 0152)."""

        return AnthropicLanguageModel(
            self._configuration,
            model=self._model,
            max_tokens=self._max_tokens,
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

        return f"{ANTHROPIC_PROVIDER}/{self._model}"

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Complete a rendered prompt.

        Raises:
            UnsupportedModelRequestError: The prompt shows a PDF the model
                does not read; nothing is sent.
            PromptContentError: The prompt shows content whose bytes were not
                given; nothing is sent.
            ModelExecutionError: The call failed, its reply is not a message,
                or Anthropic refused to answer.
        """

        body = anthropic_request(
            self._model,
            prompt,
            max_tokens=self._max_tokens,
            reads_pdfs=self._reads_pdfs,
            effort=self._effort,
        )
        started_at = perf_counter()

        try:
            async with httpx.AsyncClient(
                base_url=f"{self._configuration.base_url.rstrip('/')}/",
                timeout=self._configuration.timeout_seconds,
                transport=self._transport,
                headers=self._configuration.headers(),
            ) as client:
                response = await client.post("messages", json=body)

            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ModelExecutionError(
                f"The request for model {self.identifier!r} failed with status "
                f"{exc.response.status_code}{_error_type(exc.response)}."
                f"{refusal_message(exc.response, sent=body)}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ModelExecutionError(f"The request for model {self.identifier!r} failed.") from exc

        latency_ms = round((perf_counter() - started_at) * 1000)

        try:
            reply = _Message.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ModelExecutionError(
                f"Model {self.identifier!r} returned an invalid response."
            ) from exc

        if reply.stop_reason == REFUSAL:
            raise ModelExecutionError(f"Model {self.identifier!r} refused to answer.")

        usage = reply.usage
        cached = usage.cache_read_input_tokens or 0
        written = usage.cache_creation_input_tokens or 0
        prompt_tokens = usage.input_tokens + cached + written
        cost = estimated_cost(
            self._pricing,
            prompt_tokens=prompt_tokens,
            completion_tokens=usage.output_tokens,
            cached_prompt_tokens=cached,
            cache_write_prompt_tokens=written,
        )
        texts = [block for block in reply.content if block.type == "text"]

        return ModelResponse(
            text="".join(block.text or "" for block in texts),
            citations=tuple(
                native
                for block in texts
                for citation in block.citations or ()
                if (native := citation.native(block.text or "")) is not None
            ),
            provider=ANTHROPIC_PROVIDER,
            model=self._model,
            resolved_model=reply.model,
            prompt_tokens=prompt_tokens,
            completion_tokens=usage.output_tokens,
            total_tokens=prompt_tokens + usage.output_tokens,
            cached_prompt_tokens=cached,
            cache_write_prompt_tokens=written,
            latency_ms=latency_ms,
            estimated_cost_usd=cost,
            cost_basis=None if cost is None else "estimated",
        )


class AnthropicModelRegistryLoader:
    """Build executable Anthropic models from catalog metadata."""

    def __init__(
        self,
        configuration: AnthropicConfiguration,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._configuration = configuration
        self._transport = transport

    def load_registry(
        self,
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Build one model for every Anthropic model in the catalog.

        Each asks for its listed output limit, or the default when none is
        listed, is priced at its catalog price, and reads PDFs when its
        catalog entry takes the `file` modality.
        """

        models = {
            metadata.identifier: AnthropicLanguageModel(
                self._configuration,
                model=metadata.model,
                max_tokens=metadata.maximum_output_tokens or DEFAULT_ANTHROPIC_MAX_TOKENS,
                pricing=metadata.pricing,
                reads_pdfs=ModelModality.FILE in metadata.input_modalities,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider(ANTHROPIC_PROVIDER)
        }

        return LanguageModelRegistry(models=models)


def anthropic_request(
    model: str,
    prompt: Prompt,
    *,
    max_tokens: int,
    reads_pdfs: bool = True,
    effort: ModelEffort | None = None,
) -> dict[str, JsonValue]:
    """Return the Messages request that sends one prompt to one Anthropic model.

    An `effort` is sent as `output_config.effort` (ADR 0152); without one,
    the request is as it always was.

    Raises:
        UnsupportedModelRequestError: The prompt shows a PDF and the model
            does not read them.
        PromptContentError: The prompt shows content whose bytes were not
            given.
    """

    identifier = f"{ANTHROPIC_PROVIDER}/{model}"

    if not reads_pdfs and any(shown.media_type == PDF_MEDIA_TYPE for shown in prompt.contents()):
        raise UnsupportedModelRequestError(
            f"Model {identifier!r} does not read PDFs; give it the document's text instead."
        )

    content: JsonValue = prompt.text

    if prompt.parts:
        blocks: list[dict[str, JsonValue]] = []
        documents = 0
        last_shown: dict[str, JsonValue] | None = None

        for part in prompt.parts:
            if isinstance(part, TextPart):
                blocks.append({"type": "text", "text": part.text})
                continue

            shown = part.content
            source: dict[str, JsonValue] = {
                "type": "base64",
                "media_type": shown.media_type,
                "data": base64.b64encode(prompt_content_bytes(shown, model=identifier)).decode(
                    "ascii"
                ),
            }
            kind: Literal["document", "image"] = (
                "document" if shown.media_type == PDF_MEDIA_TYPE else "image"
            )
            block: dict[str, JsonValue] = {"type": kind, "source": source}

            if kind == "document":
                documents += 1
                block["title"] = f"document-{documents}"

                if prompt.native_citations:
                    block["citations"] = {"enabled": True}

            blocks.append(block)
            last_shown = block

        if last_shown is not None:
            last_shown["cache_control"] = dict(CACHE_BREAKPOINT)

        content = list[JsonValue](blocks)

    body: dict[str, JsonValue] = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": content}],
    }

    if effort is not None:
        body["output_config"] = {"effort": effort.value}

    return body


def _error_type(
    response: httpx.Response,
) -> str:
    """Return Anthropic's type of a refused request's error, in parentheses, or nothing."""

    try:
        body: Any = response.json()
    except ValueError:
        return ""

    error = body.get("error") if isinstance(body, dict) else None
    kind = error.get("type") if isinstance(error, dict) else None

    return f" ({kind})" if isinstance(kind, str) and kind else ""


async def _page(
    client: httpx.AsyncClient,
    after: str | None,
) -> _Page:
    """Read one page of the listing, after the model `after` names when it names one."""

    params: dict[str, str | int] = {"limit": PAGE_SIZE}

    if after is not None:
        params["after_id"] = after

    try:
        response = await client.get("models", params=params)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ModelDiscoveryError(discovery_failure("Anthropic", exc)) from exc

    try:
        return _Page.model_validate(response.json())
    except (ValueError, ValidationError) as exc:
        raise ModelDiscoveryError("Anthropic returned invalid model listing data.") from exc


def _normalize(
    model: _Model,
) -> ProviderModel:
    """Translate one listed model into provider-neutral model state."""

    inputs = {ModelModality.TEXT}
    capabilities = {ModelCapability.TOOL_USE}
    listed = model.capabilities

    if listed is not None:
        if listed.image_input.supported:
            inputs.add(ModelModality.IMAGE)
            capabilities.add(ModelCapability.VISION)

        if listed.pdf_input.supported:
            inputs.add(ModelModality.FILE)

        if listed.structured_outputs.supported:
            capabilities.add(ModelCapability.STRUCTURED_OUTPUT)

    return ProviderModel(
        provider=ANTHROPIC_PROVIDER,
        model=model.id,
        display_name=model.display_name or model.id,
        input_modalities=frozenset(inputs),
        capabilities=frozenset(capabilities),
        context_window_tokens=_positive_or_none(model.max_input_tokens),
        maximum_output_tokens=_positive_or_none(model.max_tokens),
        efforts=listed.effort.efforts if listed is not None else frozenset(),
    )


def _positive_or_none(
    value: int | None,
) -> int | None:
    """Normalize a missing or non-positive limit to unknown."""

    if value is None or value <= 0:
        return None

    return value


__all__ = [
    "ANTHROPIC_API_KEY_VARIABLE",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_PROVIDER",
    "ANTHROPIC_VERSION",
    "DEFAULT_ANTHROPIC_MAX_TOKENS",
    "AnthropicConfiguration",
    "AnthropicLanguageModel",
    "AnthropicModelDirectory",
    "AnthropicModelRegistryLoader",
    "anthropic_request",
]
