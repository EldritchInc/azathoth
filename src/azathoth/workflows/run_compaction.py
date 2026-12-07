"""Storing once the runs and journals recorded before 1.8 (ADR 0160).

Before 1.8 a run, and each journal entry that recorded an execution, held
every context whole. Both still read as written, so nothing has to change,
but each such run takes far more room than 1.8 stores it in. Compaction
rewrites them as 1.8 stores them, a batch at a time.

What to rewrite is found in two steps. A query finds the rows whose payload
holds a context written whole, `"initial_context":{"events":`, which 1.8
never writes for a run, nor for an entry's execution. Text a step produced
can hold the same characters, so each row found is read and checked, and a
row stored once is passed over. Each batch says where the next begins, so
the rows passed over are never found again by the same compaction, and a
compaction stopped between batches loses nothing: running it again finds
what is left.

Runs and journal entries are never changed once written, so a row is
rewritten without fear of a writer changing it at the same time. A journal
still being written gains entries while it is compacted; each is stored by
prefix of the same log, so the journal reads back the same.
"""

from dataclasses import dataclass
from typing import Final
from uuid import UUID

from pydantic import JsonValue

from azathoth.persistence import Database, require_integer, require_text
from azathoth.workflows.run_progress_tables import RUN_JOURNAL_TABLES
from azathoth.workflows.run_storage import (
    journal_entry_stored_whole,
    read_journal_entry,
    read_run,
    run_stored_whole,
    store_journal_entry,
    store_run,
)
from azathoth.workflows.sql_run_repository import WORKFLOW_RUN_TABLES

DEFAULT_BATCH_SIZE: Final = 100
"""How many runs, or journals, one batch rewrites by default."""

WHOLE_CONTEXT_PATTERNS: Final = (
    '%"initial_context":{"events":%',
    '%"initial_context": {"events":%',
)
"""How a payload that holds a context written whole reads, compact or spaced."""

JOURNALED_EXECUTIONS: Final = ("attempt.finished", "layer.committed")
"""The journal entries that record executions, and so contexts."""

_WHOLE: Final = "(payload LIKE ? OR payload LIKE ?)"

_TEXT: Final = "A persisted run or journal value was not text."


@dataclass(frozen=True)
class StoredWhole:
    """How many runs, and how many runs' journals, are still stored whole."""

    runs: int
    journals: int


def _prepare(
    database: Database,
) -> None:
    """Make sure the run and journal tables are ready to use."""

    database.prepare(WORKFLOW_RUN_TABLES)
    database.prepare(RUN_JOURNAL_TABLES)


def _whole_runs(
    database: Database,
    after: int,
    limit: int | None,
) -> list[tuple[int, str, str]]:
    """Return the runs after a sequence that may be stored whole: sequence, ID and payload."""

    with database.transaction() as session:
        rows = session.fetchall(
            f"""
            SELECT sequence, run_id, payload
            FROM workflow_runs
            WHERE sequence > ? AND {_WHOLE}
            ORDER BY sequence
            {"" if limit is None else "LIMIT ?"}
            """,
            (after, *WHOLE_CONTEXT_PATTERNS, *(() if limit is None else (limit,))),
        )

    return [
        (
            require_integer(row[0], "Persisted run sequence was not an integer."),
            require_text(row[1], _TEXT),
            require_text(row[2], _TEXT),
        )
        for row in rows
    ]


def _whole_journals(
    database: Database,
    after: UUID | None,
    limit: int | None,
) -> list[UUID]:
    """Return the runs after one whose journal may hold an entry stored whole, in order."""

    with database.transaction() as session:
        rows = session.fetchall(
            f"""
            SELECT DISTINCT run_id
            FROM run_journal
            WHERE run_id > ? AND event_type IN (?, ?) AND {_WHOLE}
            ORDER BY run_id
            {"" if limit is None else "LIMIT ?"}
            """,
            (
                "" if after is None else str(after),
                *JOURNALED_EXECUTIONS,
                *WHOLE_CONTEXT_PATTERNS,
                *(() if limit is None else (limit,)),
            ),
        )

    return [UUID(require_text(row[0], _TEXT)) for row in rows]


