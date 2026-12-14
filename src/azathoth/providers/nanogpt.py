"""NanoGPT, reached directly (ADR 0148).

`NANOGPT_API_KEY` turns NanoGPT on. Its detailed listing,
`GET /api/v1/models?detailed=true`, names each model with its context
length, its output limit, what it can do, and its price. Every model the
listing does not mark unavailable is listed as `nanogpt/<id>`, keeping the
slash NanoGPT's own identifiers carry, as in `nanogpt/openai/gpt-6.1-sol`.

NanoGPT prices its own models: `prompt` and `completion` in dollars per
million tokens, and its cache read and write rates per thousand tokens,
which Azathoth multiplies by a thousand. A price in any other unit is no
price, so the prices document can fill it in (ADR 0146). Its models run
through NanoGPT's OpenAI-shaped chat completions.
"""

from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.exceptions import ModelDiscoveryError
from azathoth.providers.model_timeouts import HOSTED_MODEL_TIMEOUT_SECONDS
from azathoth.providers.models import ModelCapability, ModelModality, ModelPricing
from azathoth.providers.openai_compatible import (
    OpenAICompatibleConfiguration,
    OpenAICompatibleLanguageModel,
)
from azathoth.providers.provider_models import ProviderModel
from azathoth.providers.refusals import discovery_failure
from azathoth.providers.registry import LanguageModelRegistry

NANOGPT_PROVIDER: Final = "nanogpt"
"""The provider of every NanoGPT model, as in `nanogpt/<id>`."""

NANOGPT_API_KEY_VARIABLE: Final = "NANOGPT_API_KEY"
"""The variable whose value is a NanoGPT API key; setting it turns NanoGPT on."""

NANOGPT_BASE_URL: Final = "https://api.nano-gpt.com/api/v1"
"""Where NanoGPT's API is."""

NANOGPT_TIMEOUT_SECONDS: Final = HOSTED_MODEL_TIMEOUT_SECONDS
"""How long a call is given: long, since a reasoning model may think for minutes."""

DISCOVERY_TIMEOUT_SECONDS: Final = 30.0
"""How long the listing is given."""

PER_MILLION_TOKENS: Final = "per_million_tokens"
"""The one unit of NanoGPT's prompt and completion prices Azathoth reads."""

THOUSANDS_PER_MILLION: Final = 1000.0
"""What turns a rate per thousand tokens into one per million."""


class _Capabilities(BaseModel):
    """What a listed model can do."""

    model_config = ConfigDict(frozen=True)

    vision: bool = False
    tool_calling: bool = False
    structured_output: bool = False
    pdf_upload: bool = False


class _Pricing(BaseModel):
    """A listed model's price, as NanoGPT writes it."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    prompt: float | None = Field(default=None, ge=0.0)
    completion: float | None = Field(default=None, ge=0.0)
    cache_read_per_thousand: float | None = Field(
        default=None,
        ge=0.0,
        alias="cacheReadInputPer1kTokens",
    )
    cache_write_per_thousand: float | None = Field(
        default=None,
        ge=0.0,
        alias="cacheWriteInputPer1kTokens",
    )
    currency: str | None = None
    unit: str | None = None


class _Listed(BaseModel):
    """One model of NanoGPT's detailed listing."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    name: str | None = None
    context_length: int | None = None
    max_output_tokens: int | None = None
    capabilities: _Capabilities = _Capabilities()
    pricing: _Pricing = _Pricing()
    available: bool = True


class _Listing(BaseModel):
    """NanoGPT's detailed listing."""

    model_config = ConfigDict(frozen=True)

    data: tuple[_Listed, ...]


