"""Tests for `azathoth agent launch` and `agent loop` (ADR 0175)."""

import json
from pathlib import Path
from uuid import UUID

import pytest

from azathoth import api
from tests.api.test_agent_launch import stocked
from tests.api.test_agent_runs import TWO_STEP_WORKFLOW_ID
from tests.cli.test_agent_commands import database, said

__all__ = ["database"]

AGENT = "c1750000-0000-4000-8000-000000000601"


def test_a_launch_says_what_it_launched_and_how_its_launch_workflow_went(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(database) as instance:
        stocked(instance)

    status, out, err = said(
        capsys,
        "agent",
        "launch",
        "Archivist",
        "--workflow",
        str(TWO_STEP_WORKFLOW_ID),
        "--input",
        json.dumps("one two"),
        "--loop",
        str(TWO_STEP_WORKFLOW_ID),
        "--id",
        AGENT,
    )

    assert status == 0, err
    assert out.startswith(
        f"Launched agent {AGENT}: Archivist.\nIts launch workflow succeeded: invocation "
    )

    status, shown, _ = said(capsys, "agent", "show", AGENT)

    assert f"Loop Workflow: {TWO_STEP_WORKFLOW_ID}" in shown.splitlines()


def test_a_launch_that_does_not_succeed_exits_1_and_stops_the_agent(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(database) as instance:
        stocked(instance, promoted=False)

    status, out, err = said(
        capsys,
        "agent",
        "launch",
        "Archivist",
        "--workflow",
        str(TWO_STEP_WORKFLOW_ID),
        "--id",
        AGENT,
    )

    assert (status, out) == (1, f"Launched agent {AGENT}: Archivist.\n")
    assert err.startswith("Its launch workflow did not succeed: ")
    assert err.endswith(f" Agent {AGENT} is stopped.\n")


def test_the_loop_is_named_cleared_and_kept_in_the_history(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(database) as instance:
        stocked(instance, promoted=False)
        agent = instance.agents.create("Archivist", agent_id=UUID(AGENT))

    assert said(capsys, "agent", "loop", AGENT, "--workflow", str(TWO_STEP_WORKFLOW_ID)) == (
        0,
        f"Agent {agent.id} loops on workflow {TWO_STEP_WORKFLOW_ID} from revision 2.\n",
        "",
    )
    assert said(capsys, "agent", "loop", AGENT, "--clear", "--reason", "paused work") == (
        0,
        f"Cleared the loop workflow of agent {agent.id} at revision 3.\n",
        "",
    )

    _, history, _ = said(capsys, "agent", "history", AGENT)

    assert [line.split("  (")[0] for line in history.splitlines()[1:]] == [
        "  1 created",
        f"  2 looped on {TWO_STEP_WORKFLOW_ID}",
        "  3 looped on nothing",
    ]
