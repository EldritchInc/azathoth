"""Tests for `workflow run --agent` and `workflow invoke --agent` (ADR 0174).

A run started for an agent records it, `run show` names it, and so does
every child the run starts. A run for an agent that does not exist or is
not active starts nothing and says why.
"""

import json
from pathlib import Path

import pytest

from azathoth.context import encode_step_lineage
from azathoth.persistence.repositories import open_repositories
from azathoth.tools import LINEAGE_ENVIRONMENT_VARIABLE
from tests.cli.test_keyed_invocation import cli, walkthrough
from tests.cli.test_lineage_commands import calling_step
from tests.examples.test_word_count_messages_examples import WORKFLOW_ID as CHILD_WORKFLOW_ID

__all__ = ["walkthrough"]

AGENT = "8b000000-0000-4000-8000-000000000601"

MISSING = "8b000000-0000-4000-8000-000000000602"


def created(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Create the agent the tests run for."""

    status, _, err = cli(capsys, "agent", "create", "Archivist", "--id", AGENT)

    assert status == 0, err


def shown(
    capsys: pytest.CaptureFixture[str],
    walkthrough: Path,
) -> str:
    """Return what `run show` prints for the child workflow's one run."""

    (run,) = open_repositories(walkthrough).runs.runs_for_workflow(CHILD_WORKFLOW_ID)
    status, out, err = cli(capsys, "run", "show", str(run.id))

    assert status == 0, err

    return out


@pytest.mark.parametrize("command", ["run", "invoke"])
def test_a_run_for_an_agent_is_shown_acting_for_it(
    walkthrough: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    created(capsys)

    status, _, err = cli(
        capsys,
        "workflow",
        command,
        str(CHILD_WORKFLOW_ID),
        "--input",
        json.dumps("the old ones wait"),
        "--agent",
        AGENT,
        "--output",
        "result",
    )

    assert status == 0, err

    lines = shown(capsys, walkthrough).splitlines()

    run_id = next(index for index, line in enumerate(lines) if line.startswith("Run ID: "))

    assert lines.count(f"Agent ID: {AGENT}") == 1
    assert lines.index(f"Agent ID: {AGENT}") > run_id


def test_a_run_for_no_agent_shows_none(
    walkthrough: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, _, err = cli(
        capsys,
        "workflow",
        "run",
        str(CHILD_WORKFLOW_ID),
        "--input",
        json.dumps("the old ones wait"),
        "--output",
        "result",
    )

    assert status == 0, err
    assert "Agent ID:" not in shown(capsys, walkthrough)


@pytest.mark.parametrize("command", ["run", "invoke"])
def test_a_run_for_an_unknown_agent_starts_nothing(
    walkthrough: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    status, out, err = cli(
        capsys,
        "workflow",
        command,
        str(CHILD_WORKFLOW_ID),
        "--input",
        json.dumps("x"),
        "--agent",
        MISSING,
    )

    assert (status, out, err) == (1, "", f"No agent has ID {MISSING}.\n")
    assert open_repositories(walkthrough).runs.runs_for_workflow(CHILD_WORKFLOW_ID) == ()


@pytest.mark.parametrize(("change", "status"), [("pause", "paused"), ("stop", "stopped")])
@pytest.mark.parametrize("command", ["run", "invoke"])
def test_a_run_for_an_agent_not_active_starts_nothing(
    walkthrough: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
    change: str,
    status: str,
) -> None:
    created(capsys)
    cli(capsys, "agent", change, AGENT)

    refused = cli(
        capsys,
        "workflow",
        command,
        str(CHILD_WORKFLOW_ID),
        "--input",
        json.dumps("x"),
        "--agent",
        AGENT,
    )

    assert refused == (1, "", f"Agent {AGENT} is {status}, so no run is started for it.\n")
    assert open_repositories(walkthrough).runs.runs_for_workflow(CHILD_WORKFLOW_ID) == ()


def test_a_child_run_takes_no_agent_of_its_own(
    walkthrough: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created(capsys)
    monkeypatch.setenv(LINEAGE_ENVIRONMENT_VARIABLE, encode_step_lineage(calling_step(0)))

    refused = cli(
        capsys,
        "workflow",
        "run",
        str(CHILD_WORKFLOW_ID),
        "--input",
        json.dumps("x"),
        "--agent",
        AGENT,
    )

    assert refused == (
        1,
        "",
        "A run another run's step started acts for its root's agent, and takes no other.\n",
    )
