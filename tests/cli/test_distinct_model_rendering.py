"""Tests that the command line shows which steps must differ and what a step passed over.

`workflow show` names, under each step, the steps whose model it must never
run on, whichever named the other, and `workflow export` keeps them. A kept
step run records the models it preferred to the one it ran on, which steps
it must differ from took first, and `run show` names them after its model.
A step run that passed over none records and shows none.
"""

import json
from pathlib import Path

import pytest

from azathoth import api
from azathoth.cli import main, render_workflow_run
from azathoth.workflows import WorkflowRun, WorkflowStepRun
from tests.api.test_check import ANSWER_STEP_ID, WORKFLOW_ID
from tests.api.test_distinct_model_runs import CHECK_STEP_ID, checked
from tests.cli.test_rendering import successful_run
from tests.cli.test_workflow_run import configure_database


def passed_over(
    run: WorkflowRun,
    *models: str,
) -> WorkflowRun:
    """Return the run with its one step having passed over the models given."""

    return run.model_copy(
        update={"steps": (run.steps[0].model_copy(update={"passed_over": models}),)}
    )


@pytest.fixture
def database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Path:
    """Point the command line at a database holding a workflow that checks its draft."""

    configured = configure_database(monkeypatch, tmp_path)
    configured.touch()

    with api.open(configured) as instance:
        instance.workflows.import_document(checked())

    return configured


# workflow show and workflow export


@pytest.mark.usefixtures("database")
def test_workflow_show_names_the_steps_each_must_differ_from_both_ways(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(("workflow", "show", str(WORKFLOW_ID))) == 0

    shown = capsys.readouterr().out

    assert (
        f"ID: {ANSWER_STEP_ID}\nType: prompt\nStrategy: answer\nDistinct From: {CHECK_STEP_ID}\n"
        in shown
    )
    assert (
        f"ID: {CHECK_STEP_ID}\nType: prompt\nStrategy: check\nDistinct From: {ANSWER_STEP_ID}\n"
        in shown
    )


@pytest.mark.usefixtures("database")
def test_workflow_export_keeps_the_steps_each_must_differ_from(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(("workflow", "export", str(WORKFLOW_ID))) == 0

    steps = json.loads(capsys.readouterr().out)["steps"]

    assert "distinct_from" not in steps[0]
    assert steps[1]["distinct_from"] == [str(ANSWER_STEP_ID)]


# run show


def test_a_step_run_names_what_it_passed_over_after_its_model() -> None:
    rendered = render_workflow_run(
        passed_over(successful_run(), "openrouter/example/alpha", "openrouter/example/beta")
    )

    assert (
        "Model: example/model\n"
        "Passed Over: openrouter/example/alpha, openrouter/example/beta\n"
        "Prompt Tokens:"
    ) in rendered


def test_a_step_run_that_passed_over_nothing_shows_and_records_nothing() -> None:
    run = successful_run()

    assert "Passed Over" not in render_workflow_run(run)
    assert "passed_over" not in run.steps[0].model_dump(mode="json")


def test_a_step_run_keeps_what_it_passed_over() -> None:
    step = passed_over(successful_run(), "openrouter/example/alpha").steps[0]
    dumped = step.model_dump(mode="json")

    assert dumped["passed_over"] == ["openrouter/example/alpha"]
    assert WorkflowStepRun.model_validate(dumped) == step
