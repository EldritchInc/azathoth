"""Tests for `azathoth model embed`, here and on a remote (ADR 0151)."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from azathoth import api
from azathoth.cli import embeddings, main
from azathoth.providers import (
    DeterministicEmbeddingModel,
    DeterministicLanguageModel,
    LanguageModelRegistry,
    ModelCatalog,
    ModelMetadata,
    ModelModality,
    ProviderModel,
)
from azathoth.revisions import AUTHOR_VARIABLE
from tests.api.test_models import StaticDirectory
from tests.cli.test_remote_option import Reaching
from tests.cli.test_workflow_run import configure_database
from tests.remote.test_call_routes import ERIS, Served

EMBEDDER = "provider-a/example/embedder"

CHAT = "provider-a/example/chat"

URL = "http://remote.test"

TOKEN_VARIABLE = "AZATHOTH_ORIGIN_TOKEN"


@pytest.fixture
def served(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Serve one embedding model and one language model, from a database of their own."""

    configure_database(monkeypatch, tmp_path)
    runtime = SimpleNamespace(
        models=ModelCatalog(
            models=(
                ModelMetadata(
                    provider="provider-a",
                    model="example/embedder",
                    display_name="Embedder",
                    output_modalities=frozenset({ModelModality.EMBEDDINGS}),
                ),
                ModelMetadata(provider="provider-a", model="example/chat", display_name="Chat"),
            )
        ),
        language_models=LanguageModelRegistry(
            models={CHAT: DeterministicLanguageModel()},
            embedding_models={
                EMBEDDER: DeterministicEmbeddingModel(
                    provider="provider-a", model="example/embedder"
                )
            },
        ),
    )
    monkeypatch.setattr(embeddings, "load_runtime", lambda configuration: runtime)


def test_model_embed_prints_the_model_the_shape_and_the_cost(
    served: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = main(["model", "embed", EMBEDDER, "--text", "Earth is round.", "--text", "Paris."])
    printed = capsys.readouterr()

    assert status == 0
    assert printed.out == (
        f"Model: {EMBEDDER}\nTexts: 2\nDimensions: 8\nPrompt Tokens: 4\n"
        "Cost: $0.00000000 (billed)\n"
    )


def test_model_embed_prints_the_vectors_as_json_in_the_dimension_asked(
    served: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = main(
        [
            "model",
            "embed",
            EMBEDDER,
            "--text",
            "Earth is round.",
            "--dimensions",
            "4",
            "--output",
            "json",
        ]
    )
    embedded = json.loads(capsys.readouterr().out)

    assert status == 0
    assert embedded["model"] == EMBEDDER
    assert embedded["dimensions"] == 4
    assert len(embedded["vectors"]) == 1
    assert len(embedded["vectors"][0]) == 4


def test_model_embed_refuses_a_model_that_does_not_embed(
    served: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = main(["model", "embed", CHAT, "--text", "Earth is round."])

    assert status == 1
    assert capsys.readouterr().err == f"Model {CHAT!r} is not an embedding model.\n"


def test_model_embed_says_the_same_on_a_remote(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    here = configure_database(monkeypatch, tmp_path)
    here.touch()

    with api.open(here) as instance:
        instance.remotes.add("origin", URL, token_variable=TOKEN_VARIABLE)

    there = tmp_path / "remote.db"
    shutil.copyfile(here, there)
    embedder = ProviderModel(
        provider="provider-a",
        model="example/embedder",
        display_name="Embedder",
        output_modalities=frozenset({ModelModality.EMBEDDINGS}),
    )
    registry = LanguageModelRegistry(
        embedding_models={
            EMBEDDER: DeterministicEmbeddingModel(provider="provider-a", model="example/embedder")
        },
    )
    catalog = ModelCatalog(
        models=(
            ModelMetadata(
                provider="provider-a",
                model="example/embedder",
                display_name="Embedder",
                output_modalities=frozenset({ModelModality.EMBEDDINGS}),
            ),
        )
    )
    runtime = SimpleNamespace(models=catalog, language_models=registry)
    monkeypatch.setattr(embeddings, "load_runtime", lambda configuration: runtime)
    monkeypatch.setattr(
        "azathoth.api.instance.model_directories",
        lambda _settings: (StaticDirectory("provider-a", (embedder,)),),
    )
    monkeypatch.setattr(
        "azathoth.api.instance.language_models", lambda _settings, _models: registry
    )
    monkeypatch.setenv(AUTHOR_VARIABLE, ERIS.name)
    monkeypatch.setenv(TOKEN_VARIABLE, "azr_origin")
    monkeypatch.setattr(httpx, "Client", Reaching(Served(there, principal=ERIS)))
    script = (
        ("model", "embed", EMBEDDER, "--text", "Earth is round.", "--text", "Paris."),
        (
            "model",
            "embed",
            EMBEDDER,
            "--text",
            "Earth is round.",
            "--dimensions",
            "4",
            "--output",
            "json",
        ),
        ("model", "embed", "provider-a/example/missing", "--text", "Earth is round."),
    )

    for command in script:
        status_here = main(list(command))
        printed_here = capsys.readouterr()
        status_there = main([*command, "--remote", "origin"])
        printed_there = capsys.readouterr()

        assert (status_there, printed_there.out, printed_there.err) == (
            status_here,
            printed_here.out,
            printed_here.err,
        ), command
