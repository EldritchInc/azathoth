"""Ollama (ADR 0145).

With `AZATHOTH_OLLAMA` on, Azathoth asks Ollama which models it has, with
`GET /api/tags`, and what each can do, with `POST /api/show`. Models that
complete prompts are listed as `ollama/<model:tag>`, and run through
Ollama's OpenAI-shaped completions at `/v1/chat/completions`. Models with
the `embedding` capability are listed as embedding models, text in and
embeddings out, and embed at `/v1/embeddings` (ADR 0151). Ollama is
found where its own `OLLAMA_HOST` says, and at `http://localhost:11434`
otherwise.

Ollama runs on hardware its operator controls, so its models are free at
the margin unless the local models document prices them.

Ollama that cannot be reached lists no models, and a warning says so; it
never stops a command.
"""

import logging
from collections.abc import Mapping
from typing import Any, Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.local_models import DEFAULT_LOCAL_TIMEOUT_SECONDS, LocalModels
from azathoth.providers.local_servers import DISCOVERY_TIMEOUT_SECONDS
from azathoth.providers.models import (
    ModelCapability,
    ModelEffort,
    ModelModality,
    ModelPricing,
    model_kind,
)
from azathoth.providers.openai_compatible import (
    OpenAICompatibleConfiguration,
    OpenAICompatibleLanguageModel,
)
from azathoth.providers.openai_compatible_embeddings import catalog_embedding_models
from azathoth.providers.provider_models import ProviderModel
from azathoth.providers.registry import LanguageModelRegistry

LOGGER: Final = logging.getLogger(__name__)

OLLAMA_PROVIDER: Final = "ollama"
"""The provider of every Ollama model, as in `ollama/<model:tag>`."""

OLLAMA_ENABLED_VARIABLE: Final = "AZATHOTH_OLLAMA"
"""The variable that turns Ollama on: `1`, `true`, `yes` or `on`."""

OLLAMA_HOST_VARIABLE: Final = "OLLAMA_HOST"
"""Ollama's own variable for where it serves."""

DEFAULT_OLLAMA_URL: Final = "http://localhost:11434"
"""Where Ollama serves unless `OLLAMA_HOST` says otherwise."""

OLLAMA_PORT: Final = 11434

FREE_AT_THE_MARGIN: Final = ModelPricing(
    input_usd_per_million_tokens=0.0,
    output_usd_per_million_tokens=0.0,
)
"""The price of a model on hardware already paid for: a call costs nothing more."""

COMPLETION: Final = "completion"
"""The capability Ollama gives a model that completes prompts."""

EMBEDDING: Final = "embedding"
"""The capability Ollama gives a model that embeds texts."""

THINKING: Final = "thinking"
"""The capability of an Ollama model that thinks, and so takes an effort (ADR 0152)."""

THINKING_EFFORTS: Final = frozenset({ModelEffort.LOW, ModelEffort.MEDIUM, ModelEffort.HIGH})
"""The efforts Ollama takes of a thinking model, as its OpenAI-shaped `reasoning_effort`."""

_ENABLED_VALUES: Final = frozenset({"1", "true", "yes", "on"})


class _Tagged(BaseModel):
    """A model Ollama has."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)


class _Tags(BaseModel):
    """Ollama's answer to `GET /api/tags`."""

    model_config = ConfigDict(frozen=True)

    models: tuple[_Tagged, ...]


class _Shown(BaseModel):
    """The part of Ollama's answer to `POST /api/show` Azathoth reads.

    Ollama before capabilities were reported says nothing of them; its
    models are taken to complete prompts.
    """

    model_config = ConfigDict(frozen=True)

    capabilities: tuple[str, ...] = (COMPLETION,)
    model_info: Mapping[str, Any] = Field(default_factory=dict)


def ollama_enabled(
    environment: Mapping[str, str],
) -> bool:
    """Return whether `AZATHOTH_OLLAMA` turns Ollama on."""

    return environment.get(OLLAMA_ENABLED_VARIABLE, "").strip().lower() in _ENABLED_VALUES


def ollama_base_url(
    environment: Mapping[str, str],
) -> str:
    """Return where Ollama serves, from `OLLAMA_HOST` as Ollama reads it.

    A host without a scheme is reached over http, and without a port on
    11434. `0.0.0.0`, which tells Ollama to listen everywhere, is reached
    at localhost.
    """

    host = environment.get(OLLAMA_HOST_VARIABLE, "").strip().rstrip("/")

    if not host:
        return DEFAULT_OLLAMA_URL

    scheme = "http"

    if "://" in host:
        scheme, host = host.split("://", 1)

    name, _, port = host.partition(":")

    if name in ("", "0.0.0.0"):
        name = "localhost"

    if not port and scheme == "http":
        port = str(OLLAMA_PORT)

    return f"{scheme}://{name}:{port}" if port else f"{scheme}://{name}"


