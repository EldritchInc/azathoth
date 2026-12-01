"""Tests for reaching Ollama (ADR 0145).

Ollama is reached through a stand-in that answers as its documented API
does: `GET /api/tags`, `POST /api/show`, and OpenAI-shaped completions at
`/v1/chat/completions`.
"""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

from azathoth.providers import (
    DEFAULT_OLLAMA_URL,
    FREE_AT_THE_MARGIN,
    LOCAL_MODELS_VARIABLE,
    OLLAMA_ENABLED_VARIABLE,
    OLLAMA_HOST_VARIABLE,
    LocalModels,
    LocalModelsConfigurationError,
    ModelCapability,
    ModelCatalog,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    OllamaIntegration,
    OllamaModelDirectory,
    OllamaModelRegistryLoader,
    Prompt,
    ProviderModel,
    ProviderModelDirectory,
    model_metadata_from_provider_model,
    ollama_base_url,
    ollama_enabled,
    provider_secrets,
)

TAGS = {
    "models": [
        {"name": "llama3.3:70b", "model": "llama3.3:70b", "size": 42_000_000_000},
        {"name": "gemma4:latest", "model": "gemma4:latest", "size": 9_600_000_000},
        {
            "name": "nomic-embed-text:latest",
            "model": "nomic-embed-text:latest",
            "size": 274_000_000,
        },
        {"name": "old-model:latest", "model": "old-model:latest", "size": 1_000_000},
    ]
}

SHOWN: dict[str, dict[str, Any]] = {
    "llama3.3:70b": {
        "capabilities": ["completion", "tools"],
        "model_info": {"general.architecture": "llama", "llama.context_length": 131072},
    },
    "gemma4:latest": {
        "capabilities": ["completion", "thinking", "vision"],
        "model_info": {"general.architecture": "gemma4", "gemma4.context_length": 131072},
    },
    "nomic-embed-text:latest": {
        "capabilities": ["embedding"],
        "model_info": {"general.architecture": "nomic-bert", "nomic-bert.context_length": 2048},
    },
    "old-model:latest": {
        "model_info": {"general.architecture": "llama"},
    },
}

PRICED = LocalModels.model_validate(
    {
        "version": 1,
        "ollama": {
            "llama3.3:70b": {
                "input_usd_per_million_tokens": 0.02,
                "output_usd_per_million_tokens": 0.04,
            },
        },
    }
)


