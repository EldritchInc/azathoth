"""Tests that pruning removes only the runs nothing still needs (ADR 0160).

A run that finished before the cutoff is removed with everything kept for
it alone: its journal, its lease, its place among its parent's children,
its judges' evaluations and its replay answers. A run is kept when
production, a benchmark's execution, an experiment, a benchmark case, a
person's feedback or replay names it, and a run is removed or kept with the
runs it started and the run that started it, so no tree is left in part. A
tree removed takes its slice of the mutable context with it (ADR 0176).
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    ContextWriter,
    SqlContextRepository,
    run_agent_slice,
    run_slice,
)
from azathoth.persistence import Database, Parameter, SQLiteDatabase
from azathoth.persistence.repositories import SCHEMA_TABLES
from azathoth.workflows import (
    InMemoryRunJournalRepository,
    SqlRunJournalRepository,
    SqlWorkflowRunRepository,
    WorkflowRun,
)
from azathoth.workflows.run_pruning import (
    REMOVED_WITH_A_TREE,
    PruningPlan,
    plan_pruning,
    prune,
)
from tests.persistence.conftest import BACKENDS
from tests.workflows.test_run_storage import chain

CUTOFF = datetime(2026, 11, 15, tzinfo=UTC)


@pytest.fixture(params=BACKENDS)
def database(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[Database]:
    """Return an empty database of each kind in turn, its schema in place."""

    database: Database = (
        SQLiteDatabase(tmp_path / "azathoth.db")
        if request.param == "sqlite"
        else request.getfixturevalue("postgres_database")
    )

    database.initialize(SCHEMA_TABLES)

    yield database


def finished(
    database: Database,
    day: int,
) -> WorkflowRun:
    """Save, with its journal, a run that finished on a day of November 2026."""

    journal = InMemoryRunJournalRepository()
    at = datetime(2026, 11, day, 12, tzinfo=UTC)
    run = chain(1, journal).model_copy(update={"started_at": at, "completed_at": at})

    SqlWorkflowRunRepository(database).save(run)

    stored = SqlRunJournalRepository(database)

    for entry in journal.entries(run.id):
        stored.append(entry)

    return run


def journaled_only(
    database: Database,
) -> UUID:
    """Journal a run that never saved its record, as one that stopped part way."""

    journal = InMemoryRunJournalRepository()
    run = chain(1, journal)
    stored = SqlRunJournalRepository(database)

    for entry in journal.entries(run.id):
        stored.append(entry)

    return run.id


def insert(
    database: Database,
    table: str,
    row: dict[str, Parameter | UUID],
) -> None:
    """Insert one row as the repository that owns the table would."""

    columns = ", ".join(row)
    places = ", ".join("?" for _ in row)

    with database.transaction() as session:
        session.execute(
            f"INSERT INTO {table} ({columns}) VALUES ({places})",
            tuple(str(value) if isinstance(value, UUID) else value for value in row.values()),
        )


def started(
    database: Database,
    parent: UUID,
    child: UUID,
    root: UUID,
) -> None:
    """Record that a step of one run started another."""

    insert(
        database,
        "run_children",
        {
            "child_run_id": child,
            "child_workflow_id": uuid4(),
            "parent_run_id": parent,
            "parent_step_id": uuid4(),
            "parent_attempt": 1,
            "root_run_id": root,
            "depth": 1,
            "recorded_at": CUTOFF.isoformat(),
        },
    )


def answered(
    database: Database,
    run_id: UUID,
    *,
    key: str = "k" * 64,
    rank: int = 0,
) -> None:
    """Record a replay answer a run gave."""

    insert(
        database,
        "replay_answers",
        {
            "replay_key": key,
            "step_digest": "d" * 64,
            "run_id": run_id,
            "step_id": uuid4(),
            "source": "production",
            "sensitivity_rank": rank,
            "payload": "{}",
        },
    )


def count(
    database: Database,
    table: str,
    column: str,
    run_id: UUID,
) -> int:
    """Return how many rows of a table name a run."""

    with database.transaction() as session:
        row = session.fetchone(f"SELECT COUNT(*) FROM {table} WHERE {column} = ?", (str(run_id),))

    assert row is not None

    return int(str(row[0]))


def saved(
    database: Database,
    run_id: UUID,
) -> bool:
    """Return whether a run's record is saved."""

    return SqlWorkflowRunRepository(database).get(run_id) is not None


