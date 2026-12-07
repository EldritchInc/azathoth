"""Tests that a run is stored with its context once (ADR 0160).

Every context a run records but its log is stored as the prefix of the log it
begins with and the events after it. A run's record then grows with its
steps, not with their square, and reads back as it was recorded. Runs stored
before 1.8, every context written out whole, read back as they always did.
"""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.context import Context, ContextEvent
from azathoth.execution import ExecutionResult, StrategyExecutor
from azathoth.persistence import SQLiteDatabase
from azathoth.strategies import Strategy, StrategyMetadata, StrategyOutcome
from azathoth.workflows import (
    RunJournalRepository,
    SqlWorkflowRunRepository,
    WorkflowCandidate,
    WorkflowCandidateStep,
    WorkflowInputBinding,
    WorkflowMetadata,
    WorkflowRun,
    WorkflowRunner,
    WorkflowValueBinding,
    WorkflowValueReference,
)
from azathoth.workflows.run_storage import (
    LOG_PREFIX_KEY,
    read_context,
    read_run,
    store_run,
    stored_context,
)

WORKFLOW_ID = UUID("c1600000-0000-4000-8000-000000000201")

EXECUTED_AT = datetime(2026, 12, 6, 12, tzinfo=UTC)

TEXT = "the old ones wait and dream " * 10

INITIAL_CONTEXT = Context(
    events=(
        ContextEvent(
            event_type="workflow.input.received",
            payload={"input": TEXT},
            producer="workflow-invocation",
            occurred_at=EXECUTED_AT,
        ),
    )
)


class Named:
    """A strategy known by its name."""

    def __init__(
        self,
        name: str,
    ) -> None:
        self._metadata = StrategyMetadata(
            id=UUID(int=sum(name.encode())),
            name=name,
            description=f"Do {name}.",
            version="1.0.0",
        )

    @property
    def metadata(self) -> StrategyMetadata:
        """Return the strategy's metadata."""

        return self._metadata

    async def run(
        self,
        context: Context,
    ) -> StrategyOutcome:
        """Return its name; the executor never calls it."""

        return StrategyOutcome(output=self.metadata.name)


class Writer(StrategyExecutor):
    """Each step writes one event as long as the input, and outputs a word."""

    async def execute(
        self,
        strategy: Strategy,
        context: Context,
    ) -> ExecutionResult:
        """Write one event."""

        return ExecutionResult(
            strategy_id=strategy.metadata.id,
            strategy_name=strategy.metadata.name,
            strategy_version=strategy.metadata.version,
            output={"word": strategy.metadata.name},
            initial_context=context,
            final_context=context.append(
                ContextEvent(
                    event_type="step.wrote",
                    payload={"text": TEXT},
                    producer=strategy.metadata.name,
                    occurred_at=EXECUTED_AT,
                )
            ),
            started_at=EXECUTED_AT,
            completed_at=EXECUTED_AT,
        )


def chain_workflow(
    length: int,
) -> WorkflowCandidate:
    """Return a chain of steps, each depending on the one before and bound to its word."""

    steps: list[WorkflowCandidateStep] = []

    for index in range(length):
        step_id = UUID(int=index + 1)
        before = UUID(int=index) if index else None

        steps.append(
            WorkflowCandidateStep(
                id=step_id,
                strategy=Named(f"Step {index}"),
                depends_on=() if before is None else (before,),
                inputs=()
                if before is None
                else (
                    WorkflowInputBinding(
                        name="word",
                        source=WorkflowValueReference(producer_step_id=before, name="word"),
                    ),
                ),
                outputs=(WorkflowValueBinding(name="word", path=("word",)),),
            )
        )

    return WorkflowCandidate(
        metadata=WorkflowMetadata(
            id=WORKFLOW_ID,
            name="Chain",
            description="A chain of steps.",
            version="1.0.0",
        ),
        steps=tuple(steps),
    )


