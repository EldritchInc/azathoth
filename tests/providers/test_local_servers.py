"""Tests for reaching models on servers on your own hardware (ADR 0145)."""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest

from azathoth.providers import (
    LOCAL_MODELS_VARIABLE,
    LocalIntegration,
    LocalModelDirectory,
    LocalModelRegistryLoader,
    LocalModels,
    LocalModelsConfigurationError,
    ModelCapability,
    ModelCatalog,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    Prompt,
    ProviderModel,
    ProviderModelDirectory,
    load_local_models,
    local_key_variables,
    model_metadata_from_provider_model,
    provider_secrets,
)

FREE = {"input_usd_per_million_tokens": 0, "output_usd_per_million_tokens": 0}

DOCUMENT: dict[str, Any] = {
    "version": 1,
    "servers": {
        "studio": {
            "base_url": "http://localhost:1234/v1",
            "models": {
                "qwen3-32b": {
                    "display_name": "Qwen3 32B",
                    "pricing": FREE,
                    "context_window_tokens": 32768,
                    "input_modalities": ["text", "image", "file"],
                    "capabilities": ["tool_use"],
                },
                "not-loaded": {"pricing": FREE},
            },
        },
        "gpu-box": {
            "base_url": "https://gpu.example.internal/v1",
            "api_key_variable": "GPU_BOX_KEY",
            "models": {
                "Qwen/Qwen3-8B": {
                    "pricing": {
                        "input_usd_per_million_tokens": 0.05,
                        "output_usd_per_million_tokens": 0.1,
                    },
                },
            },
        },
    },
}

LOADED = {
    "localhost:1234": ["qwen3-32b", "phi-4-mini"],
    "gpu.example.internal": ["Qwen/Qwen3-8B"],
}


def write(
    tmp_path: Path,
    document: object = DOCUMENT,
) -> Path:
    """Write the document, and return its path."""

    path = tmp_path / "local-models.json"
    path.write_text(json.dumps(document), encoding="utf-8")

    return path


def environment(
    tmp_path: Path,
    **extra: str,
) -> dict[str, str]:
    """Return an environment that turns local servers on, with the GPU box's key."""

    return {LOCAL_MODELS_VARIABLE: str(write(tmp_path)), "GPU_BOX_KEY": "gpu-key", **extra}