def ollama(
    seen: list[httpx.Request],
    *,
    down: bool = False,
    tags: httpx.Response | None = None,
    refuse_show: frozenset[str] = frozenset(),
) -> httpx.MockTransport:
    """Return a stand-in Ollama that records every request."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        if down:
            raise httpx.ConnectError("connection refused")

        if request.url.path == "/api/tags":
            return tags if tags is not None else httpx.Response(200, json=TAGS)

        if request.url.path == "/api/show":
            name = json.loads(request.content)["model"]

            if name in refuse_show:
                return httpx.Response(404, json={"error": "model not found"})

            return httpx.Response(200, json=SHOWN[name])

        body = json.loads(request.content)

        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "choices": [{"message": {"role": "assistant", "content": "positive"}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
            },
        )

    return httpx.MockTransport(handler)


def listed(
    seen: list[httpx.Request] | None = None,
    *,
    prices: LocalModels | None = None,
    **kwargs: Any,
) -> dict[str, ProviderModel]:
    """Return what the directory lists, by model."""

    directory = OllamaModelDirectory(
        DEFAULT_OLLAMA_URL,
        prices=prices,
        transport=ollama(seen if seen is not None else [], **kwargs),
    )

    return {model.model: model for model in asyncio.run(directory.models())}


#
# Turning Ollama on and finding it
#


@pytest.mark.parametrize(
    ("value", "enabled"),
    [("1", True), ("true", True), ("ON", True), ("0", False), ("", False), (None, False)],
)
def test_ollama_is_on_when_its_variable_turns_it_on(
    value: str | None,
    enabled: bool,
) -> None:
    environment = {} if value is None else {OLLAMA_ENABLED_VARIABLE: value}

    assert ollama_enabled(environment) is enabled
    assert OllamaIntegration().enabled(environment) is enabled


@pytest.mark.parametrize(
    ("host", "url"),
    [
        (None, "http://localhost:11434"),
        ("", "http://localhost:11434"),
        ("127.0.0.1", "http://127.0.0.1:11434"),
        ("127.0.0.1:8000", "http://127.0.0.1:8000"),
        ("0.0.0.0", "http://localhost:11434"),
        ("0.0.0.0:11500", "http://localhost:11500"),
        ("https://ollama.example.internal", "https://ollama.example.internal"),
        ("http://gpu-box:11434/", "http://gpu-box:11434"),
    ],
)
def test_ollama_is_found_where_its_own_variable_says(
    host: str | None,
    url: str,
) -> None:
    environment = {} if host is None else {OLLAMA_HOST_VARIABLE: host}

    assert ollama_base_url(environment) == url


def test_the_integration_is_ollamas() -> None:
    integration = OllamaIntegration()

    assert integration.name == "ollama"
    assert integration.variables == (OLLAMA_ENABLED_VARIABLE, OLLAMA_HOST_VARIABLE)
    assert integration.directory({OLLAMA_ENABLED_VARIABLE: "1"}).provider == "ollama"

    with pytest.raises(ValueError, match="Ollama is off"):
        integration.directory({})


def test_ollamas_variables_are_kept_with_the_settings() -> None:
    kept = dict(provider_secrets({OLLAMA_ENABLED_VARIABLE: "1", OLLAMA_HOST_VARIABLE: "gpu:11434"}))

    assert {name: value.get_secret_value() for name, value in kept.items()} == {
        OLLAMA_ENABLED_VARIABLE: "1",
        OLLAMA_HOST_VARIABLE: "gpu:11434",
    }


#
# Discovery
#


def test_the_directory_is_ollamas() -> None:
    directory: ProviderModelDirectory = OllamaModelDirectory(DEFAULT_OLLAMA_URL)

    assert directory.provider == "ollama"


def test_ollama_is_asked_what_it_has_and_what_each_model_can_do() -> None:
    seen: list[httpx.Request] = []

    listed(seen)

    assert [(request.method, request.url.path) for request in seen] == [
        ("GET", "/api/tags"),
        ("POST", "/api/show"),
        ("POST", "/api/show"),
        ("POST", "/api/show"),
        ("POST", "/api/show"),
    ]
    assert json.loads(seen[1].content) == {"model": "llama3.3:70b"}


def test_models_that_complete_and_models_that_embed_are_listed() -> None:
    models = listed()

    assert sorted(models) == [
        "gemma4:latest",
        "llama3.3:70b",
        "nomic-embed-text:latest",
        "old-model:latest",
    ]
    assert models["nomic-embed-text:latest"].output_modalities == {ModelModality.EMBEDDINGS}


def test_a_model_is_described_as_ollama_shows_it() -> None:
    models = listed()

    llama = models["llama3.3:70b"]

    assert llama.provider == "ollama"
    assert llama.identifier == "ollama/llama3.3:70b"
    assert llama.display_name == "llama3.3:70b"
    assert llama.context_window_tokens == 131072
    assert llama.capabilities == {ModelCapability.TOOL_USE}
    assert llama.input_modalities == {ModelModality.TEXT}

    gemma = models["gemma4:latest"]

    assert gemma.capabilities == {ModelCapability.VISION}
    assert gemma.input_modalities == {ModelModality.TEXT, ModelModality.IMAGE}


def test_a_model_ollama_says_little_of_is_a_text_model_of_unknown_context() -> None:
    model = listed()["old-model:latest"]

    assert model.context_window_tokens is None
    assert model.capabilities == frozenset()


def test_a_model_ollama_will_not_show_is_listed_as_a_text_model() -> None:
    model = listed(refuse_show=frozenset({"gemma4:latest"}))["gemma4:latest"]

    assert model.input_modalities == {ModelModality.TEXT}
    assert model.context_window_tokens is None


def test_ollamas_models_are_free_at_the_margin_unless_the_document_prices_them() -> None:
    assert (
        ModelPricing(
            input_usd_per_million_tokens=0.0,
            output_usd_per_million_tokens=0.0,
        )
        == FREE_AT_THE_MARGIN
    )
    assert listed()["llama3.3:70b"].pricing == FREE_AT_THE_MARGIN

    priced = listed(prices=PRICED)

    assert priced["llama3.3:70b"].pricing == ModelPricing(
        input_usd_per_million_tokens=0.02,
        output_usd_per_million_tokens=0.04,
    )
    assert priced["gemma4:latest"].pricing == FREE_AT_THE_MARGIN


def test_ollama_that_cannot_be_reached_lists_nothing_and_says_so(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        assert listed(down=True) == {}

    assert (
        "Ollama at http://localhost:11434 could not be reached; its models are not available."
    ) in caplog.messages


@pytest.mark.parametrize(
    "tags",
    [httpx.Response(500, json={"error": "starting"}), httpx.Response(200, text="not json")],
    ids=["refused", "not json"],
)
def test_ollama_that_does_not_answer_as_ollama_lists_nothing(
    tags: httpx.Response,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        assert listed(tags=tags) == {}

    assert any("Ollama at" in message for message in caplog.messages)


def test_one_model_is_found_by_name_and_tag() -> None:
    directory = OllamaModelDirectory(DEFAULT_OLLAMA_URL, transport=ollama([]))

    found = asyncio.run(directory.model("llama3.3:70b"))

    assert found is not None
    assert found.identifier == "ollama/llama3.3:70b"
    embedding = asyncio.run(directory.model("nomic-embed-text:latest"))

    assert embedding is not None
    assert embedding.output_modalities == {ModelModality.EMBEDDINGS}


def test_the_integration_takes_prices_from_the_local_models_document(
    tmp_path: Path,
) -> None:
    path = tmp_path / "local-models.json"
    path.write_text(json.dumps(PRICED.model_dump()), encoding="utf-8")

    directory = OllamaIntegration().directory(
        {OLLAMA_ENABLED_VARIABLE: "1", LOCAL_MODELS_VARIABLE: str(path)}
    )

    assert isinstance(directory, OllamaModelDirectory)
    assert directory.prices == PRICED

    with pytest.raises(LocalModelsConfigurationError):
        OllamaIntegration().directory(
            {OLLAMA_ENABLED_VARIABLE: "1", LOCAL_MODELS_VARIABLE: str(tmp_path / "missing.json")}
        )


#
# Running
#


def test_an_ollama_model_completes_through_its_openai_shaped_api_for_free() -> None:
    seen: list[httpx.Request] = []
    models = listed()
    catalog = ModelCatalog(
        models=(
            model_metadata_from_provider_model(models["llama3.3:70b"]),
            ModelMetadata(provider="openrouter", model="openai/gpt-test", display_name="Test"),
        )
    )
    registry = OllamaModelRegistryLoader(DEFAULT_OLLAMA_URL, transport=ollama(seen)).load_registry(
        catalog
    )

    assert registry.identifiers == ("ollama/llama3.3:70b",)

    model = registry.get("ollama/llama3.3:70b")

    assert model is not None

    reply = asyncio.run(model.complete(Prompt(text="Classify this.")))

    (request,) = seen

    assert str(request.url) == "http://localhost:11434/v1/chat/completions"
    assert "Authorization" not in request.headers
    assert json.loads(request.content)["model"] == "llama3.3:70b"
    assert reply.provider == "ollama"
    assert reply.model == "llama3.3:70b"
    assert reply.estimated_cost_usd == 0.0
    assert reply.cost_basis == "estimated"
