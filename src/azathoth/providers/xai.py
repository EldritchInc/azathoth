"""xAI, reached directly (ADRs 0148 and 0157).

`XAI_API_KEY` turns xAI on. Its own listing, `GET /v1/language-models`,
names each model with what it reads, what it answers in, and its prices.
Every model that answers in text is listed as `xai/<id>`, a model of
unknown limits that reads images when xAI says it does, at xAI's own
price. A model xAI gives no price, or a price of nothing, is left
unpriced, for the prices document to fill in (ADR 0146). Its models run
through xAI's OpenAI-shaped chat completions, with the tokens xAI read from
its cache at the cached rate.
"""

from collections.abc import Iterable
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

XAI_PROVIDER: Final = "xai"
"""The provider of every xAI model reached directly, as in `xai/<id>`."""

XAI_API_KEY_VARIABLE: Final = "XAI_API_KEY"
"""The variable whose value is an xAI API key; setting it turns xAI on."""

XAI_BASE_URL: Final = "https://api.x.ai/v1"
"""Where xAI's API is."""

XAI_TIMEOUT_SECONDS: Final = HOSTED_MODEL_TIMEOUT_SECONDS
"""How long a call is given: long, since a reasoning model may think for minutes."""

DISCOVERY_TIMEOUT_SECONDS: Final = 30.0
"""How long the listing is given."""

PRICE_UNITS_PER_USD: Final = 10_000
"""xAI's prices are in ten-thousandths of a dollar per million tokens: 20000 is $2."""


class _Listed(BaseModel):
    """One model of xAI's language-models listing."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)

    input_modalities: tuple[str, ...]

    output_modalities: tuple[str, ...]

    prompt_text_token_price: float | None = Field(default=None, ge=0)

    cached_prompt_text_token_price: float | None = Field(default=None, ge=0)

    completion_text_token_price: float | None = Field(default=None, ge=0)


class _Listing(BaseModel):
    """xAI's language-models listing."""

    model_config = ConfigDict(frozen=True)

    models: tuple[_Listed, ...]


def xai_chats(
    output_modalities: Iterable[str],
) -> bool:
    """Return whether an xAI model answers in text, from what its listing says it answers in."""

    return ModelModality.TEXT in output_modalities


def _dollars(
    price: float | None,
) -> float | None:
    """Return one of xAI's prices in dollars per million tokens, or None for none or nothing."""

    return price / PRICE_UNITS_PER_USD if price else None


def _pricing(
    listed: _Listed,
) -> ModelPricing | None:
    """Return a model's price as xAI gives it, or None when it gives no price or a price of nothing.

    A cached price of nothing is no cached price, and its cached tokens are
    charged in full.
    """

    prompt = _dollars(listed.prompt_text_token_price)
    completion = _dollars(listed.completion_text_token_price)

    if prompt is None or completion is None:
        return None

    return ModelPricing(
        input_usd_per_million_tokens=prompt,
        output_usd_per_million_tokens=completion,
        cached_input_usd_per_million_tokens=_dollars(listed.cached_prompt_text_token_price),
    )


def _model(
    listed: _Listed,
) -> ProviderModel:
    """Return one model xAI lists, reading images when it says so, at its own price."""

    reads_images = ModelModality.IMAGE in listed.input_modalities

    return ProviderModel(
        provider=XAI_PROVIDER,
        model=listed.id,
        display_name=listed.id,
        input_modalities=frozenset(
            {ModelModality.TEXT, ModelModality.IMAGE} if reads_images else {ModelModality.TEXT}
        ),
        output_modalities=frozenset({ModelModality.TEXT}),
        capabilities=frozenset({ModelCapability.VISION}) if reads_images else frozenset(),
        pricing=_pricing(listed),
    )


class XAIModelDirectory:
    """Discover the xAI models that answer in text, at xAI's own prices."""

    def __init__(
        self,
        api_key: SecretStr,
        *,
        base_url: str = XAI_BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url
        self._transport = transport

    @property
    def provider(
        self,
    ) -> str:
        """Return xAI's provider identifier."""

        return XAI_PROVIDER

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return every model xAI lists that answers in text.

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
                response = await client.get("language-models")

            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ModelDiscoveryError(discovery_failure("xAI", exc)) from exc

        try:
            listing = _Listing.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ModelDiscoveryError("xAI returned invalid model listing data.") from exc

        return tuple(
            _model(listed) for listed in listing.models if xai_chats(listed.output_modalities)
        )

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one model xAI lists that answers in text, or None when it lists none so named.

        Raises:
            ModelDiscoveryError: The listing could not be read.
        """

        if not identifier:
            raise ValueError("xAI model identifier must not be empty.")

        return next((model for model in await self.models() if model.model == identifier), None)


class XAIModelRegistryLoader:
    """Build executable xAI models from catalog metadata."""

    def __init__(
        self,
        api_key: SecretStr,
        *,
        timeout_seconds: float = XAI_TIMEOUT_SECONDS,
        base_url: str = XAI_BASE_URL,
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
        """Build one model for every xAI model in the catalog, at its catalog price."""

        models = {
            metadata.identifier: OpenAICompatibleLanguageModel(
                self._configuration,
                provider=XAI_PROVIDER,
                model=metadata.model,
                pricing=metadata.pricing,
                reads_pdfs=ModelModality.FILE in metadata.input_modalities,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider(XAI_PROVIDER)
        }

        return LanguageModelRegistry(models=models)


__all__ = [
    "XAI_API_KEY_VARIABLE",
    "XAI_BASE_URL",
    "XAI_PROVIDER",
    "XAIModelDirectory",
    "XAIModelRegistryLoader",
    "xai_chats",
]