def servers(
    seen: list[httpx.Request],
    *,
    down: frozenset[str] = frozenset(),
    answers: dict[str, httpx.Response] | None = None,
) -> httpx.MockTransport:
    """Return stand-in servers, by host, that record every request."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        host = request.url.netloc.decode("ascii")

        if host in down or request.url.host in down:
            raise httpx.ConnectError("connection refused")

        if answers is not None and host in answers:
            return answers[host]

        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={"object": "list", "data": [{"id": model} for model in LOADED[host]]},
            )

        body = json.loads(request.content)

        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "choices": [{"message": {"role": "assistant", "content": "positive"}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 100},
            },
        )

    return httpx.MockTransport(handler)


def listed(
    tmp_path: Path,
    seen: list[httpx.Request] | None = None,
    **kwargs: Any,
) -> dict[str, ProviderModel]:
    """Return what the directory lists, by model."""

    directory = LocalModelDirectory(
        load_local_models(write(tmp_path)),
        environment(tmp_path),
        transport=servers(seen if seen is not None else [], **kwargs),
    )

    return {model.model: model for model in asyncio.run(directory.models())}


#
# The integration
#


def test_local_servers_are_one_provider_on_when_the_document_is_named(
    tmp_path: Path,
) -> None:
    integration = LocalIntegration()

    assert integration.name == "local"
    assert integration.variables == (LOCAL_MODELS_VARIABLE,)
    assert integration.enabled(environment(tmp_path))
    assert not integration.enabled({LOCAL_MODELS_VARIABLE: "  "})
    assert not integration.enabled({})


def test_the_integration_reads_the_document_when_reached(
    tmp_path: Path,
) -> None:
    directory = LocalIntegration().directory(environment(tmp_path))

    assert directory.provider == "local"

    with pytest.raises(LocalModelsConfigurationError):
        LocalIntegration().directory({LOCAL_MODELS_VARIABLE: str(tmp_path / "missing.json")})

    with pytest.raises(ValueError, match="local servers are off"):
        LocalIntegration().directory({})


#
# Discovery
#


def test_the_directory_is_the_local_providers() -> None:
    directory: ProviderModelDirectory = LocalModelDirectory(LocalModels(), {})

    assert directory.provider == "local"


def test_a_loaded_and_declared_model_is_listed_as_declared(
    tmp_path: Path,
) -> None:
    model = listed(tmp_path)["studio/qwen3-32b"]

    assert model.provider == "local"
    assert model.identifier == "local/studio/qwen3-32b"
    assert model.display_name == "Qwen3 32B"
    assert model.pricing == ModelPricing(
        input_usd_per_million_tokens=0.0,
        output_usd_per_million_tokens=0.0,
    )
    assert model.context_window_tokens == 32768
    assert model.input_modalities == {ModelModality.TEXT, ModelModality.IMAGE, ModelModality.FILE}
    assert model.capabilities == {ModelCapability.TOOL_USE}


def test_a_loaded_model_the_document_does_not_declare_is_listed_unpriced(
    tmp_path: Path,
) -> None:
    model = listed(tmp_path)["studio/phi-4-mini"]

    assert model.display_name == "phi-4-mini"
    assert model.pricing is None
    assert model.input_modalities == {ModelModality.TEXT}


def test_a_declared_model_the_server_has_not_loaded_is_not_listed(
    tmp_path: Path,
) -> None:
    assert "studio/not-loaded" not in listed(tmp_path)


def test_a_model_name_may_hold_slashes(
    tmp_path: Path,
) -> None:
    assert listed(tmp_path)["gpu-box/Qwen/Qwen3-8B"].identifier == "local/gpu-box/Qwen/Qwen3-8B"


def test_each_server_is_asked_with_its_own_key_or_none(
    tmp_path: Path,
) -> None:
    seen: list[httpx.Request] = []

    listed(tmp_path, seen)

    by_host = {request.url.host: request for request in seen}

    assert str(by_host["localhost"].url) == "http://localhost:1234/v1/models"
    assert "Authorization" not in by_host["localhost"].headers
    assert by_host["gpu.example.internal"].headers["Authorization"] == "Bearer gpu-key"


def test_a_server_whose_key_variable_is_not_set_cannot_be_used(
    tmp_path: Path,
) -> None:
    with pytest.raises(LocalModelsConfigurationError, match="GPU_BOX_KEY"):
        LocalModelDirectory(
            load_local_models(write(tmp_path)),
            {LOCAL_MODELS_VARIABLE: str(write(tmp_path))},
        )


def test_a_server_that_cannot_be_reached_lists_nothing_and_says_so(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        models = listed(tmp_path, down=frozenset({"localhost"}))

    assert sorted(models) == ["gpu-box/Qwen/Qwen3-8B"]
    assert (
        "Local server 'studio' at http://localhost:1234/v1 could not be reached; "
        "its models are not available."
    ) in caplog.messages


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(500, json={"error": "loading"}),
        httpx.Response(200, text="<html>not a model server</html>"),
        httpx.Response(200, json={"models": []}),
    ],
    ids=["refused", "not json", "no data"],
)
def test_a_server_that_does_not_answer_as_a_model_server_lists_nothing(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    answer: httpx.Response,
) -> None:
    with caplog.at_level(logging.WARNING):
        models = listed(tmp_path, answers={"localhost:1234": answer})

    assert sorted(models) == ["gpu-box/Qwen/Qwen3-8B"]
    assert any("'studio'" in message for message in caplog.messages)


def test_one_model_is_found_by_server_and_name(
    tmp_path: Path,
) -> None:
    directory = LocalModelDirectory(
        load_local_models(write(tmp_path)),
        environment(tmp_path),
        transport=servers([]),
    )

    found = asyncio.run(directory.model("gpu-box/Qwen/Qwen3-8B"))

    assert found is not None
    assert found.model == "gpu-box/Qwen/Qwen3-8B"
    assert asyncio.run(directory.model("studio/not-loaded")) is None
    assert asyncio.run(directory.model("nowhere/model")) is None


#
# Running
#


def catalog(
    tmp_path: Path,
) -> ModelCatalog:
    """Return the local models discovery lists, beside one model of another provider."""

    return ModelCatalog(
        models=(
            *(model_metadata_from_provider_model(model) for model in listed(tmp_path).values()),
            ModelMetadata(provider="openrouter", model="openai/gpt-test", display_name="Test"),
            ModelMetadata(provider="local", model="retired/old-model", display_name="Old"),
        )
    )


def test_the_registry_runs_the_local_models_of_servers_the_document_declares(
    tmp_path: Path,
) -> None:
    registry = LocalModelRegistryLoader(
        load_local_models(write(tmp_path)),
        environment(tmp_path),
    ).load_registry(catalog(tmp_path))

    assert set(registry.identifiers) == {
        "local/studio/qwen3-32b",
        "local/studio/phi-4-mini",
        "local/gpu-box/Qwen/Qwen3-8B",
    }


def test_a_local_model_is_asked_by_the_name_its_server_knows_it_by(
    tmp_path: Path,
) -> None:
    seen: list[httpx.Request] = []
    registry = LocalModelRegistryLoader(
        load_local_models(write(tmp_path)),
        environment(tmp_path),
        transport=servers(seen),
    ).load_registry(catalog(tmp_path))
    model = registry.get("local/gpu-box/Qwen/Qwen3-8B")

    assert model is not None

    reply = asyncio.run(model.complete(Prompt(text="Classify this.")))

    (request,) = seen

    assert str(request.url) == "https://gpu.example.internal/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer gpu-key"
    assert json.loads(request.content)["model"] == "Qwen/Qwen3-8B"
    assert reply.provider == "local"
    assert reply.model == "gpu-box/Qwen/Qwen3-8B"
    assert reply.estimated_cost_usd == pytest.approx((1000 * 0.05 + 100 * 0.1) / 1_000_000)
    assert reply.cost_basis == "estimated"


def test_a_free_local_model_costs_an_estimated_zero(
    tmp_path: Path,
) -> None:
    registry = LocalModelRegistryLoader(
        load_local_models(write(tmp_path)),
        environment(tmp_path),
        transport=servers([]),
    ).load_registry(catalog(tmp_path))
    model = registry.get("local/studio/qwen3-32b")

    assert model is not None

    reply = asyncio.run(model.complete(Prompt(text="Classify this.")))

    assert reply.estimated_cost_usd == 0.0
    assert reply.cost_basis == "estimated"


#
# Keys
#


def test_the_documents_key_variables_are_kept_as_secrets(
    tmp_path: Path,
) -> None:
    values = environment(tmp_path, UNRELATED="ignored")

    assert local_key_variables(values) == ("GPU_BOX_KEY",)

    kept = dict(provider_secrets(values))

    assert set(kept) == {LOCAL_MODELS_VARIABLE, "GPU_BOX_KEY"}
    assert kept["GPU_BOX_KEY"].get_secret_value() == "gpu-key"
    assert "gpu-key" not in repr(provider_secrets(values))


def test_a_document_that_cannot_be_read_names_no_key_variables(
    tmp_path: Path,
) -> None:
    assert local_key_variables({LOCAL_MODELS_VARIABLE: str(tmp_path / "missing.json")}) == ()
    assert local_key_variables({}) == ()
