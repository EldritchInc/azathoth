"""Embedding models reached through an OpenAI-shaped embeddings API (ADR 0151).

Gateways, providers reached directly and local servers answer
`POST <base URL>/embeddings` in OpenAI's shape: texts in, one vector per
text out, each with its `index`, and the tokens read. This module is what
they share, as `openai_compatible` is for chat completions.

Texts are sent in batches of at most `batch_size`, and the vectors put back
in the order the texts were given. A dimension is sent only when asked
for. A call's cost is the provider's own bill when every batch reports one,
as `usage.cost` (OpenRouter) or the AI Gateway's `providerMetadata.gateway.cost`,
and otherwise the model's catalog price; with neither, it is unknown.
"""

import math
from decimal import Decimal, InvalidOperation
from time import perf_counter
from typing import Final

import httpx
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, JsonValue, ValidationError

from azathoth.costs import CostBasis
from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.embeddings import EmbeddingModel, EmbeddingRequest, EmbeddingResponse
from azathoth.providers.exceptions import ModelExecutionError
from azathoth.providers.models import ModelModality, ModelPricing
from azathoth.providers.openai_compatible import OpenAICompatibleConfiguration
from azathoth.providers.pricing import estimated_cost
from azathoth.providers.refusals import refusal_message

DEFAULT_EMBEDDING_BATCH_SIZE: Final = 256
"""How many texts one request embeds, unless a provider allows another number."""


class _Embedding(BaseModel):
    """One vector of a reply, by the index of its text."""

    model_config = ConfigDict(frozen=True)

    index: int = Field(ge=0)
    embedding: tuple[float, ...]


class _Usage(BaseModel):
    """What a reply says it read, and what it charged."""

    model_config = ConfigDict(frozen=True)

    prompt_tokens: int = Field(ge=0)
    cost: float | None = Field(default=None, ge=0.0)


class _Gateway(BaseModel):
    """What the AI Gateway says about a call it routed."""

    model_config = ConfigDict(frozen=True)

    cost: str | None = None


class _Metadata(BaseModel):
    """A reply's provider metadata."""

    model_config = ConfigDict(frozen=True)

    gateway: _Gateway | None = None


class _Reply(BaseModel):
    """An OpenAI-shaped embeddings reply."""

    model_config = ConfigDict(frozen=True)

    data: tuple[_Embedding, ...]
    usage: _Usage
    provider_metadata: _Metadata | None = Field(
        default=None,
        validation_alias=AliasChoices("providerMetadata", "provider_metadata"),
    )

    @property
    def billed(
        self,
    ) -> float | None:
        """Return what the provider says it charged, or None when it does not say."""

        if self.usage.cost is not None:
            return self.usage.cost

        gateway = self.provider_metadata.gateway if self.provider_metadata else None

        if gateway is None or gateway.cost is None:
            return None

        try:
            cost = Decimal(gateway.cost)
        except InvalidOperation:
            return None

        return float(cost) if cost.is_finite() and cost >= 0 else None


class _Error(BaseModel):
    """What a refused request says went wrong."""

    model_config = ConfigDict(frozen=True)

    type: str | None = None
    code: JsonValue = None


class _Refusal(BaseModel):
    """A refused request's body."""

    model_config = ConfigDict(frozen=True)

    error: _Error


