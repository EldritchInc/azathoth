"""Models on servers on your own hardware (ADR 0145).

Each server the local models document declares is asked which models it
has loaded, with `GET /models`. A model it lists and the document declares
is listed as declared; one it lists and the document does not declare is
listed unpriced; one the document declares and the server does not list is
not available. Every model is named `local/<server>/<model>`, and is asked
for by the name its server knows it by. A model the document declares with
`"output_modalities": ["embeddings"]` is an embedding model, and embeds at
its server's `POST /embeddings` (ADR 0151).

A local server that cannot be reached, or does not answer as a model server,
lists no models, and a warning names it. Its being off is ordinary, so it
never stops a command.
"""

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.embeddings import EmbeddingModel
from azathoth.providers.local_models import (
    LOCAL_MODELS_VARIABLE,
    LOCAL_PROVIDER,
    LocalModel,
    LocalModels,
    LocalModelsConfigurationError,
    load_local_models,
)
from azathoth.providers.models import ModelModality, model_kind
from azathoth.providers.openai_compatible import (
    OpenAICompatibleConfiguration,
    OpenAICompatibleLanguageModel,
)
from azathoth.providers.openai_compatible_embeddings import OpenAICompatibleEmbeddingModel
from azathoth.providers.provider_models import ProviderModel
from azathoth.providers.registry import LanguageModelRegistry

LOGGER: Final = logging.getLogger(__name__)

DISCOVERY_TIMEOUT_SECONDS: Final = 10.0
"""How long a local server is given to say which models it has loaded.

Listing models is quick even where completing a prompt is slow, so a server
that is slow to list is treated as one that cannot be reached.
"""


class _Listed(BaseModel):
    """A model a server lists."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)


class _Listing(BaseModel):
    """A server's answer to `GET /models`."""

    model_config = ConfigDict(frozen=True)

    data: tuple[_Listed, ...]


def local_models_path(
    environment: Mapping[str, str],
) -> Path | None:
    """Return the path `AZATHOTH_LOCAL_MODELS` names, or None when it names none."""

    value = environment.get(LOCAL_MODELS_VARIABLE, "").strip()

    return Path(value).expanduser() if value else None


def local_key_variables(
    environment: Mapping[str, str],
) -> tuple[str, ...]:
    """Return the variables the document names for its servers' keys.

    A document that is not named, or cannot be read, names none; reaching
    its servers then says what is wrong with it.
    """

    path = local_models_path(environment)

    if path is None:
        return ()

    try:
        return load_local_models(path).key_variables
    except LocalModelsConfigurationError:
        return ()


def local_server_configurations(
    document: LocalModels,
    environment: Mapping[str, str],
) -> dict[str, OpenAICompatibleConfiguration]:
    """Return how to reach each server, by name, with its key from its variable.

    Raises:
        LocalModelsConfigurationError: A server takes its key from a variable
            that is not set.
    """

    configurations: dict[str, OpenAICompatibleConfiguration] = {}

    for name, server in document.servers.items():
        key: SecretStr | None = None

        if server.api_key_variable is not None:
            value = environment.get(server.api_key_variable)

            if not value:
                raise LocalModelsConfigurationError(
                    f"Local server {name!r} takes its key from {server.api_key_variable}, "
                    "which is not set."
                )

            key = SecretStr(value)

        configurations[name] = OpenAICompatibleConfiguration(
            base_url=server.base_url,
            api_key=key,
            timeout_seconds=server.timeout_seconds,
        )

    return configurations


