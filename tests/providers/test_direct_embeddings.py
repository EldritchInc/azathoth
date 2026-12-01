"""Tests that providers reached directly, Ollama and local servers list and run embedding models.

Each provider is reached through a stand-in that answers its listing as its
documented API does, and `POST /embeddings` in OpenAI's shape (ADR 0151).
"""

import asyncio
import json
from typing import Any

import httpx
from pydantic import SecretStr

from azathoth.providers import (
    GOOGLE_EMBEDDING_BATCH_SIZE,
    GOOGLE_OPENAI_BASE_URL,
    MISTRAL_BASE_URL,
    OPENAI_BASE_URL,
    EmbeddingRequest,
    GoogleModelDirectory,
    GoogleModelRegistryLoader,
    LanguageModelRegistry,
    LocalModelRegistryLoader,
    LocalModels,
    MistralModelDirectory,
    MistralModelRegistryLoader,
    ModelCatalog,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    OllamaModelDirectory,
    OllamaModelRegistryLoader,
    OpenAIModelDirectory,
    OpenAIModelRegistryLoader,
    ProviderModel,
    google_embeds,
    model_metadata_from_provider_model,
    openai_configuration,
    openai_embeds,
)

KEY = SecretStr("test-key")


def embeddings_reply(
    request: httpx.Request,
) -> httpx.Response:
    """Answer an embeddings request with one two-dimensional vector per text."""

    texts: list[str] = json.loads(request.content)["input"]

    return httpx.Response(
        200,
        json={
            "object": "list",
            "data": [
                {"object": "embedding", "index": index, "embedding": [float(index), 1.0]}
                for index in range(len(texts))
            ],
            "usage": {"prompt_tokens": len(texts), "total_tokens": len(texts)},
        },
    )