def pruned(
    database: Database,
    **options: int,
) -> PruningPlan:
    """Plan a pruning at the cutoff, carry it out, and return the plan."""

    plan = plan_pruning(database, CUTOFF, **options)
    prune(database, plan)

    return plan


# What is removed


def test_runs_finished_before_the_cutoff_are_removed_with_what_is_kept_for_them(
    database: Database,
) -> None:
    old = finished(database, 1)
    new = finished(database, 20)

    for run in (old, new):
        insert(
            database,
            "workflow_run_evaluations",
            {
                "evaluation_id": uuid4(),
                "run_id": run.id,
                "evaluator_name": "judge",
                "payload": "{}",
            },
        )
        answered(database, run.id)

    plan = pruned(database, replay_slots=1)

    assert plan.runs == (old.id,)
    assert plan.kept == 0
    assert not saved(database, old.id)
    assert saved(database, new.id)
    assert SqlRunJournalRepository(database).entries(old.id) == ()
    assert SqlRunJournalRepository(database).entries(new.id) != ()

    for table in ("workflow_run_evaluations", "replay_answers"):
        assert count(database, table, "run_id", old.id) == 0
        assert count(database, table, "run_id", new.id) == 1


def test_a_run_that_never_saved_its_record_is_left_to_resume(
    database: Database,
) -> None:
    unfinished = journaled_only(database)

    plan = pruned(database)

    assert plan == PruningPlan(before=CUTOFF, trees=(), kept=0)
    assert SqlRunJournalRepository(database).entries(unfinished) != ()


def test_a_plan_changes_nothing_until_it_is_carried_out(
    database: Database,
) -> None:
    old = finished(database, 1)

    plan = plan_pruning(database, CUTOFF)

    assert plan.runs == (old.id,)
    assert saved(database, old.id)


# What is kept because something names it


@pytest.mark.parametrize(
    "naming",
    [
        "production",
        "benchmark execution",
        "experiment",
        "feedback",
        "benchmark case",
    ],
)
def test_a_run_something_names_is_kept(
    database: Database,
    naming: str,
) -> None:
    run = finished(database, 1)

    if naming == "production":
        insert(
            database,
            "production_invocation_runs",
            {"invocation_id": uuid4(), "run_id": run.id, "payload": "{}"},
        )
    elif naming == "benchmark execution":
        insert(
            database,
            "workflow_benchmark_execution_cases",
            {
                "execution_id": uuid4(),
                "candidate_id": uuid4(),
                "workflow_id": run.workflow.id,
                "case_id": uuid4(),
                "run_id": run.id,
                "evaluation_id": uuid4(),
            },
        )
    elif naming == "experiment":
        insert(
            database,
            "workflow_experiment_observations",
            {
                "experiment_id": uuid4(),
                "workflow_id": run.workflow.id,
                "run_id": run.id,
                "evaluation_id": uuid4(),
            },
        )
    elif naming == "feedback":
        insert(
            database,
            "workflow_run_feedback",
            {"feedback_id": uuid4(), "run_id": run.id, "disposition": "good", "payload": "{}"},
        )
    else:
        insert(
            database,
            "benchmark_dataset_revisions",
            {
                "dataset_id": uuid4(),
                "number": 1,
                "content_digest": "c" * 64,
                "payload": json.dumps({"cases": [{"metadata": {"source_run_id": str(run.id)}}]}),
            },
        )

    plan = pruned(database)

    assert plan.runs == ()
    assert plan.kept == 1
    assert saved(database, run.id)


# Trees


def test_a_tree_is_removed_whole(
    database: Database,
) -> None:
    root = finished(database, 3)
    child = finished(database, 2)
    stopped = journaled_only(database)

    started(database, root.id, child.id, root.id)
    started(database, root.id, stopped, root.id)

    plan = pruned(database)

    assert set(plan.runs) == {root.id, child.id}
    assert not saved(database, child.id)
    assert SqlRunJournalRepository(database).entries(stopped) == ()

    for run_id in (child.id, stopped):
        assert count(database, "run_children", "child_run_id", run_id) == 0


