"""Tests that runs and journals stored before 1.8 are stored once (ADR 0160).

A run or a journal entry written before 1.8 holds every context whole.
Compaction rewrites each as 1.8 stores it, in batches, so a database is
compacted a batch at a time, and compacting it again, interrupted or not,
picks up where the last left off. A rewritten run or journal reads back as
it was recorded, and what 1.8 stored is never rewritten.
"""

from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.context import ContextEvent
from azathoth.persistence import Database, SQLiteDatabase
from azathoth.persistence.repositories import SCHEMA_TABLES
from azathoth.workflows import (
    InMemoryRunJournalRepository,
    RunJournalEntry,
    SqlRunJournalRepository,
    SqlWorkflowRunRepository,
    WorkflowRun,
)
from azathoth.workflows.run_compaction import (
    StoredWhole,
    compact_journals,
    compact_runs,
    stored_whole,
)
from azathoth.workflows.run_storage import (
    journal_entry_stored_whole,
    run_stored_whole,
    store_run,
)
from tests.persistence.conftest import BACKENDS
from tests.workflows.test_run_journal_storage import stored_in_order
from tests.workflows.test_run_storage import EXECUTED_AT, chain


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


def save_whole(
    database: Database,
    run: WorkflowRun,
) -> None:
    """Save a run as every run was saved before 1.8: each context whole."""

    with database.transaction() as session:
        session.execute(
            "INSERT INTO workflow_runs (run_id, workflow_id, payload) VALUES (?, ?, ?)",
            (str(run.id), str(run.workflow.id), run.model_dump_json()),
        )


