"""Tests for the local models document (ADR 0145)."""

import json
from pathlib import Path
from typing import Any

import pytest

from azathoth.providers import (
    LOCAL_MODELS_VARIABLE,
    LOCAL_PROVIDER,
    LocalModels,
    LocalModelsConfigurationError,
    ModelCapability,
    ModelModality,
    ModelPricing,
    ProviderSetupError,
    load_local_models,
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
                    "maximum_output_tokens": 8192,
                    "input_modalities": ["text", "image", "file"],
                    "capabilities": ["tool_use"],
                },
                "Qwen/Qwen3-8B": {},
            },
        },
        "gpu-box": {
            "base_url": "https://gpu.example.internal/v1",
            "api_key_variable": "GPU_BOX_KEY",
            "timeout_seconds": 600,
            "models": {
                "llama-3.3-70b": {
                    "pricing": {
                        "input_usd_per_million_tokens": 0.05,
                        "output_usd_per_million_tokens": 0.05,
                    },
                },
            },
        },
    },
    "ollama": {
        "llama3.3:70b": {
            "input_usd_per_million_tokens": 0.02,
            "output_usd_per_million_tokens": 0.02,
        },
    },
}


def write(
    tmp_path: Path,
    content: object,
) -> Path:
    """Write one document, and return its path."""

    path = tmp_path / "local-models.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")

    return path


def changed(
    *path: str,
    value: object,
) -> dict[str, Any]:
    """Return the document with one value changed, or removed when it is `...`."""

    document: dict[str, Any] = json.loads(json.dumps(DOCUMENT))
    target = document

    for key in path[:-1]:
        target = target[key]

    if value is ...:
        del target[path[-1]]
    else:
        target[path[-1]] = value

    return document


def refusal(
    tmp_path: Path,
    content: object,
) -> str:
    """Return the message a document is refused with."""

    with pytest.raises(LocalModelsConfigurationError) as raised:
        load_local_models(write(tmp_path, content))

    return str(raised.value)


#
# Names
#


def test_local_models_are_named_local_and_turned_on_by_one_variable() -> None:
    assert LOCAL_PROVIDER == "local"
    assert LOCAL_MODELS_VARIABLE == "AZATHOTH_LOCAL_MODELS"


#
# A good document
#


def test_a_document_declares_servers_and_their_models(
    tmp_path: Path,
) -> None:
    document = load_local_models(write(tmp_path, DOCUMENT))

    assert isinstance(document, LocalModels)
    assert list(document.servers) == ["studio", "gpu-box"]

    studio = document.servers["studio"]

    assert studio.base_url == "http://localhost:1234/v1"
    assert studio.api_key_variable is None
    assert studio.timeout_seconds == 300.0

    qwen = studio.models["qwen3-32b"]

    assert qwen.display_name == "Qwen3 32B"
    assert qwen.pricing == ModelPricing(
        input_usd_per_million_tokens=0.0,
        output_usd_per_million_tokens=0.0,
    )
    assert qwen.context_window_tokens == 32768
    assert qwen.maximum_output_tokens == 8192
    assert qwen.input_modalities == {ModelModality.TEXT, ModelModality.IMAGE, ModelModality.FILE}
    assert qwen.output_modalities == {ModelModality.TEXT}
    assert qwen.capabilities == {ModelCapability.TOOL_USE}
    assert qwen.reads_pdfs


def test_a_model_declared_with_nothing_is_a_text_model_with_no_price(
    tmp_path: Path,
) -> None:
    model = load_local_models(write(tmp_path, DOCUMENT)).servers["studio"].models["Qwen/Qwen3-8B"]

    assert model.display_name is None
    assert model.pricing is None
    assert model.input_modalities == {ModelModality.TEXT}
    assert model.output_modalities == {ModelModality.TEXT}
    assert model.capabilities == frozenset()
    assert not model.reads_pdfs


def test_a_server_names_the_variable_its_key_is_in_and_its_own_timeout(
    tmp_path: Path,
) -> None:
    server = load_local_models(write(tmp_path, DOCUMENT)).servers["gpu-box"]

    assert server.api_key_variable == "GPU_BOX_KEY"
    assert server.timeout_seconds == 600.0


