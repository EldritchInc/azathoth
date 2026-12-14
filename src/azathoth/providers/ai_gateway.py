"""The Vercel AI Gateway (ADR 0144).

The Gateway serves many providers' models behind one key. Its catalog,
`GET /v1/models`, lists each model with its modalities, limits and price;
its completions, `POST /v1/chat/completions`, are OpenAI-shaped, so its
models run through the shared OpenAI-shaped client.

A Gateway model is named `ai-gateway/<creator>/<model>`, apart from the
same model reached through OpenRouter or directly, because each route has
its own price, limits and terms. Language, decision (ADR 0150) and
embedding (ADR 0151) models are listed. A decision model takes text and
gives decisions, and an embedding model takes text and gives embeddings,
at `POST /v1/embeddings`; either, priced for its input alone, costs nothing
for its output.
"""

from decimal import Decimal, InvalidOperation
from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from azathoth.providers.ai_gateway_decisions import AIGatewayDecisionModel
from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.exceptions import ModelDiscoveryError
from azathoth.providers.model_timeouts import (
    HOSTED_MODEL_TIMEOUT_SECONDS,
    discovery_timeout_seconds,
)
from azathoth.providers.models import (
    ModelCapability,
    ModelModality,
    ModelPricing,
    efforts_named,
    model_kind,
)
from azathoth.providers.openai_compatible import (
    OpenAICompatibleConfiguration,
    OpenAICompatibleLanguageModel,
)
from azathoth.providers.openai_compatible_embeddings import OpenAICompatibleEmbeddingModel
from azathoth.providers.provider_models import ProviderModel
from azathoth.providers.refusals import discovery_failure
from azathoth.providers.registry import LanguageModelRegistry

AI_GATEWAY_PROVIDER: Final = "ai-gateway"
"""The provider of every Gateway model, as in `ai-gateway/<creator>/<model>`."""

AI_GATEWAY_API_KEY_VARIABLE: Final = "AI_GATEWAY_API_KEY"
"""The variable whose value is an AI Gateway API key; setting it turns the Gateway on."""

AI_GATEWAY_BASE_URL: Final = "https://ai-gateway.vercel.sh/v1"
"""Where the Gateway's API is."""

LANGUAGE_MODEL_TYPE: Final = "language"
"""The catalog's type of a model that completes prompts."""

DECISION_MODEL_TYPE: Final = "decision"
"""The catalog's type of a model that answers typed questions (ADR 0150)."""

EMBEDDING_MODEL_TYPE: Final = "embedding"
"""The catalog's type of a model that turns texts into vectors (ADR 0151)."""

_MODALITIES: Final = {
    "text": ModelModality.TEXT,
    "image": ModelModality.IMAGE,
    "pdf": ModelModality.FILE,
    "audio": ModelModality.AUDIO,
    "video": ModelModality.VIDEO,
}
"""The catalog's modalities, as Azathoth names them; a PDF is a file."""

_PER_MILLION: Final = Decimal(1_000_000)


class _Modalities(BaseModel):
    """A catalog model's modalities."""

    model_config = ConfigDict(frozen=True)

    input: tuple[str, ...] = ()
    output: tuple[str, ...] = ()


class _Pricing(BaseModel):
    """A catalog model's price, per token, as decimal strings."""

    model_config = ConfigDict(frozen=True)

    input: str | None = None
    output: str | None = None
    input_cache_read: str | None = None
    input_cache_write: str | None = None


class _ReasoningOption(BaseModel):
    """One control the catalog says a model's reasoning takes: `effort` lists its values."""

    model_config = ConfigDict(frozen=True)

    type: str
    values: tuple[str, ...] = ()


class _Model(BaseModel):
    """A model of the Gateway's catalog."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    name: str | None = None
    type: str | None = None
    context_window: int | None = None
    max_tokens: int | None = None
    tags: tuple[str, ...] = ()
    modalities: _Modalities = _Modalities(input=("text",), output=("text",))
    supported_parameters: tuple[str, ...] = ()
    reasoning_options: tuple[_ReasoningOption, ...] = ()
    pricing: _Pricing | None = None


class _Catalog(BaseModel):
    """The Gateway's catalog."""

    model_config = ConfigDict(frozen=True)

    data: tuple[_Model, ...]


