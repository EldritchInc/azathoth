"""Database persistence for run journals (ADR 0105).

Each entry's contexts are stored as their prefix of the journal's log
(ADR 0160): see `run_storage`. The repository keeps the log of the journals
it last wrote, so writing an entry reads nothing back, and rebuilds a log
from the database when another process wrote the entries before it. An
entry written before every entry ahead of it is stored whole, since the log
it would point into is not yet known.
"""

import threading
from collections import OrderedDict
from typing import Final
from uuid import UUID

from pydantic import JsonValue

from azathoth.persistence import Database, IntegrityError, require_text
from azathoth.workflows.run_journal import (
    RunJournalEntry,
    RunJournalPositionTakenError,
    is_paused_for,
)
from azathoth.workflows.run_progress_tables import RUN_JOURNAL_TABLES
from azathoth.workflows.run_storage import read_journal_entry, store_journal_entry

LOGS_KEPT: Final = 64
"""How many journals' logs a repository keeps for the entries still to be written."""


class SqlRunJournalRepository:
    """Persist run journals in a database, one row per entry."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        self._logs: OrderedDict[UUID, tuple[int, list[JsonValue]]] = OrderedDict()
        self._lock = threading.Lock()
        database.prepare(RUN_JOURNAL_TABLES)

    def append(
        self,
        entry: RunJournalEntry,
    ) -> None:
        """Record one entry.

        Raises:
            RunJournalPositionTakenError: The run already records an entry
                at this position. Nothing is recorded.
        """

        log = self._log_before(entry.run_id, entry.position)
        payload, after = store_journal_entry(entry, [] if log is None else log)

        try:
            with self._database.transaction() as session:
                session.execute(
                    """
                    INSERT INTO run_journal (
                        run_id,
                        position,
                        workflow_id,
                        invocation_id,
                        event_type,
                        recorded_at,
                        payload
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
                        payload,
                    ),
                )
        except IntegrityError as error:
            raise RunJournalPositionTakenError(entry.run_id, entry.position) from error

        if log is not None:
            self._keep(entry.run_id, entry.position, after)

    def entries(
        self,
        run_id: UUID,
    ) -> tuple[RunJournalEntry, ...]:
        """Return every entry of one run's journal, in position order."""

        with self._database.transaction() as session:
            rows = session.fetchall(
                """
                SELECT payload
                FROM run_journal
                WHERE run_id = ?
                ORDER BY position
                """,
                (str(run_id),),
            )

        entries: list[RunJournalEntry] = []
        log: list[JsonValue] = []

        for row in rows:
            entry, log = read_journal_entry(
                require_text(row[0], "Persisted run journal payload was not text."),
                log,
            )
            entries.append(entry)

        return tuple(entries)

    def invocation_run_id(
        self,
        invocation_id: UUID,
    ) -> UUID | None:
        """Return the run whose journal records this invocation, if one does."""

        with self._database.transaction() as session:
            row = session.fetchone(
                """
                SELECT run_id
                FROM run_journal
                WHERE invocation_id = ? AND position = 1
                ORDER BY sequence
                """,
                (str(invocation_id),),
            )

        if row is None:
            return None

        return UUID(require_text(row[0], "Persisted run journal run ID was not text."))

    def journaled_runs(
        self,
        workflow_id: UUID,
    ) -> tuple[UUID, ...]:
        """Return every run of a workflow its journal records starting, newest first (ADR 0129)."""

        with self._database.transaction() as session:
            rows = session.fetchall(
                """
                SELECT run_id
                FROM run_journal
                WHERE workflow_id = ? AND position = 1
                ORDER BY sequence DESC
                """,
                (str(workflow_id),),
            )

        return tuple(
            UUID(require_text(row[0], "Persisted run journal run ID was not text.")) for row in rows
        )

    def paused_runs(
        self,
        agent_id: UUID,
    ) -> tuple[UUID, ...]:
        """Return every run paused for an agent and not resumed since, oldest first (ADR 0174).

        A run is paused while its journal's last entry is `run.paused`; that
        entry names the agent.
        """

        with self._database.transaction() as session:
            rows = session.fetchall(
                """
                SELECT paused.run_id
                FROM run_journal AS paused
                WHERE paused.event_type = 'run.paused'
                AND paused.position = (
                    SELECT MAX(later.position)
                    FROM run_journal AS later
                    WHERE later.run_id = paused.run_id
                )
                ORDER BY paused.sequence
                """,
                (),
            )

        found = (
            UUID(require_text(row[0], "Persisted run journal run ID was not text.")) for row in rows
        )

        return tuple(
            run_id
            for run_id in found
            for last in self.entries(run_id)[-1:]
            if is_paused_for(last, agent_id)
        )

    def _log_before(
        self,
        run_id: UUID,
        position: int,
    ) -> list[JsonValue] | None:
        """Return a journal's log as it stands before the entry at this position.

        The log kept from this repository's last entry of the run is used
        when that entry was the one before; otherwise the journal is read.
        None when an entry ahead of this one is not yet recorded.
        """

        with self._lock:
            kept = self._logs.get(run_id)

            if kept is not None and kept[0] == position - 1:
                return kept[1]

        log: list[JsonValue] = []

        with self._database.transaction() as session:
            rows = session.fetchall(
                """
                SELECT position, payload
                FROM run_journal
                WHERE run_id = ? AND position < ?
                ORDER BY position
                """,
                (str(run_id), position),
            )

        if [row[0] for row in rows] != list(range(1, position)):
            return None

        for row in rows:
            _, log = read_journal_entry(
                require_text(row[1], "Persisted run journal payload was not text."),
                log,
            )

        return log

    def _keep(
        self,
        run_id: UUID,
        position: int,
        log: list[JsonValue],
    ) -> None:
        """Keep a journal's log as it stands after the entry at this position."""

        with self._lock:
            self._logs[run_id] = (position, log)
            self._logs.move_to_end(run_id)

            while len(self._logs) > LOGS_KEPT:
                self._logs.popitem(last=False)


__all__ = [
    "LOGS_KEPT",
    "SqlRunJournalRepository",
]
