"""Tests for `azathoth context compactor show`, `set` and `clear` (ADR 0176)."""

import json
from pathlib import Path

import pytest

from azathoth import api
from tests.cli.test_agent_commands import database, said
from tests.mutable_context.test_compactor_contract import COMPACTOR_WORKFLOW_ID, fitting_workflow

__all__ = ["database"]


@pytest.fixture
def held(
    database: Path,
) -> Path:
    """Hold a fitting compactor in the command line's database."""

    with api.open(database) as instance:
        instance.workflows.import_document(fitting_workflow())

    return database


@pytest.mark.usefixtures("held")
def test_a_compactor_is_named_shown_and_cleared(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "context", "compactor", "show") == (
        0,
        "The context names no compactor.\n",
        "",
    )
    assert said(capsys, "context", "compactor", "set", str(COMPACTOR_WORKFLOW_ID)) == (
        0,
        f"Compactor: workflow {COMPACTOR_WORKFLOW_ID}, not in production\n"
        "Named by Eris Discordia at <TIME>\n",
        "",
    )

    status, shown, _ = said(capsys, "context", "compactor", "show", "--output", "json")

    assert status == 0
    assert json.loads(shown)["setting"]["workflow_id"] == str(COMPACTOR_WORKFLOW_ID)

    assert said(capsys, "context", "compactor", "clear") == (
        0,
        "The context names no compactor.\n",
        "",
    )

    _, history, _ = said(capsys, "context", "compactor", "show", "--output", "json")

    assert [setting["workflow_id"] for setting in json.loads(history)["history"]] == [
        str(COMPACTOR_WORKFLOW_ID),
        None,
    ]


@pytest.mark.usefixtures("held")
def test_naming_what_cannot_be_named_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing = "c1760000-0000-4000-8000-0000000003ff"

    assert said(capsys, "context", "compactor", "set", missing) == (
        1,
        "",
        f"Workflow {missing} is not configured.\n",
    )
    assert said(capsys, "context", "compactor", "clear") == (
        1,
        "",
        "The context names no compactor.\n",
    )
