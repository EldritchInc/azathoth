"""OpenAI, reached directly (ADR 0148).

`OPENAI_API_KEY` turns OpenAI on. Its listing, `GET /v1/models`, names every
model the account can use and nothing else about them: no limits, no
modalities, no price. Every model of a family that chats is listed as
`openai/<id>`, a text model of unknown limits; models of the families that
speak, transcribe, draw, moderate or stream audio are left out. A model the
rule misses is listed unpriced, so the optimizer never chooses it. Every
`text-embedding-` model is listed as an embedding model, text in and
embeddings out, and embeds at `POST /v1/embeddings` (ADR 0151).

Its models run through the shared OpenAI-shaped client, priced by the prices
document (ADR 0146), with the tokens OpenAI says it read from its cache at
their own rate.
"""

from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.exceptions import ModelDiscoveryError
from azathoth.providers.model_timeouts import HOSTED_MODEL_TIMEOUT_SECONDS
from azathoth.providers.models import ModelModality, model_kind
from azathoth.providers.openai_compatible import (
    OpenAICompatibleConfiguration,
    OpenAICompatibleLanguageModel,
)
from azathoth.providers.openai_compatible_embeddings import catalog_embedding_models
from azathoth.providers.provider_models import ProviderModel
from azathoth.providers.refusals import discovery_failure
from azathoth.providers.registry import LanguageModelRegistry

OPENAI_PROVIDER: Final = "openai"
"""The provider of every OpenAI model reached directly, as in `openai/<id>`."""

OPENAI_API_KEY_VARIABLE: Final = "OPENAI_API_KEY"
"""The variable whose value is an OpenAI API key; setting it turns OpenAI on."""

OPENAI_BASE_URL: Final = "https://api.openai.com/v1"
"""Where OpenAI's API is."""

OPENAI_TIMEOUT_SECONDS: Final = HOSTED_MODEL_TIMEOUT_SECONDS
"""How long a call is given: long, since a reasoning model may think for minutes."""

DISCOVERY_TIMEOUT_SECONDS: Final = 30.0
"""How long the listing is given."""

NOT_CHAT_PREFIXES: Final = (
    "text-embedding",
    "tts",
    "whisper",
    "dall-e",
    "gpt-image",
    "omni-moderation",
    "text-moderation",
    "babbage",
    "davinci",
)
"""The beginnings of the names of OpenAI's families that do not chat."""

NOT_CHAT_MARKERS: Final = ("-realtime", "-transcribe", "-audio", "-tts", "-live")
"""Parts of the names of OpenAI's models that do not chat in text.

`-live` names OpenAI's live models, `gpt-live-1` and its successors, which
chat completions, the Responses API, realtime and completions all refuse.
"""

RESPONSES_ONLY_WORDS: Final = frozenset(
    {"pro", "codex", "cyber", "daybreak", "rosalind", "healthcare", "law"}
)
"""Words in the names of OpenAI's families it serves only through its Responses API.

A word is one of the hyphen-separated parts of a name: `gpt-5-pro` and
`o3-pro-2025-06-10` hold `pro`, `gpt-6-astra` holds none. OpenAI's API
reference names these models `ResponsesOnlyModel`; chat completions answers
one with a 404, so Azathoth, which reaches OpenAI through chat completions,
never lists them.
"""

RESPONSES_ONLY_MARKERS: Final = ("deep-research", "computer-use")
"""Parts of the names of OpenAI's other families it serves only through its Responses API."""


EMBEDDING_PREFIX: Final = "text-embedding-"
"""The beginning of the names of OpenAI's embedding models."""


class _Listed(BaseModel):
    """One model of OpenAI's listing."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)


class _Listing(BaseModel):
    """OpenAI's listing."""

    model_config = ConfigDict(frozen=True)

    data: tuple[_Listed, ...]


