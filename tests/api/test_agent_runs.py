"""Contract tests for runs that check their agent before each step, through the service API.

A run of an active agent carries on. Pausing the agent stops a root run
before its next step, unfinished and journaled, and resuming the run once
the agent is resumed carries it on. Stopping or ending the agent halts the
run before its next step, as `agent_stopped` or `agent_ended` (ADR 0174).
"""

from collections.abc import Callable
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth import api
from azathoth.agents import Agent
from azathoth.persistence.repositories import open_repositories
from azathoth.workflows import JournalLayerCommitted, JournalRunPaused, RunJournalEntry
from tests.api.test_runs import COUNT_STEP_ID, stock, tool_step

TWO_STEP_WORKFLOW_ID = UUID("c1740000-0000-4000-8000-000000000101")

AGAIN_STEP_ID = UUID("c1740000-0000-4000-8000-000000000102")


def two_steps() -> dict[str, JsonValue]:
    """Return a workflow that counts the input's words, then counts them again."""

    again = tool_step(AGAIN_STEP_ID, "word_count")
    again["depends_on"] = [str(COUNT_STEP_ID)]
    again["outputs"] = [{"name": "again", "path": ["count"]}]

    return {
        "metadata": {
            "id": str(TWO_STEP_WORKFLOW_ID),
            "name": "count twice",
            "description": "Two tool steps, one after the other.",
            "version": "1.0.0",
        },
        "steps": [tool_step(COUNT_STEP_ID, "word_count"), again],
        "result": {"name": "again"},
    }


def acting(
    instance: api.Azathoth,
) -> Agent:
    """Stock the instance with the two-step workflow, and return an active agent."""

    stock(instance)
    instance.workflows.import_document(two_steps())

    return instance.agents.create("Archivist")


def changing(
    change: Callable[[], object],
) -> Callable[[api.RunEvent], None]:
    """Return a callback that makes a change once the run's first step has finished."""

    def changed(event: api.RunEvent) -> None:
        if isinstance(event, api.StepFinished) and event.step_id == COUNT_STEP_ID:
            change()

    return changed


def run(
    instance: api.Azathoth,
    agent: Agent,
    change: Callable[[], object] | None = None,
) -> api.RunResult:
    """Run the two-step workflow for the agent, changing it once the first step finishes."""

    return instance.runs.run(
        TWO_STEP_WORKFLOW_ID,
        input=api.RunInput(payload="one two"),
        agent_id=agent.id,
        on_event=None if change is None else changing(change),
    )


def journal(
    location: str,
) -> tuple[UUID, tuple[RunJournalEntry, ...]]:
    """Return the two-step workflow's one journaled run and its journal."""

    repositories = open_repositories(location)
    (run_id,) = repositories.run_journal.journaled_runs(TWO_STEP_WORKFLOW_ID)

    return run_id, repositories.run_journal.entries(run_id)


def test_a_run_of_an_active_agent_carries_on(
    instance: api.Azathoth,
) -> None:
    result = run(instance, acting(instance))

    assert result.succeeded
    assert result.result == 2


def test_pausing_the_agent_stops_its_run_before_the_next_step(
    instance: api.Azathoth,
    location: str,
) -> None:
    agent = acting(instance)

    with pytest.raises(api.ConflictError) as refused:
        run(instance, agent, lambda: instance.agents.pause(agent.id))

    run_id, entries = journal(location)
    paused = entries[-1].event

    assert str(refused.value) == (
        f"Agent {agent.id} is paused, so run {run_id} stopped before its next step; "
        "resuming the agent resumes it."
    )
    assert isinstance(paused, JournalRunPaused)
    assert paused.agent_id == agent.id
    assert open_repositories(location).runs.get(run_id) is None
    assert [
        step.step_id
        for entry in entries
        if isinstance(entry.event, JournalLayerCommitted)
        for step in entry.event.steps
    ] == [COUNT_STEP_ID]