def _journal(
    database: Database,
    run_id: UUID,
) -> list[tuple[int, str]]:
    """Return a run's journal, as stored: each entry's position and payload, in order."""

    with database.transaction() as session:
        rows = session.fetchall(
            """
            SELECT position, payload
            FROM run_journal
            WHERE run_id = ?
            ORDER BY position
            """,
            (str(run_id),),
        )

    return [
        (
            require_integer(row[0], "Persisted journal position was not an integer."),
            require_text(row[1], _TEXT),
        )
        for row in rows
    ]


def _journal_rewrites(
    rows: list[tuple[int, str]],
) -> list[tuple[int, str]]:
    """Return the entries of a journal stored whole, each with its payload stored once.

    An entry is stored by prefix of the log its journal had before it, so
    only the entries that follow every entry ahead of them are rewritten.
    """

    rewrites: list[tuple[int, str]] = []
    log: list[JsonValue] = []

    for expected, (position, payload) in enumerate(rows, start=1):
        if position != expected:
            break

        entry, after = read_journal_entry(payload, log)

        if journal_entry_stored_whole(payload):
            stored, _ = store_journal_entry(entry, log)
            rewrites.append((position, stored))

        log = after

    return rewrites


def _journal_stored_whole(
    database: Database,
    run_id: UUID,
) -> bool:
    """Return whether a run's journal holds an entry compaction would rewrite."""

    return bool(_journal_rewrites(_journal(database, run_id)))


def stored_whole(
    database: Database,
) -> StoredWhole:
    """Return how many runs, and how many journals, are stored whole."""

    _prepare(database)

    runs = sum(run_stored_whole(payload) for _, _, payload in _whole_runs(database, 0, None))
    journals = sum(
        _journal_stored_whole(database, run_id) for run_id in _whole_journals(database, None, None)
    )

    return StoredWhole(runs=runs, journals=journals)


def compact_runs(
    database: Database,
    *,
    after: int | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> tuple[int, int | None]:
    """Store once a batch of the runs stored whole, after a sequence when given.

    Returns how many runs were rewritten, and the sequence the next batch
    begins after: None when no batch is left.

    Raises:
        ValueError: The batch size is not positive.
    """

    if batch_size < 1:
        raise ValueError(f"A batch holds at least one run, not {batch_size}.")

    _prepare(database)

    rows = _whole_runs(database, 0 if after is None else after, batch_size)
    rewrites = [
        (store_run(read_run(payload)), run_id)
        for _, run_id, payload in rows
        if run_stored_whole(payload)
    ]

    if rewrites:
        with database.transaction() as session:
            for payload, run_id in rewrites:
                session.execute(
                    "UPDATE workflow_runs SET payload = ? WHERE run_id = ?",
                    (payload, run_id),
                )

    return len(rewrites), rows[-1][0] if len(rows) == batch_size else None


def compact_journals(
    database: Database,
    *,
    after: UUID | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> tuple[int, UUID | None]:
    """Store once a batch of the journals holding entries stored whole, after a run when given.

    Returns how many journals were rewritten, and the run the next batch
    begins after: None when no batch is left.

    Raises:
        ValueError: The batch size is not positive.
    """

    if batch_size < 1:
        raise ValueError(f"A batch holds at least one journal, not {batch_size}.")

    _prepare(database)

    run_ids = _whole_journals(database, after, batch_size)
    compacted = 0

    for run_id in run_ids:
        rewrites = _journal_rewrites(_journal(database, run_id))

        if not rewrites:
            continue

        with database.transaction() as session:
            for position, payload in rewrites:
                session.execute(
                    "UPDATE run_journal SET payload = ? WHERE run_id = ? AND position = ?",
                    (payload, str(run_id), position),
                )

        compacted += 1

    return compacted, run_ids[-1] if len(run_ids) == batch_size else None


__all__ = [
    "DEFAULT_BATCH_SIZE",
    "JOURNALED_EXECUTIONS",
    "WHOLE_CONTEXT_PATTERNS",
    "StoredWhole",
    "compact_journals",
    "compact_runs",
    "stored_whole",
]