def openai_chats(
    model: str,
) -> bool:
    """Return whether an OpenAI model is of a family that chats in text through chat completions."""

    return (
        not model.startswith(NOT_CHAT_PREFIXES)
        and not any(marker in model for marker in (*NOT_CHAT_MARKERS, *RESPONSES_ONLY_MARKERS))
        and RESPONSES_ONLY_WORDS.isdisjoint(model.split("-"))
    )


def openai_embeds(
    model: str,
) -> bool:
    """Return whether an OpenAI model is an embedding model."""

    return model.startswith(EMBEDDING_PREFIX)


def openai_configuration(
    api_key: str,
    *,
    timeout_seconds: float = OPENAI_TIMEOUT_SECONDS,
) -> OpenAICompatibleConfiguration:
    """Return the configuration that reaches OpenAI with a key."""

    return OpenAICompatibleConfiguration(
        base_url=OPENAI_BASE_URL,
        api_key=SecretStr(api_key),
        timeout_seconds=timeout_seconds,
    )


class OpenAIModelDirectory:
    """Discover the models OpenAI serves that chat."""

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
        """Return OpenAI's provider identifier."""

        return OPENAI_PROVIDER

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return every model OpenAI lists of a family that chats, and its embedding models.

        Raises:
            ModelDiscoveryError: The listing could not be read.
        """

        headers: dict[str, str] = {}

        if self._configuration.api_key is not None:
            headers["Authorization"] = f"Bearer {self._configuration.api_key.get_secret_value()}"

        try:
            async with httpx.AsyncClient(
                base_url=f"{self._configuration.base_url.rstrip('/')}/",
                timeout=min(self._configuration.timeout_seconds, DISCOVERY_TIMEOUT_SECONDS),
                transport=self._transport,
                headers=headers,
            ) as client:
                response = await client.get("models")

            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ModelDiscoveryError(discovery_failure("OpenAI", exc)) from exc

        try:
            listing = _Listing.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ModelDiscoveryError("OpenAI returned invalid model listing data.") from exc

        return (
            *(
                ProviderModel(provider=OPENAI_PROVIDER, model=listed.id, display_name=listed.id)
                for listed in listing.data
                if openai_chats(listed.id)
            ),
            *(
                ProviderModel(
                    provider=OPENAI_PROVIDER,
                    model=listed.id,
                    display_name=listed.id,
                    output_modalities=frozenset({ModelModality.EMBEDDINGS}),
                )
                for listed in listing.data
                if openai_embeds(listed.id)
            ),
        )

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one model OpenAI lists that chats or embeds, or None when it lists none so named.

        Raises:
            ModelDiscoveryError: The listing could not be read.
        """

        if not identifier:
            raise ValueError("OpenAI model identifier must not be empty.")

        return next((model for model in await self.models() if model.model == identifier), None)


class OpenAIModelRegistryLoader:
    """Build executable OpenAI models from catalog metadata."""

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
        """Build one model for every OpenAI model in the catalog, at its catalog price."""

        language_models = {
            metadata.identifier: OpenAICompatibleLanguageModel(
                self._configuration,
                provider=OPENAI_PROVIDER,
                model=metadata.model,
                pricing=metadata.pricing,
                reads_pdfs=ModelModality.FILE in metadata.input_modalities,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider(OPENAI_PROVIDER)
            if model_kind(metadata.output_modalities) is None
        }

        return LanguageModelRegistry(
            models=language_models,
            embedding_models=catalog_embedding_models(
                catalog,
                provider=OPENAI_PROVIDER,
                configuration=self._configuration,
                transport=self._transport,
            ),
        )


__all__ = [
    "NOT_CHAT_MARKERS",
    "NOT_CHAT_PREFIXES",
    "RESPONSES_ONLY_MARKERS",
    "RESPONSES_ONLY_WORDS",
    "OPENAI_API_KEY_VARIABLE",
    "OPENAI_BASE_URL",
    "OPENAI_PROVIDER",
    "OpenAIModelDirectory",
    "OpenAIModelRegistryLoader",
    "openai_chats",
    "openai_embeds",
    "openai_configuration",
]
