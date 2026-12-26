"""The workflow that compacts the mutable context, and each compaction made (ADR 0176).

A naming names the compactor workflow; a clearing names none. Every naming
and clearing is kept, with who made it and when, in the order they were
made; what is named now is the latest. Whether the workflow exists or fits
is the service API's to check, not the store's.

A compaction of a slice is kept from when it starts, numbered in its slice:
the revision the slice was last compacted at, `since`, the revision it
compacts the slice as it stood at, `through`, and each group compacted as
it is done. It is finished once every group written since was compacted,
naming the slice's revision then. A group whose run came to no compaction
is kept as an attempt, and the compaction waits to be resumed.
"""

import threading
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from azathoth.mutable_context.contracts import CompactGroup
from azathoth.persistence import Database, IntegrityError, SQLiteDatabase, Table, require_text

COMPACTION_TABLES: Final = (
    Table(
        name="context_workflows",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                context_workflows (
                    position INTEGER NOT NULL,
                    set_at TEXT NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (position)
                )
            """,
        ),
    ),
    Table(
        name="context_compactions",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                context_compactions (
                    slice TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    started_at TEXT NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (slice, position)
                )
            """,
        ),
    ),
    Table(
        name="context_compaction_attempts",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                context_compaction_attempts (
                    slice TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    number INTEGER NOT NULL,
                    at TEXT NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (slice, position, number)
                )
            """,
        ),
    ),
)
"""Where every naming of the context's compactor, every compaction and every attempt are kept."""


_KEPT: Final = ConfigDict(frozen=True, extra="forbid")


class ContextCompactionConflictError(ValueError):
    """The compactor was named while it was being named."""


class ContextCompactorSetting(BaseModel):
    """One naming of the context's compactor, by whom and when; a clearing names no workflow."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    workflow_id: UUID | None
    set_by: str | None = None
    set_at: AwareDatetime

    @field_validator("set_at")
    @classmethod
    def in_utc(
        cls,
        set_at: datetime,
    ) -> datetime:
        """Keep when it was set as the same moment in UTC."""

        return set_at.astimezone(UTC)


class ContextWorkflows(Protocol):
    """Keep every naming of the context's compactor."""

    def record(
        self,
        setting: ContextCompactorSetting,
    ) -> ContextCompactorSetting:
        """Keep a naming or clearing, after every one kept before it."""

        ...

    def current(
        self,
    ) -> ContextCompactorSetting | None:
        """Return what is named now, or None when nothing was named or it was cleared."""

        ...

    def history(
        self,
    ) -> tuple[ContextCompactorSetting, ...]:
        """Return every naming and clearing, in the order they were made."""

        ...


def _current(
    history: tuple[ContextCompactorSetting, ...],
) -> ContextCompactorSetting | None:
    """Return the latest naming, or None when there is none or it was a clearing."""

    if not history or history[-1].workflow_id is None:
        return None

    return history[-1]


class InMemoryContextWorkflows:
    """Keep the context's compactor in memory, for one process."""

    def __init__(self) -> None:
        self._settings: list[ContextCompactorSetting] = []
        self._lock = threading.Lock()

    def record(
        self,
        setting: ContextCompactorSetting,
    ) -> ContextCompactorSetting:
        """Keep a naming or clearing."""

        with self._lock:
            self._settings.append(setting)

        return setting

    def current(
        self,
    ) -> ContextCompactorSetting | None:
        """Return what is named now."""

        return _current(self.history())

    def history(
        self,
    ) -> tuple[ContextCompactorSetting, ...]:
        """Return every naming and clearing, in the order they were made."""

        with self._lock:
            return tuple(self._settings)


class SqlContextWorkflows:
    """Keep the context's compactor in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(COMPACTION_TABLES)

    def record(
        self,
        setting: ContextCompactorSetting,
    ) -> ContextCompactorSetting:
        """Keep a naming or clearing, after every one kept before it.

        Raises:
            ContextCompactionConflictError: Another naming took its place.
        """

        with self._database.transaction(lock="context_workflows") as session:
            last = session.fetchone("SELECT MAX(position) FROM context_workflows", ())
            position = 1 if last is None or last[0] is None else int(str(last[0])) + 1

            try:
                session.execute(
                    "INSERT INTO context_workflows (position, set_at, document) VALUES (?, ?, ?)",
                    (position, setting.set_at.isoformat(), setting.model_dump_json()),
                )
            except IntegrityError as exc:
                raise ContextCompactionConflictError(
                    "The context's compactor was named while it was being named."
                ) from exc

        return setting

    def current(
        self,
    ) -> ContextCompactorSetting | None:
        """Return what is named now."""

        return _current(self.history())

    def history(
        self,
    ) -> tuple[ContextCompactorSetting, ...]:
        """Return every naming and clearing, in the order they were made."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall("SELECT document FROM context_workflows ORDER BY position", ())

        return tuple(
            ContextCompactorSetting.model_validate_json(require_text(row[0], "A naming."))
            for row in rows
        )


class SQLiteContextWorkflows(SqlContextWorkflows):
    """Keep the context's compactor in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


class CompactorRevision(BaseModel):
    """The revision of the compactor's workflow that compacted a group."""

    model_config = _KEPT

    workflow_id: UUID
    revision: int = Field(ge=1)


class CompactedGroup(BaseModel):
    """One group of a slice a compaction compacted: by which run, what it changed, and why.

    `kept` names the keys it set or unset that were written after the slice
    stood as the compactor was given it: the later write is kept.
    """

    model_config = _KEPT

    group: CompactGroup
    compactor: CompactorRevision
    run_id: UUID | None
    invocation_id: UUID | None
    sets: tuple[str, ...] = ()
    unsets: tuple[str, ...] = ()
    kept: tuple[str, ...] = ()
    reason: str = ""
    at: AwareDatetime


class ContextCompaction(BaseModel):
    """One compaction of a slice, kept from when it starts, numbered `position` in its slice."""

    model_config = _KEPT

    slice: str
    position: int = Field(ge=1)
    since: int = Field(ge=0, description="The revision the slice was last compacted at, or 0.")
    through: int = Field(ge=1, description="The revision it compacts the slice as it stood at.")
    started_by: str | None = None
    started_at: AwareDatetime
    groups: tuple[CompactedGroup, ...] = ()
    finished_at: AwareDatetime | None = None
    revision: int | None = Field(
        default=None,
        ge=1,
        description="The slice's revision once it finished, its own writes included; else None.",
    )

    @property
    def finished(
        self,
    ) -> bool:
        """Return whether every group written since was compacted."""

        return self.finished_at is not None


class CompactionAttemptOutcome(StrEnum):
    """Why a compactor's run on a group came to no compaction."""

    FAILED = "failed"
    UNFIT = "unfit"
    REFUSED = "refused"


class ContextCompactionAttempt(BaseModel):
    """A compactor's run on one group of a compaction that came to no compaction, and why."""

    model_config = _KEPT

    slice: str
    position: int = Field(ge=1)
    group: CompactGroup
    compactor: CompactorRevision
    attempt: int = Field(ge=1)
    outcome: CompactionAttemptOutcome
    message: str
    invocation_id: UUID | None
    run_id: UUID | None
    at: AwareDatetime


class ContextCompactions(Protocol):
    """Keep every compaction of each slice, and every attempt that came to none."""

    def record(
        self,
        compaction: ContextCompaction,
    ) -> ContextCompaction:
        """Keep a compaction, replacing what was kept of it as it went on."""

        ...

    def compactions(
        self,
        slice_id: str,
    ) -> tuple[ContextCompaction, ...]:
        """Return every compaction of a slice, oldest first."""

        ...

    def record_attempt(
        self,
        attempt: ContextCompactionAttempt,
    ) -> ContextCompactionAttempt:
        """Keep an attempt that came to no compaction."""

        ...

    def attempts(
        self,
        slice_id: str,
        position: int,
    ) -> tuple[ContextCompactionAttempt, ...]:
        """Return every attempt of one compaction, in the order made."""

        ...


class InMemoryContextCompactions:
    """Keep compactions in memory, for one process."""

    def __init__(self) -> None:
        self._compactions: dict[tuple[str, int], ContextCompaction] = {}
        self._attempts: list[ContextCompactionAttempt] = []
        self._lock = threading.Lock()

    def record(
        self,
        compaction: ContextCompaction,
    ) -> ContextCompaction:
        """Keep a compaction, replacing what was kept of it."""

        with self._lock:
            self._compactions[(compaction.slice, compaction.position)] = compaction

        return compaction

    def compactions(
        self,
        slice_id: str,
    ) -> tuple[ContextCompaction, ...]:
        """Return every compaction of a slice, oldest first."""

        with self._lock:
            return tuple(
                compaction
                for (kept, _), compaction in sorted(self._compactions.items())
                if kept == slice_id
            )

    def record_attempt(
        self,
        attempt: ContextCompactionAttempt,
    ) -> ContextCompactionAttempt:
        """Keep an attempt."""

        with self._lock:
            self._attempts.append(attempt)

        return attempt

    def attempts(
        self,
        slice_id: str,
        position: int,
    ) -> tuple[ContextCompactionAttempt, ...]:
        """Return every attempt of one compaction, in the order made."""

        with self._lock:
            return tuple(
                attempt
                for attempt in self._attempts
                if attempt.slice == slice_id and attempt.position == position
            )


class SqlContextCompactions:
    """Keep compactions in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(COMPACTION_TABLES)

    def record(
        self,
        compaction: ContextCompaction,
    ) -> ContextCompaction:
        """Keep a compaction, replacing what was kept of it as it went on."""

        key = (compaction.slice, compaction.position)

        with self._database.transaction(lock="context_compactions") as session:
            session.execute("DELETE FROM context_compactions WHERE slice = ? AND position = ?", key)
            session.execute(
                """
                INSERT INTO context_compactions (slice, position, started_at, document)
                VALUES (?, ?, ?, ?)
                """,
                (*key, compaction.started_at.isoformat(), compaction.model_dump_json()),
            )

        return compaction

    def compactions(
        self,
        slice_id: str,
    ) -> tuple[ContextCompaction, ...]:
        """Return every compaction of a slice, oldest first."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                "SELECT document FROM context_compactions WHERE slice = ? ORDER BY position",
                (slice_id,),
            )

        return tuple(
            ContextCompaction.model_validate_json(require_text(row[0], "A compaction."))
            for row in rows
        )

    def record_attempt(
        self,
        attempt: ContextCompactionAttempt,
    ) -> ContextCompactionAttempt:
        """Keep an attempt, after every one kept of its compaction before it."""

        key = (attempt.slice, attempt.position)

        with self._database.transaction(lock="context_compaction_attempts") as session:
            last = session.fetchone(
                """
                SELECT MAX(number) FROM context_compaction_attempts
                WHERE slice = ? AND position = ?
                """,
                key,
            )
            number = 1 if last is None or last[0] is None else int(str(last[0])) + 1
            session.execute(
                """
                INSERT INTO context_compaction_attempts (slice, position, number, at, document)
                VALUES (?, ?, ?, ?, ?)
                """,
                (*key, number, attempt.at.isoformat(), attempt.model_dump_json()),
            )

        return attempt

    def attempts(
        self,
        slice_id: str,
        position: int,
    ) -> tuple[ContextCompactionAttempt, ...]:
        """Return every attempt of one compaction, in the order made."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                """
                SELECT document FROM context_compaction_attempts
                WHERE slice = ? AND position = ? ORDER BY number
                """,
                (slice_id, position),
            )

        return tuple(
            ContextCompactionAttempt.model_validate_json(require_text(row[0], "An attempt."))
            for row in rows
        )


class SQLiteContextCompactions(SqlContextCompactions):
    """Keep compactions in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


__all__ = [
    "COMPACTION_TABLES",
    "CompactedGroup",
    "CompactionAttemptOutcome",
    "CompactorRevision",
    "ContextCompaction",
    "ContextCompactionAttempt",
    "ContextCompactionConflictError",
    "ContextCompactions",
    "ContextCompactorSetting",
    "ContextWorkflows",
    "InMemoryContextCompactions",
    "InMemoryContextWorkflows",
    "SQLiteContextCompactions",
    "SQLiteContextWorkflows",
    "SqlContextCompactions",
    "SqlContextWorkflows",
]
