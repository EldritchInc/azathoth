"""Tests for OpenRouter provider model discovery."""

import asyncio

import httpx
import pytest
from pydantic import SecretStr

from azathoth.providers import (
    ModelCapability,
    ModelDiscoveryError,
    ModelModality,
    OpenRouterConfiguration,
    OpenRouterModelDirectory,
    ProviderModelDirectory,
)


def create_configuration() -> OpenRouterConfiguration:
    """Create deterministic OpenRouter configuration."""

    return OpenRouterConfiguration(
        api_key=SecretStr("test-key"),
        base_url="https://openrouter.test/api/v1",
    )


def create_model_payload(
    *,
    model: str = "example/frontier",
) -> dict[
    str,
    object,
]:
    """Create deterministic OpenRouter model metadata."""

    return {
        "id": model,
        "canonical_slug": model,
        "name": "Frontier Model",
        "context_length": 128_000,
        "architecture": {
            "input_modalities": [
                "text",
                "image",
                "file",
            ],
            "output_modalities": [
                "text",
            ],
        },
        "pricing": {
            "prompt": "0.000001",
            "completion": "0.000004",
            "image": "0",
            "request": "0",
        },
        "supported_parameters": [
            "temperature",
            "tools",
            "structured_outputs",
        ],
        "top_provider": {
            "max_completion_tokens": 16_384,
        },
    }


def test_openrouter_directory_satisfies_provider_protocol() -> None:
    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [],
            },
        )

    directory: ProviderModelDirectory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    assert directory.provider == "openrouter"


def test_openrouter_directory_lists_normalized_models() -> None:
    requests: list[httpx.Request] = []

    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        requests.append(request)

        return httpx.Response(
            200,
            json={
                "data": [
                    create_model_payload(),
                ],
            },
        )

    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    models = asyncio.run(directory.models())

    assert len(models) == 1

    model = models[0]

    assert model.provider == "openrouter"
    assert model.model == "example/frontier"
    assert model.display_name == "Frontier Model"

    assert model.input_modalities == frozenset(
        {
            ModelModality.TEXT,
            ModelModality.IMAGE,
            ModelModality.FILE,
        }
    )

    assert model.output_modalities == frozenset(
        {
            ModelModality.TEXT,
        }
    )

    assert model.capabilities == frozenset(
        {
            ModelCapability.STRUCTURED_OUTPUT,
            ModelCapability.TOOL_USE,
            ModelCapability.VISION,
        }
    )

    assert model.context_window_tokens == 128_000
    assert model.maximum_output_tokens == 16_384

    assert model.pricing is not None

    assert model.pricing.input_usd_per_million_tokens == 1.0

    assert model.pricing.output_usd_per_million_tokens == 4.0

    assert [request.url.path for request in requests] == [
        "/api/v1/models",
        "/api/v1/embeddings/models",
    ]

    request = requests[0]

    assert request.url.path == "/api/v1/models"

    assert request.url.params["output_modalities"] == "all"

    assert request.headers["Authorization"] == "Bearer test-key"


def test_openrouter_directory_resolves_one_model() -> None:
    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        assert request.url.path == "/api/v1/model/example/frontier"

        return httpx.Response(
            200,
            json={
                "data": create_model_payload(),
            },
        )

    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    model = asyncio.run(directory.model("example/frontier"))

    assert model is not None
    assert model.model == "example/frontier"


def test_openrouter_directory_returns_none_for_unknown_model() -> None:
    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        return httpx.Response(404)

    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    model = asyncio.run(directory.model("example/missing"))

    assert model is None


def test_openrouter_directory_preserves_alias_identifier() -> None:
    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        payload = create_model_payload(model="anthropic/claude-sonnet-latest")

        payload["canonical_slug"] = "anthropic/claude-sonnet-4.6"

        return httpx.Response(
            200,
            json={
                "data": payload,
            },
        )

    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    model = asyncio.run(directory.model("anthropic/claude-sonnet-latest"))

    assert model is not None

    assert model.model == "anthropic/claude-sonnet-latest"


def test_openrouter_directory_supports_non_text_modalities() -> None:
    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        if request.url.path.endswith("/embeddings/models"):
            return httpx.Response(404)

        payload = create_model_payload()

        architecture = payload["architecture"]

        assert isinstance(
            architecture,
            dict,
        )

        architecture["output_modalities"] = [
            "image",
            "audio",
            "embeddings",
        ]

        return httpx.Response(
            200,
            json={
                "data": [
                    payload,
                ],
            },
        )

    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    models = asyncio.run(directory.models())

    assert models[0].output_modalities == frozenset(
        {
            ModelModality.IMAGE,
            ModelModality.AUDIO,
            ModelModality.EMBEDDINGS,
        }
    )


def test_openrouter_directory_ignores_unknown_modalities() -> None:
    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        payload = create_model_payload()

        architecture = payload["architecture"]

        assert isinstance(
            architecture,
            dict,
        )

        architecture["input_modalities"] = [
            "text",
            "telepathy",
        ]

        return httpx.Response(
            200,
            json={
                "data": [
                    payload,
                ],
            },
        )

    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    models = asyncio.run(directory.models())

    assert models[0].input_modalities == frozenset(
        {
            ModelModality.TEXT,
        }
    )


def test_openrouter_directory_omits_unknown_pricing() -> None:
    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        payload = create_model_payload()

        payload["pricing"] = {
            "prompt": "-1",
            "completion": "-1",
        }

        return httpx.Response(
            200,
            json={
                "data": [
                    payload,
                ],
            },
        )

    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    models = asyncio.run(directory.models())

    assert models[0].pricing is None