def stand_in(
    seen: list[httpx.Request],
    listing: dict[str, Any],
) -> httpx.MockTransport:
    """Return a stand-in that answers a listing path, embeddings, and records every request."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        if request.url.path.endswith("/embeddings"):
            return embeddings_reply(request)

        for path, reply in listing.items():
            if request.url.path.endswith(path):
                if callable(reply):
                    return reply(request)  # type: ignore[no-any-return]

                return httpx.Response(200, json=reply)

        return httpx.Response(404)

    return httpx.MockTransport(handler)


def by_model(
    models: tuple[ProviderModel, ...],
) -> dict[str, ProviderModel]:
    """Return models by name."""

    return {model.model: model for model in models}


def catalog_of(
    *models: ProviderModel,
) -> ModelCatalog:
    """Return a catalog of discovered models."""

    return ModelCatalog(models=tuple(model_metadata_from_provider_model(model) for model in models))


def embed_with(
    registry: LanguageModelRegistry,
    identifier: str,
    *texts: str,
) -> tuple[tuple[float, ...], ...]:
    """Embed texts with one embedding model of a registry."""

    embedder = registry.get_embedding(identifier)

    assert embedder is not None

    return asyncio.run(embedder.embed(EmbeddingRequest(texts=texts))).vectors


#
# OpenAI
#


OPENAI_LISTING = {
    "/models": {
        "object": "list",
        "data": [
            {"id": name, "object": "model", "created": 1, "owned_by": "openai"}
            for name in ("gpt-5.5", "text-embedding-3-small", "text-embedding-3-large", "tts-1")
        ],
    }
}


def test_openais_embedding_models_are_its_text_embedding_models() -> None:
    assert openai_embeds("text-embedding-3-small")
    assert not openai_embeds("gpt-5.5")
    assert not openai_embeds("tts-1")


def test_openai_lists_its_embedding_models_beside_its_chat_models_and_runs_them() -> None:
    seen: list[httpx.Request] = []
    transport = stand_in(seen, OPENAI_LISTING)
    models = by_model(
        asyncio.run(
            OpenAIModelDirectory(openai_configuration("test-key"), transport=transport).models()
        )
    )

    assert sorted(models) == ["gpt-5.5", "text-embedding-3-large", "text-embedding-3-small"]
    assert models["text-embedding-3-small"].output_modalities == {ModelModality.EMBEDDINGS}
    assert models["text-embedding-3-small"].pricing is None

    registry = OpenAIModelRegistryLoader(
        openai_configuration("test-key"), transport=transport
    ).load_registry(catalog_of(*models.values()))

    assert registry.identifiers == ("openai/gpt-5.5",)
    assert registry.embedding_identifiers == (
        "openai/text-embedding-3-small",
        "openai/text-embedding-3-large",
    )
    assert embed_with(registry, "openai/text-embedding-3-small", "Earth is round.") == ((0.0, 1.0),)
    assert str(seen[-1].url) == f"{OPENAI_BASE_URL}/embeddings"
    assert seen[-1].headers["Authorization"] == "Bearer test-key"


#
# Mistral
#


MISTRAL_LISTING = {
    "/models": {
        "object": "list",
        "data": [
            {
                "id": "mistral-large-latest",
                "name": "Mistral Large",
                "capabilities": {"completion_chat": True},
                "max_context_length": 128000,
            },
            {
                "id": "mistral-embed",
                "name": "Mistral Embed",
                "capabilities": {"completion_chat": False},
                "max_context_length": 8192,
            },
            {
                "id": "mistral-moderation-latest",
                "capabilities": {"completion_chat": False, "moderation": True},
            },
        ],
    }
}


def test_mistral_lists_mistral_embed_as_an_embedding_model_and_runs_it() -> None:
    seen: list[httpx.Request] = []
    transport = stand_in(seen, MISTRAL_LISTING)
    models = by_model(asyncio.run(MistralModelDirectory(KEY, transport=transport).models()))

    assert sorted(models) == ["mistral-embed", "mistral-large-latest"]
    assert models["mistral-embed"].output_modalities == {ModelModality.EMBEDDINGS}
    assert models["mistral-embed"].display_name == "Mistral Embed"
    assert models["mistral-embed"].context_window_tokens == 8192

    registry = MistralModelRegistryLoader(KEY, transport=transport).load_registry(
        catalog_of(*models.values())
    )

    assert registry.identifiers == ("mistral/mistral-large-latest",)
    assert embed_with(registry, "mistral/mistral-embed", "Earth is round.") == ((0.0, 1.0),)
    assert str(seen[-1].url) == f"{MISTRAL_BASE_URL}/embeddings"


#
# Google
#


GOOGLE_LISTING = {
    "/models": {
        "models": [
            {
                "name": "models/gemini-3-flash",
                "displayName": "Gemini 3 Flash",
                "inputTokenLimit": 1048576,
                "outputTokenLimit": 65536,
                "supportedGenerationMethods": ["generateContent", "countTokens"],
            },
            {
                "name": "models/gemini-embedding-001",
                "displayName": "Gemini Embedding 001",
                "inputTokenLimit": 2048,
                "outputTokenLimit": 1,
                "supportedGenerationMethods": ["embedContent", "countTextTokens"],
            },
        ]
    }
}


def test_a_google_model_embeds_when_it_supports_embed_content_and_does_not_chat() -> None:
    assert google_embeds("gemini-embedding-001", ["embedContent"])
    assert not google_embeds("gemini-3-flash", ["generateContent", "embedContent"])
    assert not google_embeds("gemini-3-flash", ["generateContent"])


def test_google_lists_its_embedding_models_and_runs_them_in_batches_of_its_limit() -> None:
    seen: list[httpx.Request] = []
    transport = stand_in(seen, GOOGLE_LISTING)
    models = by_model(asyncio.run(GoogleModelDirectory(KEY, transport=transport).models()))

    assert sorted(models) == ["gemini-3-flash", "gemini-embedding-001"]
    assert models["gemini-embedding-001"].output_modalities == {ModelModality.EMBEDDINGS}
    assert models["gemini-embedding-001"].context_window_tokens == 2048
    assert models["gemini-embedding-001"].maximum_output_tokens is None

    registry = GoogleModelRegistryLoader(KEY, transport=transport).load_registry(
        catalog_of(*models.values())
    )
    texts = tuple(f"claim {index}" for index in range(GOOGLE_EMBEDDING_BATCH_SIZE + 1))
    seen.clear()

    vectors = embed_with(registry, "google/gemini-embedding-001", *texts)

    assert len(vectors) == len(texts)
    assert [len(json.loads(request.content)["input"]) for request in seen] == [
        GOOGLE_EMBEDDING_BATCH_SIZE,
        1,
    ]
    assert str(seen[0].url) == f"{GOOGLE_OPENAI_BASE_URL}/embeddings"


#
# Ollama
#


def ollama_show(
    request: httpx.Request,
) -> httpx.Response:
    """Answer `POST /api/show` for a chat model and an embedding model."""

    name = json.loads(request.content)["model"]

    if name.startswith("nomic-embed-text"):
        return httpx.Response(
            200,
            json={
                "capabilities": ["embedding"],
                "model_info": {
                    "general.architecture": "nomic-bert",
                    "nomic-bert.context_length": 2048,
                },
            },
        )

    return httpx.Response(200, json={"capabilities": ["completion", "tools"], "model_info": {}})


OLLAMA_LISTING: dict[str, Any] = {
    "/api/tags": {"models": [{"name": "llama4:8b"}, {"name": "nomic-embed-text:latest"}]},
    "/api/show": ollama_show,
}


def test_ollama_lists_its_embedding_models_free_at_the_margin_and_runs_them() -> None:
    seen: list[httpx.Request] = []
    transport = stand_in(seen, OLLAMA_LISTING)
    models = by_model(
        asyncio.run(OllamaModelDirectory("http://localhost:11434", transport=transport).models())
    )

    assert sorted(models) == ["llama4:8b", "nomic-embed-text:latest"]

    embedding = models["nomic-embed-text:latest"]

    assert embedding.output_modalities == {ModelModality.EMBEDDINGS}
    assert embedding.capabilities == frozenset()
    assert embedding.context_window_tokens == 2048
    assert embedding.pricing == ModelPricing(
        input_usd_per_million_tokens=0.0, output_usd_per_million_tokens=0.0
    )

    registry = OllamaModelRegistryLoader(
        "http://localhost:11434", transport=transport
    ).load_registry(catalog_of(*models.values()))

    assert registry.identifiers == ("ollama/llama4:8b",)
    assert embed_with(registry, "ollama/nomic-embed-text:latest", "Earth is round.") == (
        (0.0, 1.0),
    )
    assert str(seen[-1].url) == "http://localhost:11434/v1/embeddings"
    assert json.loads(seen[-1].content)["model"] == "nomic-embed-text:latest"


#
# Local servers
#


def test_a_local_model_declared_to_give_embeddings_embeds_on_its_server() -> None:
    seen: list[httpx.Request] = []
    document = LocalModels.model_validate(
        {
            "version": 1,
            "servers": {
                "studio": {
                    "base_url": "http://localhost:1234/v1",
                    "models": {
                        "qwen3-8b": {},
                        "nomic-embed-text-v1.5": {
                            "output_modalities": ["embeddings"],
                            "pricing": {
                                "input_usd_per_million_tokens": 0,
                                "output_usd_per_million_tokens": 0,
                            },
                        },
                    },
                }
            },
        }
    )
    catalog = ModelCatalog(
        models=(
            ModelMetadata(provider="local", model="studio/qwen3-8b", display_name="qwen3-8b"),
            ModelMetadata(
                provider="local",
                model="studio/nomic-embed-text-v1.5",
                display_name="nomic-embed-text-v1.5",
                output_modalities=frozenset({ModelModality.EMBEDDINGS}),
            ),
        )
    )

    registry = LocalModelRegistryLoader(document, {}, transport=stand_in(seen, {})).load_registry(
        catalog
    )

    assert registry.identifiers == ("local/studio/qwen3-8b",)
    assert registry.embedding_identifiers == ("local/studio/nomic-embed-text-v1.5",)
    assert embed_with(registry, "local/studio/nomic-embed-text-v1.5", "Earth is round.") == (
        (0.0, 1.0),
    )

    (request,) = seen

    assert str(request.url) == "http://localhost:1234/v1/embeddings"
    assert json.loads(request.content)["model"] == "nomic-embed-text-v1.5"
    assert "Authorization" not in request.headers