class OpenAICompatibleEmbeddingModel:
    """One embedding model reached through an OpenAI-shaped embeddings API."""

    def __init__(
        self,
        configuration: OpenAICompatibleConfiguration,
        *,
        provider: str,
        model: str,
        request_model: str | None = None,
        pricing: ModelPricing | None,
        batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if batch_size < 1:
            raise ValueError("An embedding batch must hold at least one text.")

        self._configuration = configuration
        self._provider = provider
        self._model = model
        self._request_model = request_model or model
        self._pricing = pricing
        self._batch_size = batch_size
        self._transport = transport

    @property
    def identifier(
        self,
    ) -> str:
        """Return the provider-qualified model identifier."""

        return f"{self._provider}/{self._model}"

    async def embed(
        self,
        request: EmbeddingRequest,
    ) -> EmbeddingResponse:
        """Return one vector per text of the request, in its order.

        Raises:
            ModelExecutionError: A request failed, or its reply does not give
                one vector per text sent, or gives vectors of a dimension
                other than the one asked for.
        """

        started_at = perf_counter()
        vectors: list[tuple[float, ...]] = []
        prompt_tokens = 0
        billed: list[float | None] = []

        for start in range(0, len(request.texts), self._batch_size):
            batch = request.texts[start : start + self._batch_size]
            reply = await self._embed_batch(batch, dimensions=request.dimensions)

            vectors.extend(self._in_order(reply, len(batch)))
            prompt_tokens += reply.usage.prompt_tokens
            billed.append(reply.billed)

        if request.dimensions is not None and any(
            len(vector) != request.dimensions for vector in vectors
        ):
            raise ModelExecutionError(
                f"Embedding model {self.identifier!r} returned vectors of another dimension "
                f"than the {request.dimensions} asked for."
            )

        cost: float | None
        basis: CostBasis | None

        if all(charge is not None for charge in billed):
            cost = math.fsum(charge for charge in billed if charge is not None)
            basis = "billed"
        else:
            cost = estimated_cost(self._pricing, prompt_tokens=prompt_tokens, completion_tokens=0)
            basis = None if cost is None else "estimated"

        try:
            return EmbeddingResponse(
                vectors=tuple(vectors),
                provider=self._provider,
                model=self._model,
                prompt_tokens=prompt_tokens,
                latency_ms=round((perf_counter() - started_at) * 1000),
                estimated_cost_usd=cost,
                cost_basis=basis,
            )
        except ValidationError as exc:
            raise ModelExecutionError(
                f"Embedding model {self.identifier!r} returned vectors that cannot be compared: "
                "empty, or of more than one dimension."
            ) from exc

    async def _embed_batch(
        self,
        texts: tuple[str, ...],
        *,
        dimensions: int | None,
    ) -> _Reply:
        """Embed one batch of texts."""

        body: dict[str, JsonValue] = {
            "model": self._request_model,
            "input": list(texts),
            "encoding_format": "float",
        }

        if dimensions is not None:
            body["dimensions"] = dimensions

        headers: dict[str, str] = {}

        if self._configuration.api_key is not None:
            headers["Authorization"] = f"Bearer {self._configuration.api_key.get_secret_value()}"

        try:
            async with httpx.AsyncClient(
                base_url=f"{self._configuration.base_url.rstrip('/')}/",
                timeout=self._configuration.timeout_seconds,
                transport=self._transport,
                headers=headers,
            ) as client:
                response = await client.post("embeddings", json=body)

            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ModelExecutionError(
                f"The embedding request for model {self.identifier!r} failed with status "
                f"{exc.response.status_code}{_what_went_wrong(exc.response)}."
                f"{refusal_message(exc.response, sent=body)}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ModelExecutionError(
                f"The embedding request for model {self.identifier!r} failed."
            ) from exc

        try:
            return _Reply.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ModelExecutionError(
                f"Embedding model {self.identifier!r} returned an invalid response."
            ) from exc

    def _in_order(
        self,
        reply: _Reply,
        count: int,
    ) -> list[tuple[float, ...]]:
        """Return a batch's vectors in the order of its texts.

        Raises:
            ModelExecutionError: The reply does not give one vector for each
                text sent.
        """

        by_index = {embedding.index: embedding.embedding for embedding in reply.data}

        if len(reply.data) != count or sorted(by_index) != list(range(count)):
            raise ModelExecutionError(
                f"Embedding model {self.identifier!r} did not return one vector for each of "
                f"the {count} texts sent."
            )

        return [by_index[index] for index in range(count)]


def catalog_embedding_models(
    catalog: ModelCatalog,
    *,
    provider: str,
    configuration: OpenAICompatibleConfiguration,
    batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, EmbeddingModel]:
    """Return an embedding model for every one of a provider's in the catalog, at its price."""

    return {
        metadata.identifier: OpenAICompatibleEmbeddingModel(
            configuration,
            provider=provider,
            model=metadata.model,
            pricing=metadata.pricing,
            batch_size=batch_size,
            transport=transport,
        )
        for metadata in catalog.models_for_provider(provider)
        if ModelModality.EMBEDDINGS in metadata.output_modalities
    }


def _what_went_wrong(
    response: httpx.Response,
) -> str:
    """Return the provider's error type, when its refusal names one."""

    try:
        error = _Refusal.model_validate(response.json()).error
    except (ValueError, ValidationError):
        return ""

    if error.type:
        return f": {error.type}"

    if isinstance(error.code, str) and error.code:
        return f": {error.code}"

    return ""


__all__ = [
    "DEFAULT_EMBEDDING_BATCH_SIZE",
    "OpenAICompatibleEmbeddingModel",
    "catalog_embedding_models",
]
