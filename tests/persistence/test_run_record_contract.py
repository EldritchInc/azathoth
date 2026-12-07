"""What a recorded run must say, however it is stored (ADR 0160).

These tests pin what every reader of a run relies on: a run read back from
the database equals the run that was recorded, its journal reads back as it
was written, an interrupted run resumes to the record it would have made,
and each step's record holds the context it was given and the events it
produced. They pass before and after runs are stored once.

The run they record is ordinary but complete: three layers, a step that
fails once and is retried, a step that reports a confidence, inputs bound
from another step's output and from a constant, a step skipped by its
condition, a failure the workflow tolerates, and lineage in the initial
context.
"""

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.context import (
    Context,
    ContextEvent,
    LineageRun,
    LineageStep,
    StepLineage,
    child_lineage,
    create_lineage_event,
    lineage_of,
)
from azathoth.execution import ExecutionResult, StrategyExecutor
from azathoth.persistence import Database, PostgresDatabase, SQLiteDatabase
from azathoth.persistence.repositories import SCHEMA_TABLES
from azathoth.strategies import Strategy, StrategyMetadata, StrategyOutcome
from azathoth.workflows import (
    RunJournalEntry,
    RunJournalRepository,
    SqlRunJournalRepository,
    SqlWorkflowRunRepository,
    WorkflowCandidate,
    WorkflowCandidateStep,
    WorkflowCondition,
    WorkflowConditionOperator,
    WorkflowConstantValue,
    WorkflowFailurePolicy,
    WorkflowInputBinding,
    WorkflowMetadata,
    WorkflowRetryPolicy,
    WorkflowRun,
    WorkflowRunner,
    WorkflowStepRun,
    WorkflowStepStatus,
    WorkflowValueBinding,
    WorkflowValueReference,
)
from tests.persistence.conftest import BACKENDS

WORKFLOW_ID = UUID("c1600000-0000-4000-8000-000000000001")

GATHER = UUID("c1600000-0000-4000-8000-000000000011")
FLAKY = UUID("c1600000-0000-4000-8000-000000000012")
SUMMARIZE = UUID("c1600000-0000-4000-8000-000000000013")
NEVER = UUID("c1600000-0000-4000-8000-000000000014")
BROKEN = UUID("c1600000-0000-4000-8000-000000000015")
FINISH = UUID("c1600000-0000-4000-8000-000000000016")

EXECUTED_AT = datetime(2026, 12, 6, 12, tzinfo=UTC)

BOUND_EVENT_TYPE = "workflow.input.bound"

PARENT_STEP = StepLineage(
    step=LineageStep(
        workflow_id=UUID("c1600000-0000-4000-8000-000000000101"),
        run_id=UUID("c1600000-0000-4000-8000-000000000102"),
        step_id=UUID("c1600000-0000-4000-8000-000000000103"),
        attempt=1,
    ),
    depth=0,
    root=LineageRun(
        workflow_id=UUID("c1600000-0000-4000-8000-000000000101"),
        run_id=UUID("c1600000-0000-4000-8000-000000000102"),
    ),
)

INITIAL_CONTEXT = Context(
    events=(
        create_lineage_event(
            child_lineage(PARENT_STEP, workflow_id=WORKFLOW_ID),
            occurred_at=EXECUTED_AT,
        ),
        ContextEvent(
            event_type="workflow.input.received",
            payload={"input": "the old ones wait"},
            producer="workflow-invocation",
            occurred_at=EXECUTED_AT,
        ),
    )
)


class Named:
    """A strategy known by its name; the executor decides what it does."""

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


def produced(
    name: str,
    *payloads: dict[str, JsonValue],
) -> tuple[ContextEvent, ...]:
    """Return the events a step adds, one per payload."""

    return tuple(
        ContextEvent(
            event_type=f"{name.lower()}.done",
            payload=payload,
            producer=name,
            occurred_at=EXECUTED_AT,
        )
        for payload in payloads
    )


