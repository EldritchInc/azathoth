"""The workflow the instance names to compact its mutable context (ADR 0176).

A naming names the compactor workflow; a clearing names none. Every naming
and clearing is kept, with who made it and when, in the order they were
made; what is named now is the latest. Whether the workflow exists or fits
is the service API's to check, not the store's.
"""

import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Protocol
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator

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
)
"""Where every naming of the context's compactor is kept."""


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


__all__ = [
    "COMPACTION_TABLES",
    "ContextCompactionConflictError",
    "ContextCompactorSetting",
    "ContextWorkflows",
    "InMemoryContextWorkflows",
    "SQLiteContextWorkflows",
    "SqlContextWorkflows",
]