def chain(
    length: int,
    journal: RunJournalRepository | None = None,
) -> WorkflowRun:
    """Run a chain of steps, journaling it when given a journal."""

    return asyncio.run(
        WorkflowRunner(executor=Writer(), journal=journal).run_recording_failures(
            chain_workflow(length),
            INITIAL_CONTEXT,
        )
    )


def test_a_stored_run_reads_back_as_it_was_recorded() -> None:
    run = chain(5)

    assert read_run(store_run(run)) == run


def test_a_runs_record_grows_with_its_steps_not_their_square() -> None:
    short = len(store_run(chain(10)))
    long = len(store_run(chain(40)))
    whole = len(chain(40).model_dump_json())

    #
    # Four times the steps: about four times the record, where written whole
    # it is many times more.
    #
    assert long < short * 5
    assert long * 5 < whole


def test_the_logs_events_are_stored_once() -> None:
    run = chain(8)
    stored = store_run(run)

    assert stored.count(str(INITIAL_CONTEXT.events[0].id)) == 1


def test_each_step_begins_with_the_log_as_its_layer_began() -> None:
    run = chain(4)
    stored = json.loads(store_run(run))

    prefixes = [step["execution"]["initial_context"][LOG_PREFIX_KEY] for step in stored["steps"]]
    given = [
        [event["event_type"] for event in step["execution"]["initial_context"]["events"]]
        for step in stored["steps"]
    ]

    assert prefixes == [1, 2, 3, 4]
    assert given == [
        [],
        ["workflow.input.bound"],
        ["workflow.input.bound"],
        ["workflow.input.bound"],
    ]
    assert stored["initial_context"] == {LOG_PREFIX_KEY: 1, "events": []}
    assert LOG_PREFIX_KEY not in stored["final_context"]


def test_a_context_that_shares_nothing_with_the_log_is_stored_whole() -> None:
    log: list[JsonValue] = [{"event_type": "a"}, {"event_type": "b"}]
    other: list[JsonValue] = [{"event_type": "c"}, {"event_type": "a"}]

    stored = stored_context({"events": other}, log)

    assert stored == {LOG_PREFIX_KEY: 0, "events": other}
    assert read_context(stored, log) == {"events": other}


def test_a_context_stored_whole_reads_as_written() -> None:
    log: list[JsonValue] = [{"event_type": "a"}]
    written: list[JsonValue] = [{"event_type": "a"}, {"event_type": "b"}]

    assert read_context({"events": written}, log) == {"events": written}


@pytest.mark.parametrize("prefix", [3, -1, True, "1"])
def test_a_stored_prefix_beyond_the_log_cannot_be_read(
    prefix: JsonValue,
) -> None:
    with pytest.raises(ValueError) as raised:
        read_context({LOG_PREFIX_KEY: prefix, "events": []}, [{"event_type": "a"}])

    assert str(raised.value) == f"A stored context names a log prefix of {prefix!r} events."


def test_a_run_stored_before_1_8_reads_back_as_it_was_recorded(
    tmp_path: Path,
) -> None:
    run = chain(3)
    database = SQLiteDatabase(tmp_path / "azathoth.db")

    try:
        repository = SqlWorkflowRunRepository(database)

        with database.transaction() as session:
            session.execute(
                "INSERT INTO workflow_runs (run_id, workflow_id, payload) VALUES (?, ?, ?)",
                (str(run.id), str(WORKFLOW_ID), run.model_dump_json()),
            )

        assert repository.get(run.id) == run
        assert repository.runs_for_workflow(WORKFLOW_ID) == (run,)
    finally:
        database.close()


def test_the_repository_stores_runs_once(
    tmp_path: Path,
) -> None:
    run = chain(6)
    database = SQLiteDatabase(tmp_path / "azathoth.db")

    try:
        repository = SqlWorkflowRunRepository(database)
        repository.save(run)

        with database.transaction() as session:
            row = session.fetchone("SELECT payload FROM workflow_runs")

        assert row is not None
        assert row[0] == store_run(run)
        assert repository.get(run.id) == run
    finally:
        database.close()
