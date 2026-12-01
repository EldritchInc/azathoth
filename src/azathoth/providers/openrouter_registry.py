"""OpenRouter runtime assembly for configured model catalogs."""

import httpx

from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.models import ModelModality, model_kind
from azathoth.providers.openai_compatible import OpenAICompatibleConfiguration
from azathoth.providers.openai_compatible_embeddings import OpenAICompatibleEmbeddingModel
from azathoth.providers.openrouter import OpenRouterLanguageModel
from azathoth.providers.openrouter_models import OpenRouterConfiguration
from azathoth.providers.registry import LanguageModelRegistry


class OpenRouterModelRegistryLoader:
    """Build executable OpenRouter models from catalog metadata."""

    def __init__(
        self,
        configuration: OpenRouterConfiguration,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._configuration = configuration
        self._transport = transport

    def load_registry(
        self,
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Build a registry for every OpenRouter model in the catalog.

        A language model completes prompts through OpenRouter's chat
        completions; an embedding model embeds texts at `POST /embeddings`,
        at its catalog price or OpenRouter's bill (ADR 0151).
        """

        models = {
            metadata.identifier: OpenRouterLanguageModel(
                self._configuration,
                metadata.model,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider("openrouter")
            if model_kind(metadata.output_modalities) is None
        }
        embeddings = OpenAICompatibleConfiguration(
            base_url=self._configuration.base_url,
            api_key=self._configuration.api_key,
            timeout_seconds=self._configuration.timeout_seconds,
        )
        embedding_models = {
            metadata.identifier: OpenAICompatibleEmbeddingModel(
                embeddings,
                provider="openrouter",
                model=metadata.model,
                pricing=metadata.pricing,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider("openrouter")
            if ModelModality.EMBEDDINGS in metadata.output_modalities
        }

        return LanguageModelRegistry(models=models, embedding_models=embedding_models)