class ContractExecutor(StrategyExecutor):
    """Run each step as its name says: produce events, fail once, or always fail."""

    def __init__(self) -> None:
        self.calls: dict[str, int] = {}

    async def execute(
        self,
        strategy: Strategy,
        context: Context,
    ) -> ExecutionResult:
        """Answer one step."""

        name = strategy.metadata.name
        self.calls[name] = self.calls.get(name, 0) + 1
        bound = sorted(
            str(event.payload.get("name"))
            for event in context.events
            if event.event_type == BOUND_EVENT_TYPE
        )

        if name == "Broken":
            raise RuntimeError("Broken always fails.")

        if name == "Flaky" and self.calls[name] == 1:
            raise RuntimeError("Flaky fails once.")

        outputs: dict[str, tuple[JsonValue, tuple[ContextEvent, ...]]] = {
            "Gather": (
                {"text": "the old ones wait", "count": 4},
                produced(name, {"count": 4}, {"read": True}),
            ),
            "Flaky": (
                {"category": "omen", "confidence": 0.75},
                produced(name, {"category": "omen"}),
            ),
            "Summarize": ({"summary": "four words"}, produced(name, {"saw": list(bound)})),
            "Never": ({"never": True}, produced(name, {})),
            "Finish": ({"done": True}, produced(name, {"saw": list(bound)})),
        }
        output, events = outputs[name]
        final = context

        for event in events:
            final = final.append(event)

        return ExecutionResult(
            strategy_id=strategy.metadata.id,
            strategy_name=name,
            strategy_version=strategy.metadata.version,
            output=output,
            initial_context=context,
            final_context=final,
            started_at=EXECUTED_AT,
            completed_at=EXECUTED_AT,
        )


def workflow() -> WorkflowCandidate:
    """Return the contract's workflow: three layers of every kind of step."""

    return WorkflowCandidate(
        metadata=WorkflowMetadata(
            id=WORKFLOW_ID,
            name="Contract",
            description="Record every kind of step.",
            version="1.0.0",
        ),
        steps=(
            WorkflowCandidateStep(
                id=GATHER,
                strategy=Named("Gather"),
                outputs=(
                    WorkflowValueBinding(name="text", path=("text",)),
                    WorkflowValueBinding(name="count", path=("count",)),
                ),
            ),
            WorkflowCandidateStep(
                id=FLAKY,
                strategy=Named("Flaky"),
                outputs=(
                    WorkflowValueBinding(name="category", path=("category",)),
                    WorkflowValueBinding(name="confidence", path=("confidence",)),
                ),
                retry_policy=WorkflowRetryPolicy(max_attempts=2),
                confidence="confidence",
            ),
            WorkflowCandidateStep(
                id=SUMMARIZE,
                strategy=Named("Summarize"),
                depends_on=(GATHER,),
                inputs=(
                    WorkflowInputBinding(
                        name="text",
                        source=WorkflowValueReference(producer_step_id=GATHER, name="text"),
                    ),
                    WorkflowInputBinding(
                        name="style",
                        source=WorkflowConstantValue(value={"style": "short"}),
                    ),
                ),
                outputs=(WorkflowValueBinding(name="summary", path=("summary",)),),
            ),
            WorkflowCandidateStep(
                id=NEVER,
                strategy=Named("Never"),
                depends_on=(FLAKY,),
                conditions=(
                    WorkflowCondition(
                        source=WorkflowValueReference(producer_step_id=FLAKY, name="confidence"),
                        operator=WorkflowConditionOperator.GREATER_THAN,
                        expected=0.9,
                    ),
                ),
            ),
            WorkflowCandidateStep(
                id=BROKEN,
                strategy=Named("Broken"),
                depends_on=(GATHER,),
                failure_policy=WorkflowFailurePolicy.CONTINUE,
            ),
            WorkflowCandidateStep(
                id=FINISH,
                strategy=Named("Finish"),
                depends_on=(SUMMARIZE,),
                inputs=(
                    WorkflowInputBinding(
                        name="summary",
                        source=WorkflowValueReference(producer_step_id=SUMMARIZE, name="summary"),
                    ),
                ),
                outputs=(WorkflowValueBinding(name="done", path=("done",)),),
            ),
        ),
    )


@dataclass(frozen=True)
class Stores:
    """The repositories a run is recorded in: its finished record and its journal."""

    runs: SqlWorkflowRunRepository
    run_journal: SqlRunJournalRepository


def stores_on(
    database: Database,
) -> Stores:
    """Return the run repositories of a database, its schema in place."""

    database.initialize(SCHEMA_TABLES)

    return Stores(
        runs=SqlWorkflowRunRepository(database),
        run_journal=SqlRunJournalRepository(database),
    )


def record(
    stores: Stores,
    *,
    journal: RunJournalRepository | None = None,
) -> WorkflowRun:
    """Run the contract's workflow, journaling it, and save the finished run.

    It holds no lease, so another runner may resume it at once, as one whose
    process died and whose lease lapsed.
    """

    run = asyncio.run(
        WorkflowRunner(
            executor=ContractExecutor(),
            journal=journal if journal is not None else stores.run_journal,
        ).run_recording_failures(workflow(), INITIAL_CONTEXT)
    )

    stores.runs.save(run)

    return run