def test_the_document_prices_ollama_models_by_name_and_tag(
    tmp_path: Path,
) -> None:
    document = load_local_models(write(tmp_path, DOCUMENT))

    assert document.ollama_price("llama3.3:70b") == ModelPricing(
        input_usd_per_million_tokens=0.02,
        output_usd_per_million_tokens=0.02,
    )
    assert document.ollama_price("qwen3:8b") is None


def test_the_key_variables_are_listed_once_each_in_order(
    tmp_path: Path,
) -> None:
    document = changed("servers", "studio", "api_key_variable", value="GPU_BOX_KEY")

    assert load_local_models(write(tmp_path, document)).key_variables == ("GPU_BOX_KEY",)


def test_an_empty_document_declares_nothing(
    tmp_path: Path,
) -> None:
    document = load_local_models(write(tmp_path, {"version": 1}))

    assert document.servers == {}
    assert document.key_variables == ()


#
# A document that cannot be used
#


def test_a_refusal_is_a_setup_error_naming_the_variable_and_the_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "missing.json"

    with pytest.raises(ProviderSetupError) as raised:
        load_local_models(path)

    assert isinstance(raised.value, ValueError)
    assert str(raised.value).startswith(f"{LOCAL_MODELS_VARIABLE} {path} is not a valid")


def test_a_document_that_is_not_json_is_refused_with_its_line(
    tmp_path: Path,
) -> None:
    assert "invalid JSON at line 2" in refusal(tmp_path, '{\n  "version": 1,,\n}')


@pytest.mark.parametrize(
    ("path", "value", "says"),
    [
        (("version",), 2, "version"),
        (("servers", "studio", "base_url"), "localhost:1234", "base_url"),
        (("servers", "studio", "base_url"), "ftp://studio/v1", "base_url"),
        (("servers", "studio", "timeout_seconds"), 0, "timeout_seconds"),
        (("servers", "studio", "api_key_variable"), "not a name", "api_key_variable"),
        (("servers", "studio", "models", "qwen3-32b", "context_window_tokens"), 0, "context"),
        (("servers", "studio", "models", "qwen3-32b", "input_modalities"), ["smell"], "input"),
        (("servers", "studio", "models", "qwen3-32b", "unexpected"), 1, "unexpected"),
        (("servers", "studio", "base_url"), ..., "base_url"),
        (("unexpected",), {}, "unexpected"),
    ],
)
def test_a_document_that_is_not_a_local_models_document_is_refused_naming_where(
    tmp_path: Path,
    path: tuple[str, ...],
    value: object,
    says: str,
) -> None:
    assert says in refusal(tmp_path, changed(*path, value=value))


@pytest.mark.parametrize("name", ["Studio", "my studio", "studio/2", "-studio", ""])
def test_a_server_name_is_one_lowercase_segment(
    tmp_path: Path,
    name: str,
) -> None:
    document = {"version": 1, "servers": {name: DOCUMENT["servers"]["studio"]}}

    assert "server" in refusal(tmp_path, document)


def test_a_model_name_is_never_empty(
    tmp_path: Path,
) -> None:
    document = changed("servers", "studio", "models", value={"": {}})

    assert "models" in refusal(tmp_path, document)


def test_a_key_is_never_written_in_the_document(
    tmp_path: Path,
) -> None:
    document = changed("servers", "gpu-box", "api_key", value="sk-secret")

    message = refusal(tmp_path, document)

    assert "api_key_variable" in message
    assert "sk-secret" not in message


def test_a_server_named_twice_is_refused_rather_than_one_silently_kept(
    tmp_path: Path,
) -> None:
    text = (
        '{"version": 1, "servers": {'
        '"studio": {"base_url": "http://a/v1", "models": {}}, '
        '"studio": {"base_url": "http://b/v1", "models": {}}}}'
    )

    assert '"studio" twice' in refusal(tmp_path, text)


def test_a_model_named_twice_on_one_server_is_refused(
    tmp_path: Path,
) -> None:
    text = (
        '{"version": 1, "servers": {"studio": {"base_url": "http://a/v1", '
        '"models": {"m": {}, "m": {}}}}}'
    )

    assert '"m" twice' in refusal(tmp_path, text)
