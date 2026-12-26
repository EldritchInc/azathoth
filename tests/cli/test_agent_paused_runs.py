"""Tests for `azathoth agent resume`, `stop` and `end` resuming the runs a pause stopped (ADR 0174).

Once a change leaves an agent no longer paused, every run its pause
stopped is resumed and reported as `run resume` reports it: a run of a
resumed agent carries on, and one of a stopped or ended agent halts.
"""

from pathlib import Path
from uuid import UUID

import pytest

from azathoth import api
from azathoth.cli.termination import PAUSED_STATUS
from azathoth.persistence.repositories import open_repositories
from tests.api.test_agent_runs import TWO_STEP_WORKFLOW_ID, acting, run
from tests.cli.test_agent_commands import database, said

__all__ = ["database"]


def paused(
    database: Path,
) -> tuple[UUID, UUID]:
    """Pause an agent while its run of the two-step workflow runs; return the agent and run."""

    with api.open(database) as instance:
        agent = acting(instance)

        with pytest.raises(api.ConflictError):
            run(instance, agent, lambda: instance.agents.pause(agent.id))

        (stopped,) = instance.agents.paused_runs(agent.id).runs

    return agent.id, stopped.run_id


def kept(
    database: Path,
    run_id: UUID,
) -> bool:
    """Return whether the run finished and was kept, succeeded."""

    found = open_repositories(database).runs.get(run_id)

    assert found is not None

    return found.succeeded


def test_resuming_the_agent_resumes_its_paused_runs(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    agent_id, run_id = paused(database)

    status, out, _ = said(capsys, "agent", "resume", str(agent_id))

    assert status == 0
    assert out.startswith(
        f"Resumed agent {agent_id} at revision 3.\n"
        f"Resuming run {run_id}, paused for agent {agent_id}.\n"
    )
    assert kept(database, run_id)

    with api.open(database) as instance:
        assert instance.agents.paused_runs(agent_id).runs == ()


@pytest.mark.parametrize(("change", "said_as"), [("stop", "Stopped"), ("end", "Ended")])
def test_stopping_or_ending_the_agent_halts_its_paused_runs(
    database: Path,
    capsys: pytest.CaptureFixture[str],
    change: str,
    said_as: str,
) -> None:
    agent_id, run_id = paused(database)

    status, out, _ = said(capsys, "agent", change, str(agent_id))

    assert status == 1
    assert out.startswith(
        f"{said_as} agent {agent_id} at revision 3.\n"
        f"Resuming run {run_id}, paused for agent {agent_id}.\n"
    )
    assert not kept(database, run_id)
    assert open_repositories(database).run_journal.journaled_runs(TWO_STEP_WORKFLOW_ID) == (run_id,)


def test_an_agent_with_no_paused_runs_resumes_none(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(database) as instance:
        agent = instance.agents.create("Archivist")
        instance.agents.pause(agent.id)

    assert said(capsys, "agent", "resume", str(agent.id)) == (
        0,
        f"Resumed agent {agent.id} at revision 3.\n",
        "",
    )


def test_a_run_resumed_while_its_agent_is_paused_exits_as_a_temporary_failure(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    agent_id, run_id = paused(database)

    status, out, err = said(capsys, "run", "resume", str(run_id))

    assert (status, err) == (
        PAUSED_STATUS,
        f"Agent {agent_id} is paused, so run {run_id} stopped before its next step; "
        "resuming the agent resumes it.\n",
    )
    assert PAUSED_STATUS == 75