def test_a_tree_is_kept_whole_when_anything_in_it_is_named(
    database: Database,
) -> None:
    root = finished(database, 3)
    child = finished(database, 2)

    started(database, root.id, child.id, root.id)
    insert(
        database,
        "workflow_run_feedback",
        {"feedback_id": uuid4(), "run_id": child.id, "disposition": "bad", "payload": "{}"},
    )

    plan = pruned(database)

    assert plan.runs == ()
    assert plan.kept == 2
    assert saved(database, root.id)
    assert saved(database, child.id)


def test_the_children_of_a_run_that_never_finished_are_kept(
    database: Database,
) -> None:
    stopped = journaled_only(database)
    child = finished(database, 2)

    started(database, stopped, child.id, stopped)

    plan = pruned(database)

    assert plan.runs == ()
    assert plan.kept == 1
    assert saved(database, child.id)


def test_a_tree_still_running_past_the_cutoff_is_kept(
    database: Database,
) -> None:
    root = finished(database, 20)
    child = finished(database, 2)

    started(database, root.id, child.id, root.id)

    plan = pruned(database)

    assert plan.runs == ()
    assert plan.kept == 1


def test_trees_are_removed_a_batch_at_a_time_never_in_part(
    database: Database,
) -> None:
    trees = []

    for _ in range(3):
        root = finished(database, 3)
        child = finished(database, 2)
        started(database, root.id, child.id, root.id)
        trees.append((root.id, child.id))

    plan = plan_pruning(database, CUTOFF)

    assert prune(database, plan, batch_size=1) == 6
    assert sorted(plan.trees) == sorted(trees)

    for root_id, child_id in trees:
        assert not saved(database, root_id)
        assert not saved(database, child_id)


# Replay


def test_runs_holding_answers_replay_may_still_give_are_kept(
    database: Database,
) -> None:
    oldest, older, old = (finished(database, day) for day in (1, 2, 3))

    for run in (oldest, older, old):
        answered(database, run.id)

    plan = pruned(database, replay_slots=2)

    assert plan.runs == (oldest.id,)
    assert plan.kept == 2
    assert count(database, "replay_answers", "run_id", oldest.id) == 0


def test_an_evicted_answer_holds_no_slot(
    database: Database,
) -> None:
    oldest, older, old = (finished(database, day) for day in (1, 2, 3))

    for run in (oldest, older, old):
        answered(database, run.id)

    insert(database, "replay_evicted_runs", {"run_id": old.id})

    plan = pruned(database, replay_slots=2)

    assert plan.runs == (old.id,)
    assert count(database, "replay_evicted_runs", "run_id", old.id) == 0


def test_each_sensitivity_keeps_its_own_slots(
    database: Database,
) -> None:
    restricted, older, old = (finished(database, day) for day in (1, 2, 3))

    answered(database, restricted.id, rank=2)

    for run in (older, old):
        answered(database, run.id)

    plan = pruned(database, replay_slots=2)

    assert plan.runs == ()
    assert plan.kept == 3


def test_a_removed_trees_slice_of_the_context_goes_with_it(
    database: Database,
) -> None:
    old = finished(database, 1)
    new = finished(database, 20)
    agent = uuid4()
    context = SqlContextRepository(database)
    writer = ContextWriter.of_run(old.id)

    for slice_id in (
        run_slice(old.id),
        run_agent_slice(old.id, agent),
        run_slice(new.id),
        CONTEXT_INSTANCE_SLICE,
    ):
        context.set_value(slice_id, "tone", "trial", written_by=writer, written_at=CUTOFF)

    pruned(database)

    assert context.history(run_slice(old.id)) == ()
    assert context.values(run_agent_slice(old.id, agent)) == ()
    assert context.history(run_agent_slice(old.id, agent)) == ()
    assert len(context.history(run_slice(new.id))) == 1
    assert len(context.history(CONTEXT_INSTANCE_SLICE)) == 1
    assert REMOVED_WITH_A_TREE == ("context_values", "context_writes")
