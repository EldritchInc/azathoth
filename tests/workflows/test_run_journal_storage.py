"""Tests that a run's journal is stored with its context once (ADR 0160).

Each context a journal entry records is stored as its prefix of the
journal's log, the run's initial context followed by every committed
layer's events, and the events after it. A journal then grows with its
steps, not with their square, and reads back as it was written: by the
repository that wrote it, by another, and after entries written before 1.8,
which were stored whole.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.persistence import SQLiteDatabase
from azathoth.workflows import (
    RUN_JOURNAL_TABLES,
    InMemoryRunJournalRepository,
    RunJournalEntry,
    SqlRunJournalRepository,
)
from azathoth.workflows.run_storage import LOG_PREFIX_KEY, store_journal_entry
from azathoth.workflows.sql_run_journal_repository import LOGS_KEPT
from tests.workflows.test_run_storage import INITIAL_CONTEXT, chain


@pytest.fixture
def database(
    tmp_path: Path,
) -> Iterator[SQLiteDatabase]:
    """Return a database with the journal's table in place."""

    database = SQLiteDatabase(tmp_path / "azathoth.db")
    database.initialize(RUN_JOURNAL_TABLES)

    try:
        yield database
    finally:
        database.close()


def journaled(
    length: int,
) -> tuple[RunJournalEntry, ...]:
    """Run a chain of steps, journaling it in memory, and return its journal."""

    journal = InMemoryRunJournalRepository()
    run = chain(length, journal)

    return journal.entries(run.id)


def payloads(
    database: SQLiteDatabase,
    run_id: UUID,
) -> list[str]:
    """Return a journal's stored payloads, in order."""

    with database.transaction() as session:
        rows = session.fetchall(
            "SELECT payload FROM run_journal WHERE run_id = ? ORDER BY position",
            (str(run_id),),
        )

    return [str(row[0]) for row in rows]


def insert_whole(
    database: SQLiteDatabase,
    entry: RunJournalEntry,
) -> None:
    """Record an entry as every entry was recorded before 1.8: whole."""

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


def test_a_journal_written_through_the_repository_reads_back_as_written(
    database: SQLiteDatabase,
) -> None:
    journal = SqlRunJournalRepository(database)
    run = chain(6, journal)

    entries = journal.entries(run.id)

    assert [entry.event.type for entry in entries][:2] == ["run.started", "attempt.started"]
    assert SqlRunJournalRepository(database).entries(run.id) == entries


def test_a_journal_grows_with_its_steps_not_their_square(
    database: SQLiteDatabase,
) -> None:
    journal = SqlRunJournalRepository(database)
    short = chain(10, journal)
    long = chain(40, journal)

    stored_short = sum(map(len, payloads(database, short.id)))
    stored_long = sum(map(len, payloads(database, long.id)))
    whole_long = sum(len(entry.model_dump_json()) for entry in journal.entries(long.id))

    #
    # Four times the steps: about four times the journal, where written whole
    # it is many times more.
    #
    assert stored_long < stored_short * 5
    assert stored_long * 5 < whole_long


def test_the_initial_context_is_stored_once(
    database: SQLiteDatabase,
) -> None:
    run = chain(8, SqlRunJournalRepository(database))

    stored = "".join(payloads(database, run.id))

    assert stored.count(str(INITIAL_CONTEXT.events[0].id)) == 1


def test_each_attempt_begins_with_the_log_as_its_layer_began(
    database: SQLiteDatabase,
) -> None:
    run = chain(3, SqlRunJournalRepository(database))

    finished = [
        json.loads(payload)["event"]
        for payload in payloads(database, run.id)
        if json.loads(payload)["event"]["type"] == "attempt.finished"
    ]

    assert [
        event["attempt"]["execution"]["initial_context"][LOG_PREFIX_KEY] for event in finished
    ] == [1, 2, 3]


def test_a_journal_written_before_1_8_reads_back_as_written(
    database: SQLiteDatabase,
) -> None:
    entries = journaled(4)

    for entry in entries:
        insert_whole(database, entry)

    assert SqlRunJournalRepository(database).entries(entries[0].run_id) == entries


def test_a_journal_begun_before_1_8_is_continued_by_prefix(
    database: SQLiteDatabase,
) -> None:
    entries = journaled(4)
    begun = len(entries) // 2

    for entry in entries[:begun]:
        insert_whole(database, entry)

    journal = SqlRunJournalRepository(database)

    for entry in entries[begun:]:
        journal.append(entry)

    assert journal.entries(entries[0].run_id) == entries
    assert payloads(database, entries[0].run_id)[begun:] == stored_in_order(entries)[begun:]


def stored_in_order(
    entries: tuple[RunJournalEntry, ...],
) -> list[str]:
    """Return each entry as it is stored when every entry ahead of it is."""

    stored: list[str] = []
    log: list[JsonValue] = []

    for entry in entries:
        payload, log = store_journal_entry(entry, log)
        stored.append(payload)

    return stored


def test_a_journal_continued_by_another_repository_is_stored_the_same(
    database: SQLiteDatabase,
) -> None:
    entries = journaled(4)
    first = SqlRunJournalRepository(database)
    second = SqlRunJournalRepository(database)

    for index, entry in enumerate(entries):
        (first if index % 3 else second).append(entry)

    assert payloads(database, entries[0].run_id) == stored_in_order(entries)
    assert first.entries(entries[0].run_id) == entries


def test_an_entry_written_before_those_ahead_of_it_is_stored_whole(
    database: SQLiteDatabase,
) -> None:
    entries = journaled(3)
    late = next(
        index for index, entry in enumerate(entries) if entry.event.type == "layer.committed"
    )
    journal = SqlRunJournalRepository(database)

    for entry in (*entries[:late], *entries[late + 1 :], entries[late]):
        journal.append(entry)

    in_order = stored_in_order(entries)

    assert payloads(database, entries[0].run_id) == [
        *in_order[: late + 1],
        *(store_journal_entry(entry, [])[0] for entry in entries[late + 1 :]),
    ]
    assert in_order[late + 1 :] != [
        store_journal_entry(entry, [])[0] for entry in entries[late + 1 :]
    ]
    assert journal.entries(entries[0].run_id) == entries


def test_more_journals_than_the_repository_keeps_are_each_stored_the_same(
    database: SQLiteDatabase,
) -> None:
    entries = journaled(2)
    run_ids = [UUID(int=index + 1) for index in range(LOGS_KEPT + 3)]
    journal = SqlRunJournalRepository(database)

    for entry in entries:
        for run_id in run_ids:
            journal.append(entry.model_copy(update={"run_id": run_id}))

    for run_id in run_ids:
        expected = tuple(entry.model_copy(update={"run_id": run_id}) for entry in entries)

        assert journal.entries(run_id) == expected
        assert payloads(database, run_id) == stored_in_order(expected)