def test_openrouter_directory_raises_discovery_error_for_http_failure() -> None:
    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        return httpx.Response(500)

    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    with pytest.raises(
        ModelDiscoveryError,
        match="OpenRouter model discovery request failed",
    ):
        asyncio.run(directory.models())


def test_openrouter_directory_raises_discovery_error_for_invalid_payload() -> None:
    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "definitely": "not a model",
                    },
                ],
            },
        )

    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    with pytest.raises(
        ModelDiscoveryError,
        match=("OpenRouter returned invalid model directory data"),
    ):
        asyncio.run(directory.models())


def test_openrouter_directory_rejects_empty_model_identifier() -> None:
    directory = OpenRouterModelDirectory(create_configuration())

    with pytest.raises(
        ValueError,
        match=("OpenRouter model identifier must not be empty"),
    ):
        asyncio.run(directory.model(""))


def test_openrouter_directory_normalizes_zero_context_length_to_unknown() -> None:
    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        payload = create_model_payload()

        payload["context_length"] = 0

        return httpx.Response(
            200,
            json={
                "data": [
                    payload,
                ],
            },
        )

    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    models = asyncio.run(directory.models())

    assert models[0].context_window_tokens is None


def test_openrouter_directory_normalizes_zero_maximum_output_tokens_to_unknown() -> None:
    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        payload = create_model_payload()

        top_provider = payload["top_provider"]

        assert isinstance(
            top_provider,
            dict,
        )

        top_provider["max_completion_tokens"] = 0

        return httpx.Response(
            200,
            json={
                "data": [
                    payload,
                ],
            },
        )

    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=httpx.MockTransport(handle_request),
    )

    models = asyncio.run(directory.models())

    assert models[0].maximum_output_tokens is None


#
# Embedding models (ADR 0151)
#


EMBEDDING_PAYLOAD = {
    "id": "openai/text-embedding-3-small",
    "canonical_slug": "openai/text-embedding-3-small",
    "name": "OpenAI: Text Embedding 3 Small",
    "created": 1705953180,
    "context_length": 8192,
    "architecture": {
        "modality": "text->embeddings",
        "input_modalities": ["text"],
        "output_modalities": ["embeddings"],
        "tokenizer": "GPT",
    },
    "pricing": {"prompt": "0.00000002", "completion": "0"},
}


def embedding_listing(
    *,
    language: list[dict[str, object]] | None = None,
    embeddings: httpx.Response | None = None,
) -> httpx.MockTransport:
    """Return a stand-in OpenRouter serving its models and its embeddings listing."""

    async def handle_request(
        request: httpx.Request,
    ) -> httpx.Response:
        if request.url.path == "/api/v1/embeddings/models":
            return (
                embeddings
                if embeddings is not None
                else httpx.Response(200, json={"data": [EMBEDDING_PAYLOAD], "total_count": 1})
            )

        if request.url.path.startswith("/api/v1/model/"):
            return httpx.Response(404)

        return httpx.Response(200, json={"data": language or [create_model_payload()]})

    return httpx.MockTransport(handle_request)


def test_embedding_models_are_listed_from_openrouters_embeddings_listing() -> None:
    directory = OpenRouterModelDirectory(create_configuration(), transport=embedding_listing())

    models = {model.model: model for model in asyncio.run(directory.models())}

    assert sorted(models) == ["example/frontier", "openai/text-embedding-3-small"]

    embedding = models["openai/text-embedding-3-small"]

    assert embedding.display_name == "OpenAI: Text Embedding 3 Small"
    assert embedding.input_modalities == {ModelModality.TEXT}
    assert embedding.output_modalities == {ModelModality.EMBEDDINGS}
    assert embedding.context_window_tokens == 8192
    assert embedding.pricing is not None
    assert embedding.pricing.input_usd_per_million_tokens == pytest.approx(0.02)
    assert embedding.pricing.output_usd_per_million_tokens == 0.0


def test_a_model_in_both_listings_is_listed_once_as_an_embedding_model() -> None:
    also_in_models = {
        **create_model_payload(),
        "id": "openai/text-embedding-3-small",
        "name": "Text Embedding 3 Small",
    }
    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=embedding_listing(language=[create_model_payload(), also_in_models]),
    )

    models = [model for model in asyncio.run(directory.models())]

    assert [model.model for model in models].count("openai/text-embedding-3-small") == 1
    assert next(
        model for model in models if model.model == "openai/text-embedding-3-small"
    ).output_modalities == {ModelModality.EMBEDDINGS}


def test_an_entry_that_does_not_output_embeddings_is_not_an_embedding_model() -> None:
    chat_in_the_listing = httpx.Response(200, json={"data": [create_model_payload()]})
    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=embedding_listing(embeddings=chat_in_the_listing),
    )

    models = asyncio.run(directory.models())

    assert [model.output_modalities for model in models] == [frozenset({ModelModality.TEXT})]


def test_an_openrouter_without_the_embeddings_listing_has_no_embedding_models() -> None:
    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=embedding_listing(embeddings=httpx.Response(404)),
    )

    assert [model.model for model in asyncio.run(directory.models())] == ["example/frontier"]


def test_an_embeddings_listing_that_cannot_be_read_is_a_discovery_error() -> None:
    directory = OpenRouterModelDirectory(
        create_configuration(),
        transport=embedding_listing(embeddings=httpx.Response(200, text="<html>no</html>")),
    )

    with pytest.raises(ModelDiscoveryError, match="embedding model listing"):
        asyncio.run(directory.models())


def test_one_embedding_model_is_found_by_its_identifier() -> None:
    directory = OpenRouterModelDirectory(create_configuration(), transport=embedding_listing())

    found = asyncio.run(directory.model("openai/text-embedding-3-small"))

    assert found is not None
    assert found.output_modalities == {ModelModality.EMBEDDINGS}