class OllamaModelDirectory:
    """Discover the models Ollama has that complete prompts."""

    def __init__(
        self,
        base_url: str,
        *,
        prices: LocalModels | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create the directory; `prices` is the local models document, when one is named."""

        self._base_url = base_url.rstrip("/")
        self._prices = prices
        self._transport = transport

    @property
    def provider(
        self,
    ) -> str:
        """Return Ollama's provider identifier."""

        return OLLAMA_PROVIDER

    @property
    def prices(
        self,
    ) -> LocalModels | None:
        """Return the document Ollama's models are priced from, when one is named."""

        return self._prices

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return every model Ollama has that completes prompts or embeds texts."""

        try:
            async with httpx.AsyncClient(
                base_url=f"{self._base_url}/",
                timeout=DISCOVERY_TIMEOUT_SECONDS,
                transport=self._transport,
            ) as client:
                response = await client.get("api/tags")
                response.raise_for_status()
                tags = _Tags.model_validate(response.json())

                shown = [(tagged.name, await _show(client, tagged.name)) for tagged in tags.models]
        except (httpx.HTTPError, ValueError, ValidationError):
            LOGGER.warning(
                "Ollama at %s could not be reached; its models are not available.",
                self._base_url,
            )

            return ()

        return tuple(
            self._provider_model(name, details)
            for name, details in shown
            if COMPLETION in details.capabilities or EMBEDDING in details.capabilities
        )

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one model Ollama has, by name and tag, or None when it has none that completes."""

        if not identifier:
            raise ValueError("Ollama model identifier must not be empty.")

        return next((model for model in await self.models() if model.model == identifier), None)

    def _provider_model(
        self,
        name: str,
        details: "_Shown",
    ) -> ProviderModel:
        """Describe one model as Ollama shows it, at its price."""

        capabilities: set[ModelCapability] = set()
        inputs = {ModelModality.TEXT}

        if "tools" in details.capabilities:
            capabilities.add(ModelCapability.TOOL_USE)

        if "vision" in details.capabilities:
            capabilities.add(ModelCapability.VISION)
            inputs.add(ModelModality.IMAGE)

        price = self._prices.ollama_price(name) if self._prices is not None else None

        if COMPLETION not in details.capabilities:
            return ProviderModel(
                provider=OLLAMA_PROVIDER,
                model=name,
                display_name=name,
                output_modalities=frozenset({ModelModality.EMBEDDINGS}),
                context_window_tokens=_context_length(details.model_info),
                pricing=price if price is not None else FREE_AT_THE_MARGIN,
            )

        return ProviderModel(
            provider=OLLAMA_PROVIDER,
            model=name,
            display_name=name,
            input_modalities=frozenset(inputs),
            capabilities=frozenset(capabilities),
            context_window_tokens=_context_length(details.model_info),
            pricing=price if price is not None else FREE_AT_THE_MARGIN,
            efforts=THINKING_EFFORTS if THINKING in details.capabilities else frozenset(),
        )


class OllamaModelRegistryLoader:
    """Build executable Ollama models from catalog metadata."""

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._configuration = OpenAICompatibleConfiguration(
            base_url=f"{base_url.rstrip('/')}/v1",
            timeout_seconds=DEFAULT_LOCAL_TIMEOUT_SECONDS,
        )
        self._transport = transport

    def load_registry(
        self,
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Build one model for every Ollama model in the catalog, at its catalog price."""

        language_models = {
            metadata.identifier: OpenAICompatibleLanguageModel(
                self._configuration,
                provider=OLLAMA_PROVIDER,
                model=metadata.model,
                pricing=metadata.pricing,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider(OLLAMA_PROVIDER)
            if model_kind(metadata.output_modalities) is None
        }

        return LanguageModelRegistry(
            models=language_models,
            embedding_models=catalog_embedding_models(
                catalog,
                provider=OLLAMA_PROVIDER,
                configuration=self._configuration,
                transport=self._transport,
            ),
        )


async def _show(
    client: httpx.AsyncClient,
    name: str,
) -> _Shown:
    """Return what Ollama shows of one model, or nothing more than a text model when it will not.

    Raises:
        httpx.TransportError: Ollama could not be reached.
    """

    response = await client.post("api/show", json={"model": name})

    if response.is_error:
        return _Shown()

    try:
        return _Shown.model_validate(response.json())
    except (ValueError, ValidationError):
        return _Shown()


def _context_length(
    info: Mapping[str, Any],
) -> int | None:
    """Return the context length Ollama shows, under `<architecture>.context_length`."""

    architecture = info.get("general.architecture")
    length = info.get(f"{architecture}.context_length") if isinstance(architecture, str) else None

    if isinstance(length, int) and not isinstance(length, bool) and length > 0:
        return length

    return None


__all__ = [
    "DEFAULT_OLLAMA_URL",
    "FREE_AT_THE_MARGIN",
    "OLLAMA_ENABLED_VARIABLE",
    "OLLAMA_HOST_VARIABLE",
    "OLLAMA_PROVIDER",
    "OllamaModelDirectory",
    "OllamaModelRegistryLoader",
    "ollama_base_url",
    "ollama_enabled",
]