class NanoGPTModelDirectory:
    """Discover the models NanoGPT lists as available."""

    def __init__(
        self,
        api_key: SecretStr,
        *,
        base_url: str = NANOGPT_BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url
        self._transport = transport

    @property
    def provider(
        self,
    ) -> str:
        """Return NanoGPT's provider identifier."""

        return NANOGPT_PROVIDER

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return every model NanoGPT lists as available, at its own price.

        Raises:
            ModelDiscoveryError: The listing could not be read.
        """

        try:
            async with httpx.AsyncClient(
                base_url=f"{self._base_url.rstrip('/')}/",
                timeout=DISCOVERY_TIMEOUT_SECONDS,
                transport=self._transport,
                headers={"Authorization": f"Bearer {self._api_key.get_secret_value()}"},
            ) as client:
                response = await client.get("models", params={"detailed": "true"})

            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ModelDiscoveryError(discovery_failure("NanoGPT", exc)) from exc

        try:
            listing = _Listing.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ModelDiscoveryError("NanoGPT returned invalid model listing data.") from exc

        return tuple(_provider_model(listed) for listed in listing.data if listed.available)

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one available NanoGPT model, or None when it lists none by that name.

        Raises:
            ModelDiscoveryError: The listing could not be read.
        """

        if not identifier:
            raise ValueError("NanoGPT model identifier must not be empty.")

        return next((model for model in await self.models() if model.model == identifier), None)


class NanoGPTModelRegistryLoader:
    """Build executable NanoGPT models from catalog metadata."""

    def __init__(
        self,
        api_key: SecretStr,
        *,
        timeout_seconds: float = NANOGPT_TIMEOUT_SECONDS,
        base_url: str = NANOGPT_BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._configuration = OpenAICompatibleConfiguration(
            base_url=base_url,
            api_key=api_key,
            timeout_seconds=timeout_seconds,
        )
        self._transport = transport

    def load_registry(
        self,
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Build one model for every NanoGPT model in the catalog, at its catalog price."""

        models = {
            metadata.identifier: OpenAICompatibleLanguageModel(
                self._configuration,
                provider=NANOGPT_PROVIDER,
                model=metadata.model,
                pricing=metadata.pricing,
                reads_pdfs=ModelModality.FILE in metadata.input_modalities,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider(NANOGPT_PROVIDER)
        }

        return LanguageModelRegistry(models=models)


def _pricing(
    pricing: _Pricing,
) -> ModelPricing | None:
    """Return a listed price per million tokens, or None when it is not one Azathoth reads."""

    if pricing.prompt is None or pricing.completion is None:
        return None

    if pricing.unit != PER_MILLION_TOKENS or pricing.currency not in (None, "USD"):
        return None

    return ModelPricing(
        input_usd_per_million_tokens=pricing.prompt,
        output_usd_per_million_tokens=pricing.completion,
        cached_input_usd_per_million_tokens=_per_million(pricing.cache_read_per_thousand),
        cache_write_input_usd_per_million_tokens=_per_million(pricing.cache_write_per_thousand),
    )


def _per_million(
    per_thousand: float | None,
) -> float | None:
    """Return a rate per thousand tokens as one per million."""

    return None if per_thousand is None else per_thousand * THOUSANDS_PER_MILLION


def _provider_model(
    listed: _Listed,
) -> ProviderModel:
    """Return a listed model as Azathoth describes it."""

    inputs = {ModelModality.TEXT}
    capabilities: set[ModelCapability] = set()

    if listed.capabilities.vision:
        inputs.add(ModelModality.IMAGE)
        capabilities.add(ModelCapability.VISION)

    if listed.capabilities.pdf_upload:
        inputs.add(ModelModality.FILE)

    if listed.capabilities.tool_calling:
        capabilities.add(ModelCapability.TOOL_USE)

    if listed.capabilities.structured_output:
        capabilities.add(ModelCapability.STRUCTURED_OUTPUT)

    context = listed.context_length
    output = listed.max_output_tokens

    return ProviderModel(
        provider=NANOGPT_PROVIDER,
        model=listed.id,
        display_name=listed.name or listed.id,
        input_modalities=frozenset(inputs),
        capabilities=frozenset(capabilities),
        context_window_tokens=context if context is not None and context > 0 else None,
        maximum_output_tokens=output if output is not None and output > 0 else None,
        pricing=_pricing(listed.pricing),
    )


__all__ = [
    "NANOGPT_API_KEY_VARIABLE",
    "NANOGPT_BASE_URL",
    "NANOGPT_PROVIDER",
    "NanoGPTModelDirectory",
    "NanoGPTModelRegistryLoader",
]
