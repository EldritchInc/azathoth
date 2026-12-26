"""Tests proving the checked-in context compactor workflow fits a compactor and runs as one.

`examples/workflows/context-compactor.json` asks a language model which keys
of one compartment group to set and unset (ADR 0176). It declares the
published schemas, so it can be named as the context's compactor, and a
stand-in model answering as a compactor would compacts a slice with it.
"""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from azathoth import api
from azathoth.mutable_context.contracts import CONTRACT_SCHEMAS, contract_violations
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import DeterministicLanguageModel, LanguageModelRegistry, ProviderModel
from azathoth.revisions import AUTHOR_VARIABLE
from azathoth.workflows import decode_workflow_document
from tests.api.test_check import StaticDirectory, identifier

PROJECT_ROOT = Path(__file__).parents[2]

WORKFLOW_DOCUMENT = PROJECT_ROOT / "examples" / "workflows" / "context-compactor.json"

EXAMPLES_README = PROJECT_ROOT / "examples" / "workflows" / "README.md"

EXAMPLES_TOUR = PROJECT_ROOT / "docs" / "examples.md"

FOLDING = ProviderModel(provider="provider-a", model="example/folding", display_name="Folding")

ANSWER = (
    '{"sets": [{"key": "style", "value": {"tone": "brisk"}}], "unsets": ["tone"], '
    '"reason": "Folded the tone into the style."}'
)


@pytest.fixture
def compacting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[api.Azathoth]:
    """Return an instance holding the example, served one model that answers as a compactor."""

    monkeypatch.setenv(AUTHOR_VARIABLE, "Eris")
    with api.Azathoth(
        open_repositories(tmp_path / "azathoth.db"),
        directories=(StaticDirectory((FOLDING,)),),
        language_models=LanguageModelRegistry(
            {
                identifier(FOLDING): DeterministicLanguageModel(
                    provider=FOLDING.provider, model=FOLDING.model, response_text=ANSWER
                )
            }
        ),
    ) as instance:
        instance.portfolio.add(identifier(FOLDING))
        instance.workflows.import_document(json.loads(WORKFLOW_DOCUMENT.read_text()))

        yield instance


def test_the_example_declares_the_published_schemas_and_fits_a_compactor() -> None:
    specification = decode_workflow_document(WORKFLOW_DOCUMENT.read_text(encoding="utf-8"))

    assert specification.input_schema == CONTRACT_SCHEMAS["compactor"]["input"]
    assert specification.output_schema == CONTRACT_SCHEMAS["compactor"]["output"]
    assert contract_violations(specification) == ()


def test_the_example_compacts_a_slice_as_its_model_answers(
    compacting: api.Azathoth,
) -> None:
    specification = decode_workflow_document(WORKFLOW_DOCUMENT.read_text(encoding="utf-8"))
    compacting.context.set_compactor(specification.metadata.id)
    compacting.production.promote(specification.metadata.id)

    for tone in ("formal", "warm", "brisk"):
        compacting.context.set("tone", tone)

    passed = compacting.context.compact()

    assert passed.compaction is not None
    assert passed.compaction.finished
    assert [(value.key, value.value) for value in compacting.context.list().values] == [
        ("style", {"tone": "brisk"})
    ]


def test_the_example_is_described_where_examples_are() -> None:
    assert "context-compactor.json" in EXAMPLES_README.read_text(encoding="utf-8")
    assert "workflows/context-compactor.json" in EXAMPLES_TOUR.read_text(encoding="utf-8")