def test_the_runs_a_pause_stopped_are_named_with_the_command_that_resumes_each(
    instance: api.Azathoth,
    location: str,
) -> None:
    agent = acting(instance)

    with pytest.raises(api.ConflictError):
        run(instance, agent, lambda: instance.agents.pause(agent.id))

    run_id, _ = journal(location)
    (paused,) = instance.agents.paused_runs(agent.id).runs

    assert (paused.run_id, paused.workflow_id) == (run_id, TWO_STEP_WORKFLOW_ID)
    assert paused.invocation_id is None
    assert paused.command == f"azathoth run resume {run_id}"
    assert instance.agents.paused_runs(instance.agents.create("Other").id).runs == ()


def test_a_paused_run_resumed_while_its_agent_is_paused_stops_again(
    instance: api.Azathoth,
) -> None:
    agent = acting(instance)

    with pytest.raises(api.ConflictError):
        run(instance, agent, lambda: instance.agents.pause(agent.id))

    (paused,) = instance.agents.paused_runs(agent.id).runs

    with pytest.raises(api.ConflictError, match="is paused, so run"):
        instance.runs.resume(paused.run_id)

    assert [found.run_id for found in instance.agents.paused_runs(agent.id).runs] == [paused.run_id]


def test_a_paused_run_resumed_once_its_agent_is_carries_on_where_it_stopped(
    instance: api.Azathoth,
) -> None:
    agent = acting(instance)

    with pytest.raises(api.ConflictError):
        run(instance, agent, lambda: instance.agents.pause(agent.id))

    (paused,) = instance.agents.paused_runs(agent.id).runs
    instance.agents.resume(agent.id)

    result = instance.runs.resume(paused.run_id)

    assert result.succeeded
    assert result.result == 2
    assert instance.agents.paused_runs(agent.id).runs == ()
    assert instance.runs.get(paused.run_id).agent_id == agent.id


@pytest.mark.parametrize(
    ("change", "code", "error"),
    [
        ("stop", "agent_stopped", "RunAgentStoppedError"),
        ("end", "agent_ended", "RunAgentEndedError"),
    ],
)
def test_stopping_or_ending_the_agent_halts_its_run_before_the_next_step(
    instance: api.Azathoth,
    change: str,
    code: str,
    error: str,
) -> None:
    agent = acting(instance)

    result = run(instance, agent, lambda: getattr(instance.agents, change)(agent.id))

    assert not result.succeeded
    assert result.error is not None
    assert (result.error.code, result.error.step_id) == (code, AGAIN_STEP_ID)
    assert result.error.exception_type == error
    assert result.error.message.startswith(f"Agent {agent.id} was ")
    assert result.error.message.endswith(", so the run stopped here.")

    detail = instance.runs.get(result.run_id)
    statuses = {step.step_id: step.status for step in detail.steps}

    assert statuses == {COUNT_STEP_ID: "executed", AGAIN_STEP_ID: "failed"}


def test_a_paused_run_of_an_agent_stopped_since_halts_once_resumed(
    instance: api.Azathoth,
) -> None:
    agent = acting(instance)

    with pytest.raises(api.ConflictError):
        run(instance, agent, lambda: instance.agents.pause(agent.id))

    (paused,) = instance.agents.paused_runs(agent.id).runs
    instance.agents.stop(agent.id)

    result = instance.runs.resume(paused.run_id)

    assert result.error is not None
    assert (result.error.code, result.error.step_id) == ("agent_stopped", AGAIN_STEP_ID)
    assert instance.agents.paused_runs(agent.id).runs == ()


def test_the_paused_runs_of_no_agent_are_not_found(
    instance: api.Azathoth,
) -> None:
    missing = UUID("c1740000-0000-4000-8000-0000000001ff")

    with pytest.raises(api.NotFoundError, match=f"No agent has ID {missing}."):
        instance.agents.paused_runs(missing)