def append_whole(
    database: Database,
    entry: RunJournalEntry,
) -> None:
    """Append a journal entry as every entry was appended before 1.8: whole."""

    with database.transaction() as session:
        session.execute(
            """
            INSERT INTO run_journal (
                run_id, position, workflow_id, invocation_id, event_type, recorded_at, payload
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(entry.run_id),
                entry.position,
                str(entry.workflow_id),
                None if entry.invocation_id is None else str(entry.invocation_id),
                entry.event.type,
                entry.recorded_at.isoformat(),
                entry.model_dump_json(),
            ),
        )


def run_payloads(
    database: Database,
) -> dict[str, str]:
    """Return every stored run's payload, by run ID."""

    with database.transaction() as session:
        rows = session.fetchall("SELECT run_id, payload FROM workflow_runs")

    return {str(row[0]): str(row[1]) for row in rows}


def journal_payloads(
    database: Database,
    run_id: UUID,
) -> list[str]:
    """Return a journal's stored payloads, in order."""

    with database.transaction() as session:
        rows = session.fetchall(
            "SELECT payload FROM run_journal WHERE run_id = ? ORDER BY position",
            (str(run_id),),
        )

    return [str(row[0]) for row in rows]


def journal(
    length: int,
) -> tuple[RunJournalEntry, ...]:
    """Run a chain of steps, journaling it in memory, and return its journal."""

    kept = InMemoryRunJournalRepository()
    run = chain(length, kept)

    return kept.entries(run.id)


def runs_until_done(
    database: Database,
    batch_size: int,
) -> list[int]:
    """Compact runs a batch at a time until none are left, and return each batch's count."""

    counts: list[int] = []
    after: int | None = None

    while True:
        compacted, after = compact_runs(database, after=after, batch_size=batch_size)
        counts.append(compacted)

        if after is None:
            return counts


def journals_until_done(
    database: Database,
    batch_size: int,
) -> list[int]:
    """Compact journals a batch at a time until none are left, and return each batch's count."""

    counts: list[int] = []
    after: UUID | None = None

    while True:
        compacted, after = compact_journals(database, after=after, batch_size=batch_size)
        counts.append(compacted)

        if after is None:
            return counts


# What was stored whole


def test_a_run_is_stored_whole_only_when_written_before_1_8() -> None:
    run = chain(2)

    assert run_stored_whole(run.model_dump_json())
    assert not run_stored_whole(store_run(run))


def test_a_journal_entry_is_stored_whole_only_when_its_contexts_are() -> None:
    entries = journal(2)
    whole = [entry.model_dump_json() for entry in entries]
    by_prefix = stored_in_order(entries)
    kinds = [entry.event.type for entry in entries]

    assert [journal_entry_stored_whole(payload) for payload in whole] == [
        kind in ("attempt.finished", "layer.committed") for kind in kinds
    ]
    assert not any(journal_entry_stored_whole(payload) for payload in by_prefix)


def test_a_new_database_has_nothing_stored_whole(
    database: Database,
) -> None:
    assert stored_whole(database) == StoredWhole(runs=0, journals=0)


def test_what_was_stored_before_1_8_is_counted_and_what_1_8_stored_is_not(
    database: Database,
) -> None:
    for _ in range(3):
        save_whole(database, chain(2))

    for entry in journal(2):
        append_whole(database, entry)

    runs = SqlWorkflowRunRepository(database)
    runs.save(chain(2, SqlRunJournalRepository(database)))

    assert stored_whole(database) == StoredWhole(runs=3, journals=1)


def test_a_run_that_merely_mentions_a_whole_context_is_not_counted(
    database: Database,
) -> None:
    run = chain(1)
    mentioning = run.model_copy(
        update={
            "final_context": run.final_context.append(
                ContextEvent(
                    event_type="step.wrote",
                    payload={"initial_context": {"events": []}},
                    producer="Step 0",
                    occurred_at=EXECUTED_AT,
                )
            )
        }
    )

    SqlWorkflowRunRepository(database).save(mentioning)

    assert '"initial_context":{"events":' in run_payloads(database)[str(run.id)]
    assert stored_whole(database) == StoredWhole(runs=0, journals=0)
    assert runs_until_done(database, batch_size=1) == [0, 0]
    assert runs_until_done(database, batch_size=2) == [0]


# Runs


def test_runs_stored_whole_are_stored_once_and_read_back_as_recorded(
    database: Database,
) -> None:
    whole = [chain(3) for _ in range(3)]
    new = chain(3)

    for run in whole:
        save_whole(database, run)

    repository = SqlWorkflowRunRepository(database)
    repository.save(new)
    before = run_payloads(database)

    assert runs_until_done(database, batch_size=10) == [3]

    after = run_payloads(database)

    assert {run_id: after[run_id] for run_id in after} == {
        **{str(run.id): store_run(run) for run in whole},
        str(new.id): before[str(new.id)],
    }

    for run in (*whole, new):
        assert repository.get(run.id) == run

    assert stored_whole(database) == StoredWhole(runs=0, journals=0)


def test_runs_are_compacted_a_batch_at_a_time(
    database: Database,
) -> None:
    for _ in range(5):
        save_whole(database, chain(2))

    assert runs_until_done(database, batch_size=2) == [2, 2, 1]


def test_interrupted_compaction_picks_up_where_it_left_off(
    database: Database,
) -> None:
    for _ in range(5):
        save_whole(database, chain(2))

    compacted, after = compact_runs(database, batch_size=2)

    assert compacted == 2
    assert after is not None
    assert stored_whole(database) == StoredWhole(runs=3, journals=0)
    assert runs_until_done(database, batch_size=2) == [2, 1]
    assert runs_until_done(database, batch_size=2) == [0]


# Journals


def test_journals_stored_whole_are_stored_once_and_read_back_as_written(
    database: Database,
) -> None:
    entries = journal(3)
    run_id = entries[0].run_id

    for entry in entries:
        append_whole(database, entry)

    assert journals_until_done(database, batch_size=10) == [1]
    assert journal_payloads(database, run_id) == stored_in_order(entries)
    assert SqlRunJournalRepository(database).entries(run_id) == entries
    assert stored_whole(database) == StoredWhole(runs=0, journals=0)
    assert journals_until_done(database, batch_size=10) == [0]


def test_a_journal_continued_by_1_8_is_stored_once_throughout(
    database: Database,
) -> None:
    entries = journal(3)
    begun = len(entries) // 2

    for entry in entries[:begun]:
        append_whole(database, entry)

    repository = SqlRunJournalRepository(database)

    for entry in entries[begun:]:
        repository.append(entry)

    assert journals_until_done(database, batch_size=10) == [1]
    assert journal_payloads(database, entries[0].run_id) == stored_in_order(entries)


def test_a_journal_with_an_entry_missing_is_compacted_up_to_it(
    database: Database,
) -> None:
    entries = journal(3)
    missing = next(
        index for index, entry in enumerate(entries) if entry.event.type == "layer.committed"
    )
    kept = (*entries[:missing], *entries[missing + 1 :])

    for entry in kept:
        append_whole(database, entry)

    journals_until_done(database, batch_size=10)

    assert journal_payloads(database, entries[0].run_id) == [
        *stored_in_order(entries)[:missing],
        *(entry.model_dump_json() for entry in entries[missing + 1 :]),
    ]
    assert SqlRunJournalRepository(database).entries(entries[0].run_id) == kept


def test_journals_are_compacted_a_batch_at_a_time(
    database: Database,
) -> None:
    entries = journal(2)

    for index in range(5):
        for entry in entries:
            append_whole(database, entry.model_copy(update={"run_id": UUID(int=index + 1)}))

    assert journals_until_done(database, batch_size=2) == [2, 2, 1]
    assert stored_whole(database) == StoredWhole(runs=0, journals=0)


def test_a_run_and_its_journal_compacted_read_back_as_recorded(
    database: Database,
) -> None:
    kept = InMemoryRunJournalRepository()
    run = chain(4, kept)

    save_whole(database, run)

    for entry in kept.entries(run.id):
        append_whole(database, entry)

    runs_until_done(database, batch_size=10)
    journals_until_done(database, batch_size=10)

    assert SqlWorkflowRunRepository(database).get(run.id) == run
    assert SqlRunJournalRepository(database).entries(run.id) == kept.entries(run.id)