@pytest.fixture(params=BACKENDS)
def reopen(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[Callable[[], Stores]]:
    """Return a way to open a fresh database of each kind in turn, again and again.

    Each opening is a new connection to the same database, as another
    process makes. PostgreSQL is used when a server is named.
    """

    opened: list[Database] = []

    if request.param == "sqlite":
        path = tmp_path / "azathoth.db"

        def connect() -> Database:
            return SQLiteDatabase(path)
    else:
        url: str = request.getfixturevalue("postgres_url")

        def connect() -> Database:
            return PostgresDatabase(url)

    def open_stores() -> Stores:
        database = connect()
        opened.append(database)

        return stores_on(database)

    try:
        yield open_stores
    finally:
        for database in opened:
            database.close()


@pytest.fixture
def stores(
    reopen: Callable[[], Stores],
) -> Stores:
    """Return the run repositories of a fresh database."""

    return reopen()


@pytest.fixture
def recorded(
    stores: Stores,
) -> WorkflowRun:
    """Return the contract's run, recorded in the fresh database."""

    return record(stores)


def step_of(
    run: WorkflowRun,
    step_id: UUID,
) -> WorkflowStepRun:
    """Return one step's record."""

    (step,) = (each for each in run.steps if each.step_id == step_id)

    return step


# The run the contract records


def test_the_contract_run_holds_every_kind_of_step(
    recorded: WorkflowRun,
) -> None:
    statuses = {step.step_id: step.status for step in recorded.steps}

    assert statuses == {
        GATHER: WorkflowStepStatus.EXECUTED,
        FLAKY: WorkflowStepStatus.EXECUTED,
        SUMMARIZE: WorkflowStepStatus.EXECUTED,
        NEVER: WorkflowStepStatus.SKIPPED,
        BROKEN: WorkflowStepStatus.FAILED,
        FINISH: WorkflowStepStatus.EXECUTED,
    }
    assert [attempt.succeeded for attempt in step_of(recorded, FLAKY).attempts] == [False, True]
    assert step_of(recorded, FLAKY).confidence == 0.75
    assert {step.layer_index for step in recorded.steps} == {0, 1, 2}
    assert recorded.succeeded


# Reading a run back


def test_a_run_reads_back_exactly_as_it_was_recorded(
    stores: Stores,
    recorded: WorkflowRun,
) -> None:
    assert stores.runs.get(recorded.id) == recorded
    assert stores.runs.runs_for_workflow(WORKFLOW_ID) == (recorded,)


def test_a_run_reads_back_the_same_from_a_new_connection(
    reopen: Callable[[], Stores],
    recorded: WorkflowRun,
) -> None:
    assert reopen().runs.get(recorded.id) == recorded


def test_what_readers_take_from_a_run_reads_back_unchanged(
    stores: Stores,
    recorded: WorkflowRun,
) -> None:
    loaded = stores.runs.get(recorded.id)

    assert loaded is not None
    assert lineage_of(loaded.initial_context) == child_lineage(PARENT_STEP, workflow_id=WORKFLOW_ID)
    assert loaded.values == recorded.values
    assert loaded.statistics == recorded.statistics
    assert [step.execution.output if step.execution else None for step in loaded.steps] == [
        step.execution.output if step.execution else None for step in recorded.steps
    ]


# What each step's record holds


def leading(
    events: tuple[ContextEvent, ...],
) -> tuple[ContextEvent, ...]:
    """Return a step's given events before the inputs bound for it."""

    count = len(events)

    while count > 0 and events[count - 1].event_type == BOUND_EVENT_TYPE:
        count -= 1

    return events[:count]


def executions(
    run: WorkflowRun,
) -> list[tuple[int, UUID, ExecutionResult]]:
    """Return every execution a run records, final and attempted, with its layer and step."""

    found: list[tuple[int, UUID, ExecutionResult]] = []

    for step in run.steps:
        if step.execution is not None:
            found.append((step.layer_index, step.step_id, step.execution))

        for attempt in step.attempts:
            if attempt.execution is not None:
                found.append((step.layer_index, step.step_id, attempt.execution))

    return found


def test_a_step_is_given_the_runs_context_at_its_layer_and_the_inputs_bound_for_it(
    recorded: WorkflowRun,
) -> None:
    given_by_layer: dict[int, set[int]] = {}

    for layer, _, execution in executions(recorded):
        events = execution.initial_context.events
        shared = leading(events)

        assert shared == recorded.final_context.events[: len(shared)]
        assert all(
            event.event_type == BOUND_EVENT_TYPE and event.producer == "workflow-runner"
            for event in events[len(shared) :]
        )
        given_by_layer.setdefault(layer, set()).add(len(shared))

    assert all(len(lengths) == 1 for lengths in given_by_layer.values())

    lengths = [given_by_layer[layer].pop() for layer in sorted(given_by_layer)]

    assert lengths == sorted(lengths)
    assert lengths[0] == len(INITIAL_CONTEXT.events)


def test_a_step_is_given_its_bound_inputs_by_name(
    recorded: WorkflowRun,
) -> None:
    summarize = step_of(recorded, SUMMARIZE).execution
    finish = step_of(recorded, FINISH).execution

    assert summarize is not None
    assert finish is not None
    assert summarize.output == {"summary": "four words"}
    assert summarize.final_context.events[-1].payload == {"saw": ["style", "text"]}
    assert finish.final_context.events[-1].payload == {"saw": ["summary"]}


def test_a_steps_final_context_is_what_it_was_given_and_what_it_produced(
    recorded: WorkflowRun,
) -> None:
    for _, _, execution in executions(recorded):
        given = execution.initial_context.events

        assert execution.final_context.events[: len(given)] == given


def test_the_runs_context_is_its_start_and_every_steps_events_in_step_order(
    recorded: WorkflowRun,
) -> None:
    expected = list(recorded.initial_context.events)

    for step in recorded.steps:
        if step.execution is None:
            continue

        given = len(step.execution.initial_context.events)

        for event in step.execution.final_context.events[given:]:
            expected.append(
                event
                if step.confidence is None
                else event.model_copy(update={"confidence": step.confidence})
            )

    assert list(recorded.final_context.events) == expected


# The journal


class Kept:
    """A journal that keeps a copy of every entry it is given, then records it."""

    def __init__(
        self,
        journal: RunJournalRepository,
        *,
        crash_before: Callable[[RunJournalEntry], bool] | None = None,
    ) -> None:
        self.journal = journal
        self.written: list[RunJournalEntry] = []
        self._crash_before = crash_before

    def append(
        self,
        entry: RunJournalEntry,
    ) -> None:
        if self._crash_before is not None and self._crash_before(entry):
            self._crash_before = None
            raise Crash()

        self.written.append(entry)
        self.journal.append(entry)

    def __getattr__(
        self,
        name: str,
    ) -> object:
        return getattr(self.journal, name)


class Crash(BaseException):
    """The process dying: nothing after it runs, and nothing catches it."""


def test_a_journal_reads_back_exactly_as_it_was_written(
    stores: Stores,
) -> None:
    kept = Kept(stores.run_journal)
    run = record(stores, journal=kept)  # type: ignore[arg-type]

    assert stores.run_journal.entries(run.id) == tuple(kept.written)
    assert [entry.event.type for entry in kept.written][0] == "run.started"
    assert [entry.event.type for entry in kept.written][-1] == "run.finished"


def comparable(
    run: WorkflowRun,
) -> list[object]:
    """Return what two records of the same work agree on, whatever their IDs and times."""

    def event(each: ContextEvent) -> tuple[object, ...]:
        return (each.event_type, each.payload, each.producer, each.confidence)

    return [
        [event(each) for each in run.initial_context.events],
        [event(each) for each in run.final_context.events],
        [
            (
                step.step_id,
                step.layer_index,
                step.status,
                step.confidence,
                [value.model_dump(mode="json") for value in step.values],
                [(attempt.attempt_number, attempt.succeeded) for attempt in step.attempts],
                None if step.execution is None else step.execution.output,
                None
                if step.execution is None
                else [event(each) for each in step.execution.final_context.events],
            )
            for step in run.steps
        ],
        run.halted,
    ]


@pytest.mark.parametrize("layers_committed", [0, 1, 2])
def test_an_interrupted_run_resumes_to_the_record_an_uninterrupted_run_makes(
    reopen: Callable[[], Stores],
    layers_committed: int,
) -> None:
    uninterrupted = record(reopen())
    stores = reopen()
    seen = {"layers": 0}

    def before_layer(entry: RunJournalEntry) -> bool:
        if entry.event.type != "layer.committed":
            return False

        seen["layers"] += 1

        return seen["layers"] > layers_committed

    kept = Kept(stores.run_journal, crash_before=before_layer)

    with pytest.raises(Crash):
        record(stores, journal=kept)  # type: ignore[arg-type]

    run_id = kept.written[0].run_id

    resumed = asyncio.run(
        WorkflowRunner(
            executor=ContractExecutor(),
            journal=reopen().run_journal,
        ).resume(workflow(), run_id=run_id)
    )

    stores.runs.save(resumed)

    assert resumed.id == run_id
    assert comparable(resumed) == comparable(uninterrupted)
    assert reopen().runs.get(run_id) == resumed