class LocalModelDirectory:
    """Discover the models the declared local servers have loaded."""

    def __init__(
        self,
        document: LocalModels,
        environment: Mapping[str, str],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create the directory.

        Raises:
            LocalModelsConfigurationError: A server takes its key from a
                variable that is not set.
        """

        self._document = document
        self._configurations = local_server_configurations(document, environment)
        self._transport = transport

    @property
    def provider(
        self,
    ) -> str:
        """Return the local provider's identifier."""

        return LOCAL_PROVIDER

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return every model a reachable server has loaded, server by server."""

        models: list[ProviderModel] = []

        for name, server in self._document.servers.items():
            loaded = await self._loaded(name)

            models.extend(
                _provider_model(name, model, server.models.get(model)) for model in loaded
            )

        return tuple(models)

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one loaded model, named `<server>/<model>`, or None when it is not loaded."""

        if not identifier:
            raise ValueError("Local model identifier must not be empty.")

        return next((model for model in await self.models() if model.model == identifier), None)

    async def _loaded(
        self,
        name: str,
    ) -> tuple[str, ...]:
        """Return the models one server has loaded, or none when it cannot say."""

        configuration = self._configurations[name]
        headers: dict[str, str] = {}

        if configuration.api_key is not None:
            headers["Authorization"] = f"Bearer {configuration.api_key.get_secret_value()}"

        try:
            async with httpx.AsyncClient(
                base_url=f"{configuration.base_url.rstrip('/')}/",
                timeout=min(configuration.timeout_seconds, DISCOVERY_TIMEOUT_SECONDS),
                transport=self._transport,
                headers=headers,
            ) as client:
                response = await client.get("models")

            response.raise_for_status()
            listing = _Listing.model_validate(response.json())
        except (httpx.HTTPError, ValueError, ValidationError):
            LOGGER.warning(
                "Local server %r at %s could not be reached; its models are not available.",
                name,
                configuration.base_url,
            )

            return ()

        return tuple(dict.fromkeys(listed.id for listed in listing.data))


class LocalModelRegistryLoader:
    """Build executable local models from catalog metadata."""

    def __init__(
        self,
        document: LocalModels,
        environment: Mapping[str, str],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create the loader.

        Raises:
            LocalModelsConfigurationError: A server takes its key from a
                variable that is not set.
        """

        self._configurations = local_server_configurations(document, environment)
        self._transport = transport

    def load_registry(
        self,
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Build one model for every local model in the catalog whose server is declared.

        Each is asked for by the name its server knows it by, priced at its
        catalog price, and sent PDFs when it takes the `file` modality.
        """

        models: dict[str, OpenAICompatibleLanguageModel] = {}
        embedding_models: dict[str, EmbeddingModel] = {}

        for metadata in catalog.models_for_provider(LOCAL_PROVIDER):
            server, _, served = metadata.model.partition("/")
            configuration = self._configurations.get(server)

            if configuration is None or not served:
                continue

            if ModelModality.EMBEDDINGS in metadata.output_modalities:
                embedding_models[metadata.identifier] = OpenAICompatibleEmbeddingModel(
                    configuration,
                    provider=LOCAL_PROVIDER,
                    model=metadata.model,
                    request_model=served,
                    pricing=metadata.pricing,
                    transport=self._transport,
                )
                continue

            if model_kind(metadata.output_modalities) is not None:
                continue

            models[metadata.identifier] = OpenAICompatibleLanguageModel(
                configuration,
                provider=LOCAL_PROVIDER,
                model=metadata.model,
                request_model=served,
                pricing=metadata.pricing,
                reads_pdfs=ModelModality.FILE in metadata.input_modalities,
                transport=self._transport,
            )

        return LanguageModelRegistry(models=models, embedding_models=embedding_models)


def _provider_model(
    server: str,
    served: str,
    declared: LocalModel | None,
) -> ProviderModel:
    """Describe one loaded model: as declared, or unpriced when it is not."""

    if declared is None:
        return ProviderModel(
            provider=LOCAL_PROVIDER,
            model=f"{server}/{served}",
            display_name=served,
        )

    return ProviderModel(
        provider=LOCAL_PROVIDER,
        model=f"{server}/{served}",
        display_name=declared.display_name or served,
        input_modalities=declared.input_modalities,
        output_modalities=declared.output_modalities,
        capabilities=declared.capabilities,
        context_window_tokens=declared.context_window_tokens,
        maximum_output_tokens=declared.maximum_output_tokens,
        pricing=declared.pricing,
        efforts=declared.efforts,
    )


__all__ = [
    "DISCOVERY_TIMEOUT_SECONDS",
    "LocalModelDirectory",
    "LocalModelRegistryLoader",
    "local_key_variables",
    "local_models_path",
    "local_server_configurations",
]
