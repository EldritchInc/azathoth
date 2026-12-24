"""Contract tests for pausing a whole tree of runs, children and all (ADR 0175).

A paused agent's child stops before its next layer as its root does. The
step that started it records no failure and is not retried: its run stops
too, and so on up to the root, which `paused_runs` names with how many of
its tree stopped with it. Resuming the root resumes its tree, each child
from its journal under its step attempt's key. An attempt that fails while
the agent is paused is left unfinished the same way.
"""

import json
from pathlib import Path
from uuid import UUID

import pytest

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from azathoth.revisions import AUTHOR_VARIABLE
from azathoth.workflows import (
    JournalAttemptFinished,
    JournalAttemptStarted,
    JournalRunPaused,
)
from tests.api.test_agent_runs import TWO_STEP_WORKFLOW_ID, acting
from tests.api.test_runs import (
    COUNT_STEP_ID,
    FAIL_IMPLEMENTATION_ID,
    FAIL_STEP_ID,
    FAIL_WORKFLOW_ID,
    stock,
)
from tests.cli.test_lineage_commands import PARENT_STEP_ID
from tests.examples.test_run_workflow_examples import (
    PARENT_WORKFLOW_ID,
    child_call,
    configure_child_walkthrough,
    runtime,
)
from tests.examples.test_word_count_benchmark_examples import run_cli
from tests.examples.test_word_count_messages_examples import WORKFLOW_ID as CHILD_WORKFLOW_ID

__all__ = ["runtime"]


@pytest.fixture
def tree(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    runtime: str,
) -> Path:
    """Import the child walkthrough, its parent's step naming the runtime; return the database."""

    configure_child_walkthrough(monkeypatch, tmp_path, capsys, runtime)
    run_cli(capsys, "workflow", "promote", str(CHILD_WORKFLOW_ID))
    monkeypatch.setenv(AUTHOR_VARIABLE, "Eris Discordia")

    return tmp_path / "azathoth.db"


def pausing_when(
    instance: api.Azathoth,
    agent_id: UUID,
    step_id: UUID,
) -> api.EventCallback:
    """Return a callback that pauses the agent as the step starts."""

    def paused(event: api.RunEvent) -> None:
        if isinstance(event, api.StepStarted) and event.step_id == step_id:
            instance.agents.pause(agent_id)

    return paused


def test_pausing_the_agent_while_a_child_runs_stops_the_whole_tree(
    tree: Path,
) -> None:
    with api.open(tree) as instance:
        agent = instance.agents.create("Archivist")

        with pytest.raises(api.ConflictError, match="is paused, so run"):
            instance.runs.run(
                PARENT_WORKFLOW_ID,
                input=api.RunInput(
                    payload=json.loads(child_call(CHILD_WORKFLOW_ID, "the old ones wait"))
                ),
                agent_id=agent.id,
                on_event=pausing_when(instance, agent.id, PARENT_STEP_ID),
            )

        (paused,) = instance.agents.paused_runs(agent.id).runs

    journal = open_repositories(tree).run_journal
    entries = journal.entries(paused.run_id)

    assert paused.workflow_id == PARENT_WORKFLOW_ID
    assert paused.paused_children == 1
    assert isinstance(entries[-1].event, JournalRunPaused)
    assert not any(isinstance(entry.event, JournalAttemptFinished) for entry in entries)
    assert open_repositories(tree).runs.runs_for_workflow(CHILD_WORKFLOW_ID) == ()


def test_resuming_the_root_once_the_agent_is_resumed_resumes_its_tree(
    tree: Path,
) -> None:
    with api.open(tree) as instance:
        agent = instance.agents.create("Archivist")

        with pytest.raises(api.ConflictError):
            instance.runs.run(
                PARENT_WORKFLOW_ID,
                input=api.RunInput(
                    payload=json.loads(child_call(CHILD_WORKFLOW_ID, "the old ones wait"))
                ),
                agent_id=agent.id,
                on_event=pausing_when(instance, agent.id, PARENT_STEP_ID),
            )

        (paused,) = instance.agents.paused_runs(agent.id).runs
        instance.agents.resume(agent.id)

        result = instance.runs.resume(paused.run_id)

        assert result.succeeded, result.error
        assert instance.agents.paused_runs(agent.id).runs == ()

    (child,) = open_repositories(tree).runs.runs_for_workflow(CHILD_WORKFLOW_ID)
    attempts = [
        entry.event.attempt.attempt_number
        for entry in open_repositories(tree).run_journal.entries(paused.run_id)
        if isinstance(entry.event, JournalAttemptFinished) and entry.event.step_id == PARENT_STEP_ID
    ]

    assert child.succeeded
    assert attempts == [1]


def test_an_attempt_that_fails_while_the_agent_is_paused_is_left_unfinished(
    instance: api.Azathoth,
    location: str,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")

    with pytest.raises(api.ConflictError, match="is paused, so run"):
        instance.runs.run(
            FAIL_WORKFLOW_ID,
            input=api.RunInput(payload="one two"),
            agent_id=agent.id,
            on_event=pausing_when(instance, agent.id, FAIL_STEP_ID),
        )

    (paused,) = instance.agents.paused_runs(agent.id).runs
    entries = open_repositories(location).run_journal.entries(paused.run_id)

    assert [type(entry.event) for entry in entries[1:]] == [JournalAttemptStarted, JournalRunPaused]

    instance.agents.resume(agent.id)
    result = instance.runs.resume(paused.run_id)

    assert result.error is not None
    assert (result.error.code, result.error.step_id) == ("workflow_execution_failed", FAIL_STEP_ID)
    assert (
        result.error.message
        == f"Tool implementation {FAIL_IMPLEMENTATION_ID} failed during execution."
    )


def test_an_invocation_its_paused_agent_stopped_stays_incomplete_and_resumes(
    instance: api.Azathoth,
    location: str,
) -> None:
    agent = acting(instance)
    instance.production.promote(TWO_STEP_WORKFLOW_ID)

    with pytest.raises(api.ConflictError, match="is paused, so run"):
        instance.runs.invoke(
            TWO_STEP_WORKFLOW_ID,
            input="one two",
            agent_id=agent.id,
            on_event=pausing_when(instance, agent.id, COUNT_STEP_ID),
        )

    (paused,) = instance.agents.paused_runs(agent.id).runs
    (invocation,) = open_repositories(location).invocations.invocations()

    assert paused.invocation_id == invocation.id
    assert paused.command == f"azathoth invocation resume {invocation.id}"
    assert open_repositories(location).invocations.result(invocation.id) is None

    instance.agents.resume(agent.id)
    outcome = instance.invocations.resume(invocation.id)

    assert outcome.status == "succeeded", outcome.error
