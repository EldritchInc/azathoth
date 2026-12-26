"""Tests for `azathoth agent run`, the looping job that keeps an agent working (ADR 0175).

It invokes the agent's loop workflow for it again and again, waiting
between invocations, until the agent is stopped or ended or it has made
as many as it was told. It invokes nothing while the agent is paused, and
backs off after failures.
"""

from collections.abc import Callable
from pathlib import Path
from uuid import UUID

import pytest

from azathoth import api
from azathoth.cli import agent_loop
from azathoth.cli.agent_loop import MAX_BACKOFF_SECONDS, backoff
from azathoth.persistence.repositories import open_repositories
from tests.api.test_agent_launch import stocked
from tests.api.test_agent_runs import TWO_STEP_WORKFLOW_ID
from tests.cli.test_agent_commands import database, said

__all__ = ["database"]

AGENT = UUID("c1750000-0000-4000-8000-000000000701")

MISSING = UUID("c1750000-0000-4000-8000-0000000007ff")


def looping(
    database: Path,
    *,
    promoted: bool = True,
    loop: bool = True,
) -> None:
    """Stock the two-step workflow, and create an agent looping on it unless told not to."""

    with api.open(database) as instance:
        stocked(instance, promoted=promoted)
        instance.agents.create(
            "Archivist", agent_id=AGENT, loop_workflow_id=TWO_STEP_WORKFLOW_ID if loop else None
        )


def waits(
    monkeypatch: pytest.MonkeyPatch,
    database: Path,
    then: Callable[[api.Azathoth, int], object] | None = None,
) -> list[float]:
    """Make the loop's waits instant, recording each, and do `then` at each wait."""

    waited: list[float] = []

    def wait(seconds: float) -> None:
        waited.append(seconds)

        if then is not None:
            with api.open(database) as instance:
                then(instance, len(waited))

    monkeypatch.setattr(agent_loop, "sleep", wait)

    return waited


def run(
    capsys: pytest.CaptureFixture[str],
    *arguments: str,
) -> tuple[int, str, str]:
    """Run `agent run` for the agent, with what else is given."""

    return said(
        capsys, "agent", "run", str(AGENT), "--every", "5", "--input", '"one two"', *arguments
    )


def kept(
    database: Path,
) -> int:
    """Return how many runs of the loop workflow were kept acting for the agent."""

    with api.open(database) as instance:
        return sum(
            instance.runs.get(found.id).agent_id == AGENT
            for found in open_repositories(database).runs.runs_for_workflow(TWO_STEP_WORKFLOW_ID)
        )


def test_backoff_doubles_after_each_failure_up_to_an_hour() -> None:
    assert [backoff(60.0, failures) for failures in range(4)] == [60.0, 120.0, 240.0, 480.0]
    assert backoff(60.0, 20) == MAX_BACKOFF_SECONDS
    assert backoff(7200.0, 3) == 7200.0


def test_the_loop_invokes_the_workflow_for_the_agent_as_often_as_told(
    database: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looping(database)
    waited = waits(monkeypatch, database)

    status, out, err = run(capsys, "--times", "2")
    lines = out.splitlines()

    assert status == 0, err
    assert [line.split(", invocation ")[0] for line in lines] == [
        f"Run 1 of agent {AGENT}: succeeded",
        f"Run 2 of agent {AGENT}: succeeded",
    ]
    assert waited == [5.0]
    assert kept(database) == 2


def test_the_loop_ends_once_the_agent_is_stopped(
    database: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looping(database)
    waits(monkeypatch, database, lambda instance, _: instance.agents.stop(AGENT))

    status, out, _ = run(capsys)

    assert status == 0
    assert out.splitlines()[-1] == f"Agent {AGENT} is stopped, so its loop ends."
    assert kept(database) == 1


def test_the_loop_waits_while_the_agent_is_paused(
    database: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looping(database)

    with api.open(database) as instance:
        instance.agents.pause(AGENT)

    def resumed_at_the_third(instance: api.Azathoth, waited: int) -> None:
        if waited == 3:
            instance.agents.resume(AGENT)

    waited = waits(monkeypatch, database, resumed_at_the_third)

    status, out, err = run(capsys, "--times", "1")

    assert status == 0, err
    assert out.splitlines()[0] == f"Agent {AGENT} is paused; its loop waits until it is resumed."
    assert out.splitlines()[1].startswith(f"Run 1 of agent {AGENT}: succeeded")
    assert waited == [5.0, 5.0, 5.0]
    assert kept(database) == 1


def test_failures_back_the_loop_off(
    database: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looping(database, promoted=False)
    waited = waits(monkeypatch, database)

    status, out, _ = run(capsys, "--times", "3")

    assert status == 1
    assert len(out.splitlines()) == 3
    assert waited == [10.0, 20.0]


@pytest.mark.parametrize("change", ["stop", "end"])
def test_a_stopped_or_ended_agents_loop_ends_at_once(
    database: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    looping(database)

    with api.open(database) as instance:
        getattr(instance.agents, change)(AGENT)

    waited = waits(monkeypatch, database)
    ended = "stopped" if change == "stop" else "ended"

    assert run(capsys) == (0, f"Agent {AGENT} is {ended}, so its loop ends.\n", "")
    assert waited == []
    assert kept(database) == 0


def test_an_agent_that_loops_on_nothing_is_refused(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    looping(database, loop=False)

    assert run(capsys) == (
        1,
        "",
        f"Agent {AGENT} names no workflow to loop on; name one with "
        f"`azathoth agent loop {AGENT} --workflow <WORKFLOW_ID>`.\n",
    )


@pytest.mark.usefixtures("database")
def test_no_agent_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "agent", "run", str(MISSING)) == (1, "", f"No agent has ID {MISSING}.\n")


@pytest.mark.parametrize("every", ["0", "-1", "soon", "inf"])
def test_an_interval_that_is_not_a_positive_number_is_refused(
    every: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as refused:
        said(capsys, "agent", "run", str(MISSING), f"--every={every}")

    assert refused.value.code == 2
    assert "argument --every: " in capsys.readouterr().err
