"""Mistral, reached directly (ADR 0148).

`MISTRAL_API_KEY` turns Mistral on. Its listing, `GET /v1/models`, says
which models chat, which see, which call functions, and each one's context
length. A model that chats is listed as `mistral/<id>`: `vision` is vision
and image input, and `function_calling` is tool use. Embedding and other
models that do not chat are left out, except those named for embedding,
such as `mistral-embed`, which are listed as embedding models and embed at
`POST /v1/embeddings` (ADR 0151).

Its models run through Mistral's OpenAI-shaped chat completions, priced by
the prices document (ADR 0146).
"""

from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.exceptions import ModelDiscoveryError
from azathoth.providers.model_timeouts import HOSTED_MODEL_TIMEOUT_SECONDS
from azathoth.providers.models import ModelCapability, ModelModality, model_kind
from azathoth.providers.openai_compatible import (
    OpenAICompatibleConfiguration,
    OpenAICompatibleLanguageModel,
)
from azathoth.providers.openai_compatible_embeddings import catalog_embedding_models
from azathoth.providers.provider_models import ProviderModel
from azathoth.providers.refusals import discovery_failure
from azathoth.providers.registry import LanguageModelRegistry

MISTRAL_PROVIDER: Final = "mistral"
"""The provider of every Mistral model reached directly, as in `mistral/<id>`."""

MISTRAL_API_KEY_VARIABLE: Final = "MISTRAL_API_KEY"
"""The variable whose value is a Mistral API key; setting it turns Mistral on."""

MISTRAL_BASE_URL: Final = "https://api.mistral.ai/v1"
"""Where Mistral's API is."""

MISTRAL_TIMEOUT_SECONDS: Final = HOSTED_MODEL_TIMEOUT_SECONDS
"""How long a call is given."""

DISCOVERY_TIMEOUT_SECONDS: Final = 30.0
"""How long the listing is given."""


class _Capabilities(BaseModel):
    """What a listed model can do."""

    model_config = ConfigDict(frozen=True)

    completion_chat: bool = False
    function_calling: bool = False
    vision: bool = False


class _Listed(BaseModel):
    """One model of Mistral's listing."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    name: str | None = None
    capabilities: _Capabilities = _Capabilities()
    max_context_length: int | None = None


class _Listing(BaseModel):
    """Mistral's listing."""

    model_config = ConfigDict(frozen=True)

    data: tuple[_Listed, ...]


class MistralModelDirectory:
    """Discover the Mistral models that chat."""

    def __init__(
        self,
        api_key: SecretStr,
        *,
        base_url: str = MISTRAL_BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url
        self._transport = transport

    @property
    def provider(
        self,
    ) -> str:
        """Return Mistral's provider identifier."""

        return MISTRAL_PROVIDER

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return every model Mistral lists that chats.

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
            raise ModelDiscoveryError(discovery_failure("Mistral", exc)) from exc

        try:
            listing = _Listing.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ModelDiscoveryError("Mistral returned invalid model listing data.") from exc

        return (
            *(_normalize(listed) for listed in listing.data if listed.capabilities.completion_chat),
            *(_embedding(listed) for listed in listing.data if mistral_embeds(listed)),
        )

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one model Mistral lists that chats, or None when it lists none by that name.

        Raises:
            ModelDiscoveryError: The listing could not be read.
        """

        if not identifier:
            raise ValueError("Mistral model identifier must not be empty.")

        return next((model for model in await self.models() if model.model == identifier), None)


class MistralModelRegistryLoader:
    """Build executable Mistral models from catalog metadata."""

    def __init__(
        self,
        api_key: SecretStr,
        *,
        timeout_seconds: float = MISTRAL_TIMEOUT_SECONDS,
        base_url: str = MISTRAL_BASE_URL,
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
        """Build one model for every Mistral model in the catalog, at its catalog price."""

        language_models = {
            metadata.identifier: OpenAICompatibleLanguageModel(
                self._configuration,
                provider=MISTRAL_PROVIDER,
                model=metadata.model,
                pricing=metadata.pricing,
                reads_pdfs=ModelModality.FILE in metadata.input_modalities,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider(MISTRAL_PROVIDER)
            if model_kind(metadata.output_modalities) is None
        }

        return LanguageModelRegistry(
            models=language_models,
            embedding_models=catalog_embedding_models(
                catalog,
                provider=MISTRAL_PROVIDER,
                configuration=self._configuration,
                transport=self._transport,
            ),
        )


def mistral_embeds(
    listed: "_Listed",
) -> bool:
    """Return whether a listed Mistral model embeds: it does not chat, and is named for it."""

    return not listed.capabilities.completion_chat and "embed" in listed.id


def _embedding(
    listed: _Listed,
) -> ProviderModel:
    """Translate one listed embedding model: text in, embeddings out."""

    context = listed.max_context_length

    return ProviderModel(
        provider=MISTRAL_PROVIDER,
        model=listed.id,
        display_name=listed.name or listed.id,
        output_modalities=frozenset({ModelModality.EMBEDDINGS}),
        context_window_tokens=context if context is not None and context > 0 else None,
    )


def _normalize(
    listed: _Listed,
) -> ProviderModel:
    """Translate one listed model into provider-neutral model state."""

    inputs = {ModelModality.TEXT}
    capabilities: set[ModelCapability] = set()

    if listed.capabilities.vision:
        inputs.add(ModelModality.IMAGE)
        capabilities.add(ModelCapability.VISION)

    if listed.capabilities.function_calling:
        capabilities.add(ModelCapability.TOOL_USE)

    context = listed.max_context_length

    return ProviderModel(
        provider=MISTRAL_PROVIDER,
        model=listed.id,
        display_name=listed.name or listed.id,
        input_modalities=frozenset(inputs),
        capabilities=frozenset(capabilities),
        context_window_tokens=context if context is not None and context > 0 else None,
    )


__all__ = [
    "MISTRAL_API_KEY_VARIABLE",
    "MISTRAL_BASE_URL",
    "MISTRAL_PROVIDER",
    "MistralModelDirectory",
    "MistralModelRegistryLoader",
    "mistral_embeds",
]