class AIGatewayModelDirectory:
    """Discover the language, decision and embedding models the AI Gateway serves."""

    def __init__(
        self,
        configuration: OpenAICompatibleConfiguration,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._configuration = configuration
        self._transport = transport

    @property
    def provider(
        self,
    ) -> str:
        """Return the Gateway's provider identifier."""

        return AI_GATEWAY_PROVIDER

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return every language, decision and embedding model the Gateway's catalog lists.

        Raises:
            ModelDiscoveryError: The catalog could not be read.
        """

        return tuple(
            _decision_model(model)
            if model.type == DECISION_MODEL_TYPE
            else _embedding_model(model)
            if model.type == EMBEDDING_MODEL_TYPE
            else _normalize(model)
            for model in await self._catalog()
            if model.type in (LANGUAGE_MODEL_TYPE, DECISION_MODEL_TYPE, EMBEDDING_MODEL_TYPE)
        )

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one model the Gateway lists, or None when it lists none by that name.

        Raises:
            ModelDiscoveryError: The catalog could not be read.
        """

        if not identifier:
            raise ValueError("AI Gateway model identifier must not be empty.")

        return next((model for model in await self.models() if model.model == identifier), None)

    async def _catalog(
        self,
    ) -> tuple[_Model, ...]:
        """Read the Gateway's catalog."""

        headers: dict[str, str] = {}

        if self._configuration.api_key is not None:
            headers["Authorization"] = f"Bearer {self._configuration.api_key.get_secret_value()}"

        try:
            async with httpx.AsyncClient(
                base_url=f"{self._configuration.base_url.rstrip('/')}/",
                timeout=discovery_timeout_seconds(self._configuration.timeout_seconds),
                transport=self._transport,
                headers=headers,
            ) as client:
                response = await client.get("models")

            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ModelDiscoveryError(discovery_failure("AI Gateway", exc)) from exc

        try:
            return _Catalog.model_validate(response.json()).data
        except (ValueError, ValidationError) as exc:
            raise ModelDiscoveryError("AI Gateway returned invalid model catalog data.") from exc


class AIGatewayModelRegistryLoader:
    """Build executable Gateway models from catalog metadata."""

    def __init__(
        self,
        configuration: OpenAICompatibleConfiguration,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._configuration = configuration
        self._transport = transport

    def load_registry(
        self,
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Build one model for every Gateway language model in the catalog, at its catalog price.

        A model the catalog says reads files is sent PDFs; any other is not.
        A decision model completes no prompts, and is built to answer
        questions at `POST /v1/decisions` instead (ADR 0150), and an
        embedding model to embed texts at `POST /v1/embeddings` (ADR 0151).
        """

        models = {
            metadata.identifier: OpenAICompatibleLanguageModel(
                self._configuration,
                provider=AI_GATEWAY_PROVIDER,
                model=metadata.model,
                pricing=metadata.pricing,
                reads_pdfs=ModelModality.FILE in metadata.input_modalities,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider(AI_GATEWAY_PROVIDER)
            if model_kind(metadata.output_modalities) is None
        }
        decision_models = {
            metadata.identifier: AIGatewayDecisionModel(
                self._configuration,
                model=metadata.model,
                pricing=metadata.pricing,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider(AI_GATEWAY_PROVIDER)
            if ModelModality.DECISION in metadata.output_modalities
        }

        embedding_models = {
            metadata.identifier: OpenAICompatibleEmbeddingModel(
                self._configuration,
                provider=AI_GATEWAY_PROVIDER,
                model=metadata.model,
                pricing=metadata.pricing,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider(AI_GATEWAY_PROVIDER)
            if ModelModality.EMBEDDINGS in metadata.output_modalities
        }

        return LanguageModelRegistry(
            models=models,
            decision_models=decision_models,
            embedding_models=embedding_models,
        )


def ai_gateway_configuration(
    api_key: str,
    *,
    timeout_seconds: float = HOSTED_MODEL_TIMEOUT_SECONDS,
) -> OpenAICompatibleConfiguration:
    """Return the configuration that reaches the Gateway with a key.

    A model or decision call may take `timeout_seconds`; listing the
    Gateway's models takes 30 seconds at most.
    """

    return OpenAICompatibleConfiguration(
        base_url=AI_GATEWAY_BASE_URL,
        api_key=SecretStr(api_key),
        timeout_seconds=timeout_seconds,
    )


def _normalize(
    model: _Model,
) -> ProviderModel:
    """Translate a catalog model into provider-neutral model state."""

    input_modalities = _modalities(model.modalities.input)
    capabilities: set[ModelCapability] = set()

    if "tool-use" in model.tags:
        capabilities.add(ModelCapability.TOOL_USE)

    if "vision" in model.tags or ModelModality.IMAGE in input_modalities:
        capabilities.add(ModelCapability.VISION)

    if "structured_outputs" in model.supported_parameters:
        capabilities.add(ModelCapability.STRUCTURED_OUTPUT)

    return ProviderModel(
        provider=AI_GATEWAY_PROVIDER,
        model=model.id,
        display_name=model.name or model.id,
        input_modalities=input_modalities or frozenset({ModelModality.TEXT}),
        output_modalities=_modalities(model.modalities.output) or frozenset({ModelModality.TEXT}),
        capabilities=frozenset(capabilities),
        context_window_tokens=_positive_or_none(model.context_window),
        maximum_output_tokens=_positive_or_none(model.max_tokens),
        pricing=_pricing(model.pricing),
        efforts=efforts_named(
            value
            for option in model.reasoning_options
            if option.type == "effort"
            for value in option.values
        ),
    )


def _decision_model(
    model: _Model,
) -> ProviderModel:
    """Translate a catalog decision model: text in, decisions out, priced by its input."""

    return ProviderModel(
        provider=AI_GATEWAY_PROVIDER,
        model=model.id,
        display_name=model.name or model.id,
        input_modalities=frozenset({ModelModality.TEXT}),
        output_modalities=frozenset({ModelModality.DECISION}),
        context_window_tokens=_positive_or_none(model.context_window),
        pricing=_pricing(model.pricing, output_optional=True),
    )


def _embedding_model(
    model: _Model,
) -> ProviderModel:
    """Translate a catalog embedding model: text in, embeddings out, priced by its input."""

    return ProviderModel(
        provider=AI_GATEWAY_PROVIDER,
        model=model.id,
        display_name=model.name or model.id,
        input_modalities=frozenset({ModelModality.TEXT}),
        output_modalities=frozenset({ModelModality.EMBEDDINGS}),
        context_window_tokens=_positive_or_none(model.context_window),
        pricing=_pricing(model.pricing, output_optional=True),
    )


def _modalities(
    names: tuple[str, ...],
) -> frozenset[ModelModality]:
    """Translate the modalities Azathoth knows, leaving out the rest."""

    return frozenset(_MODALITIES[name] for name in names if name in _MODALITIES)


def _pricing(
    pricing: _Pricing | None,
    *,
    output_optional: bool = False,
) -> ModelPricing | None:
    """Translate a per-token price to a per-million one; a missing or negative price is none.

    A model priced in tiers by context size takes its base price; the
    cached rate is kept when the catalog gives a usable one. A decision
    model priced for its input alone, `output_optional`, costs nothing for
    its output.
    """

    if pricing is None:
        return None

    prompt = _per_million(pricing.input)
    completion = 0.0 if output_optional and pricing.output is None else _per_million(pricing.output)

    if prompt is None or completion is None:
        return None

    return ModelPricing(
        input_usd_per_million_tokens=prompt,
        output_usd_per_million_tokens=completion,
        cached_input_usd_per_million_tokens=_per_million(pricing.input_cache_read),
        cache_write_input_usd_per_million_tokens=_per_million(pricing.input_cache_write),
    )


def _per_million(
    per_token: str | None,
) -> float | None:
    """Return a per-token price per million tokens, or None when it is missing or unusable."""

    if per_token is None:
        return None

    try:
        price = Decimal(per_token)
    except InvalidOperation:
        return None

    if not price.is_finite() or price < 0:
        return None

    return float(price * _PER_MILLION)


def _positive_or_none(
    value: int | None,
) -> int | None:
    """Normalize a missing or non-positive limit to unknown."""

    if value is None or value <= 0:
        return None

    return value


__all__ = [
    "AI_GATEWAY_API_KEY_VARIABLE",
    "AI_GATEWAY_BASE_URL",
    "AI_GATEWAY_PROVIDER",
    "AIGatewayModelDirectory",
    "AIGatewayModelRegistryLoader",
    "ai_gateway_configuration",
]
