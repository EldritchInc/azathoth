"""xAI, reached directly (ADR 0148).

`XAI_API_KEY` turns xAI on. Its OpenAI-shaped listing, `GET /v1/models`,
names its models; every one that chats is listed as `xai/<id>`, a text model
of unknown limits, and those that draw or film are left out. Its models run
through xAI's OpenAI-shaped chat completions, priced by the prices document
(ADR 0146), with the tokens xAI read from its cache at the cached rate.
"""

from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.exceptions import ModelDiscoveryError
from azathoth.providers.models import ModelModality
from azathoth.providers.openai_compatible import (
    OpenAICompatibleConfiguration,
    OpenAICompatibleLanguageModel,
)
from azathoth.providers.provider_models import ProviderModel
from azathoth.providers.registry import LanguageModelRegistry

XAI_PROVIDER: Final = "xai"
"""The provider of every xAI model reached directly, as in `xai/<id>`."""

XAI_API_KEY_VARIABLE: Final = "XAI_API_KEY"
"""The variable whose value is an xAI API key; setting it turns xAI on."""

XAI_BASE_URL: Final = "https://api.x.ai/v1"
"""Where xAI's API is."""

XAI_TIMEOUT_SECONDS: Final = 600.0
"""How long a call is given: long, since a reasoning model may think for minutes."""

DISCOVERY_TIMEOUT_SECONDS: Final = 30.0
"""How long the listing is given."""

NOT_CHAT_MARKERS: Final = ("-image", "-imagine", "-video")
"""Parts of the names of xAI's models that draw or film rather than chat."""


class _Listed(BaseModel):
    """One model of xAI's listing."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)


class _Listing(BaseModel):
    """xAI's listing."""

    model_config = ConfigDict(frozen=True)

    data: tuple[_Listed, ...]


def xai_chats(
    model: str,
) -> bool:
    """Return whether an xAI model chats in text."""

    return not any(marker in model for marker in NOT_CHAT_MARKERS)


class XAIModelDirectory:
    """Discover the xAI models that chat."""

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
        """Return every model xAI lists that chats.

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
                response = await client.get("models")

            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ModelDiscoveryError("xAI model discovery request failed.") from exc

        try:
            listing = _Listing.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ModelDiscoveryError("xAI returned invalid model listing data.") from exc

        return tuple(
            ProviderModel(provider=XAI_PROVIDER, model=listed.id, display_name=listed.id)
            for listed in listing.data
            if xai_chats(listed.id)
        )

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one model xAI lists that chats, or None when it lists none by that name.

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
        base_url: str = XAI_BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._configuration = OpenAICompatibleConfiguration(
            base_url=base_url,
            api_key=api_key,
            timeout_seconds=XAI_TIMEOUT_SECONDS,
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
