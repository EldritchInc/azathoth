"""Where a mutable context is kept: each key's value, and every write ever made (ADR 0172).

The last writer wins: a key's value is what its latest set wrote, until an
unset removes it. Every set and unset is also kept as a write, in the order
made, and no write is ever changed, so a context's history can always be
read back, and a compacted context made from it. Once a slice is compacted,
folding removes the writes up to the revision it was compacted through that
a later write to their key superseded, and nothing else (ADR 0176): each
key's latest write is always kept, an unset still in effect included.

Each slice's revision is the revision of its latest write: 0 until it is
first written, raised by one with every write, and never lowered by a fold.
"""

import threading
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final, Protocol

from pydantic import JsonValue

from azathoth.mutable_context.shapes import (
    ContextValue,
    ContextWrite,
    ContextWriteKind,
    ContextWriter,
    check_key,
    check_slice,
)
from azathoth.persistence import (
    Database,
    Row,
    Session,
    SQLiteDatabase,
    Table,
    require_integer,
    require_text,
)
from azathoth.sensitivity import Sensitivity
from azathoth.wiki.compartments import EVERYONE_COMPARTMENT

CONTEXT_TABLES: Final = (
    Table(
        name="context_values",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                context_values (
                    slice TEXT NOT NULL,
                    key TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (slice, key)
                )
            """,
        ),
    ),
    Table(
        name="context_writes",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                context_writes (
                    slice TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    key TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    written_at TEXT NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (slice, revision)
                )
            """,
            """
            CREATE INDEX IF NOT EXISTS
                context_writes_by_key
            ON
                context_writes (slice, key, revision)
            """,
        ),
    ),
)
"""The mutable context's tables, first declared in schema version 11, so nothing is backfilled.

`context_values` holds each key's value in each slice, replaced by every set
and removed by an unset. `context_writes` holds every set and unset, under
the slice's revision it raised, never changed or removed.
"""


class ContextRepository(Protocol):
    """Keep a mutable context's values, and every write to them."""

    def revision(
        self,
        slice_id: str,
    ) -> int:
        """Return a slice's revision: that of its latest write, or 0 if it was never written.

        Raises:
            ValueError: The slice is not the instance's, an agent's or a tree's.
        """

        ...

    def set_value(
        self,
        slice_id: str,
        key: str,
        value: JsonValue,
        *,
        written_by: ContextWriter,
        written_at: datetime,
        compartments: tuple[str, ...] = (EVERYONE_COMPARTMENT,),
        sensitivity: Sensitivity | None = None,
    ) -> ContextValue:
        """Set a key's value, raising its slice's revision, and return the value kept.

        Raises:
            ValueError: The slice, key, value or compartments are refused;
                nothing is written.
        """

        ...

    def unset_value(
        self,
        slice_id: str,
        key: str,
        *,
        written_by: ContextWriter,
        written_at: datetime,
    ) -> ContextWrite | None:
        """Remove a key's value, raising its slice's revision, and return the unset kept.

        A key with no value is left as it is, and nothing is written. The
        unset is filed in the compartments, and labelled, as the value it
        removes was.

        Raises:
            ValueError: The slice or key is refused.
        """

        ...

    def value(
        self,
        slice_id: str,
        key: str,
    ) -> ContextValue | None:
        """Return a key's value, or None when it has none.

        Raises:
            ValueError: The slice or key is refused.
        """

        ...

    def values(
        self,
        slice_id: str,
    ) -> tuple[ContextValue, ...]:
        """Return every value of a slice, by key.

        Raises:
            ValueError: The slice is refused.
        """

        ...

    def history(
        self,
        slice_id: str,
        *,
        key: str | None = None,
    ) -> tuple[ContextWrite, ...]:
        """Return every write to a slice, or to one key of it, oldest first.

        Raises:
            ValueError: The slice or key is refused.
        """

        ...

    def fold(
        self,
        slice_id: str,
        *,
        through: int,
    ) -> tuple[ContextWrite, ...]:
        """Remove each write up to `through` that a later write superseded; return those removed.

        Raises:
            ValueError: The slice is refused, or `through` is below 0.
        """

        ...


def superseded(
    history: Sequence[ContextWrite],
    through: int,
) -> tuple[ContextWrite, ...]:
    """Return each write up to `through` that a later write to its key superseded, oldest first.

    Each key's latest write is never among them, so folding them leaves
    every value, every unset still in effect, and the slice's revision as
    they were.

    Raises:
        ValueError: `through` is below 0.
    """

    if through < 0:
        raise ValueError(f"A slice is folded through a revision of 0 or more, not {through}.")

    latest: dict[str, int] = {}

    for write in history:
        latest[write.key] = max(latest.get(write.key, 0), write.revision)

    return tuple(
        write
        for write in history
        if write.revision <= through and write.revision < latest[write.key]
    )


def _set(
    slice_id: str,
    key: str,
    value: JsonValue,
    *,
    revision: int,
    written_by: ContextWriter,
    written_at: datetime,
    compartments: tuple[str, ...],
    sensitivity: Sensitivity | None,
) -> ContextWrite:
    """Return the write that sets a key, at the revision it raises its slice to."""

    return ContextWrite(
        slice=slice_id,
        key=key,
        kind=ContextWriteKind.SET,
        value=value,
        compartments=compartments,
        sensitivity=sensitivity,
        revision=revision,
        written_by=written_by,
        written_at=written_at,
    )


def _unset(
    removed: ContextValue,
    *,
    revision: int,
    written_by: ContextWriter,
    written_at: datetime,
) -> ContextWrite:
    """Return the write that unsets a key, filed as the value it removes was."""

    return ContextWrite(
        slice=removed.slice,
        key=removed.key,
        kind=ContextWriteKind.UNSET,
        compartments=removed.compartments,
        sensitivity=removed.sensitivity,
        revision=revision,
        written_by=written_by,
        written_at=written_at,
    )


def _checked(
    slice_id: str,
    key: str | None = None,
) -> None:
    """Refuse a slice the context does not keep, or a key that is no key.

    Raises:
        ValueError: Either is refused.
    """

    check_slice(slice_id)

    if key is not None:
        check_key(key)


class InMemoryContextRepository:
    """Keep a mutable context in memory, for tests and short-lived instances."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values: dict[str, dict[str, ContextValue]] = {}
        self._writes: dict[str, list[ContextWrite]] = {}
        self._revisions: dict[str, int] = {}

    def revision(
        self,
        slice_id: str,
    ) -> int:
        """Return a slice's revision: that of its latest write, or 0 if it was never written."""

        _checked(slice_id)

        with self._lock:
            return self._revisions.get(slice_id, 0)

    def set_value(
        self,
        slice_id: str,
        key: str,
        value: JsonValue,
        *,
        written_by: ContextWriter,
        written_at: datetime,
        compartments: tuple[str, ...] = (EVERYONE_COMPARTMENT,),
        sensitivity: Sensitivity | None = None,
    ) -> ContextValue:
        """Set a key's value, raising its slice's revision, and return the value kept."""

        with self._lock:
            write = _set(
                slice_id,
                key,
                value,
                revision=self._revisions.get(slice_id, 0) + 1,
                written_by=written_by,
                written_at=written_at,
                compartments=compartments,
                sensitivity=sensitivity,
            )
            kept = ContextValue.of(write)
            self._revisions[slice_id] = write.revision
            self._writes.setdefault(slice_id, []).append(write)
            self._values.setdefault(slice_id, {})[key] = kept

        return kept

    def unset_value(
        self,
        slice_id: str,
        key: str,
        *,
        written_by: ContextWriter,
        written_at: datetime,
    ) -> ContextWrite | None:
        """Remove a key's value, raising its slice's revision, and return the unset kept."""

        _checked(slice_id, key)

        with self._lock:
            held = self._values.get(slice_id, {})

            if key not in held:
                return None

            write = _unset(
                held[key],
                revision=self._revisions[slice_id] + 1,
                written_by=written_by,
                written_at=written_at,
            )
            self._revisions[slice_id] = write.revision
            self._writes[slice_id].append(write)
            del held[key]

        return write

    def value(
        self,
        slice_id: str,
        key: str,
    ) -> ContextValue | None:
        """Return a key's value, or None when it has none."""

        _checked(slice_id, key)

        with self._lock:
            return self._values.get(slice_id, {}).get(key)

    def values(
        self,
        slice_id: str,
    ) -> tuple[ContextValue, ...]:
        """Return every value of a slice, by key."""

        _checked(slice_id)

        with self._lock:
            held = self._values.get(slice_id, {})

            return tuple(held[key] for key in sorted(held))

    def history(
        self,
        slice_id: str,
        *,
        key: str | None = None,
    ) -> tuple[ContextWrite, ...]:
        """Return every write to a slice, or to one key of it, oldest first."""

        _checked(slice_id, key)

        with self._lock:
            return tuple(
                write for write in self._writes.get(slice_id, ()) if key is None or write.key == key
            )

    def fold(
        self,
        slice_id: str,
        *,
        through: int,
    ) -> tuple[ContextWrite, ...]:
        """Remove each write up to `through` that a later write superseded; return those removed."""

        _checked(slice_id)

        with self._lock:
            writes = self._writes.get(slice_id, [])
            removed = superseded(writes, through)
            gone = {write.revision for write in removed}
            self._writes[slice_id] = [write for write in writes if write.revision not in gone]

        return removed


_REVISION: Final = "SELECT MAX(revision) FROM context_writes WHERE slice = ?"


def _revision(
    session: Session,
    slice_id: str,
) -> int:
    """Return a slice's revision, read in a transaction."""

    row = session.fetchone(_REVISION, (slice_id,))

    if row is None or row[0] is None:
        return 0

    return require_integer(row[0], "A context slice's revision was not a number.")


def _document(
    row: Row,
) -> str:
    """Return the document a row holds."""

    return require_text(row[0], "A context document was not text.")


def _insert_write(
    session: Session,
    write: ContextWrite,
) -> None:
    """Keep one write."""

    session.execute(
        """
        INSERT INTO context_writes (slice, revision, key, kind, written_at, document)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            write.slice,
            write.revision,
            write.key,
            write.kind.value,
            write.written_at.isoformat(),
            write.model_dump_json(),
        ),
    )


class SqlContextRepository:
    """Keep a mutable context in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(CONTEXT_TABLES)

    def revision(
        self,
        slice_id: str,
    ) -> int:
        """Return a slice's revision: that of its latest write, or 0 if it was never written."""

        _checked(slice_id)

        with self._database.transaction(read_only=True) as session:
            return _revision(session, slice_id)

    def set_value(
        self,
        slice_id: str,
        key: str,
        value: JsonValue,
        *,
        written_by: ContextWriter,
        written_at: datetime,
        compartments: tuple[str, ...] = (EVERYONE_COMPARTMENT,),
        sensitivity: Sensitivity | None = None,
    ) -> ContextValue:
        """Set a key's value, raising its slice's revision, and return the value kept.

        The write is checked before the transaction begins, so a refused one
        takes no lock; its revision is read and written under the lock.
        """

        _set(
            slice_id,
            key,
            value,
            revision=1,
            written_by=written_by,
            written_at=written_at,
            compartments=compartments,
            sensitivity=sensitivity,
        )

        with self._database.transaction(lock="context_writes") as session:
            write = _set(
                slice_id,
                key,
                value,
                revision=_revision(session, slice_id) + 1,
                written_by=written_by,
                written_at=written_at,
                compartments=compartments,
                sensitivity=sensitivity,
            )
            kept = ContextValue.of(write)
            _insert_write(session, write)
            session.execute(
                """
                INSERT INTO context_values (slice, key, revision, document)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (slice, key) DO UPDATE SET
                    revision = excluded.revision,
                    document = excluded.document
                """,
                (slice_id, key, kept.revision, kept.model_dump_json()),
            )

        return kept

    def unset_value(
        self,
        slice_id: str,
        key: str,
        *,
        written_by: ContextWriter,
        written_at: datetime,
    ) -> ContextWrite | None:
        """Remove a key's value, raising its slice's revision, and return the unset kept."""

        _checked(slice_id, key)

        with self._database.transaction(lock="context_writes") as session:
            held = session.fetchone(
                "SELECT document FROM context_values WHERE slice = ? AND key = ?",
                (slice_id, key),
            )

            if held is None:
                return None

            write = _unset(
                ContextValue.model_validate_json(_document(held)),
                revision=_revision(session, slice_id) + 1,
                written_by=written_by,
                written_at=written_at,
            )
            _insert_write(session, write)
            session.execute(
                "DELETE FROM context_values WHERE slice = ? AND key = ?",
                (slice_id, key),
            )

        return write

    def value(
        self,
        slice_id: str,
        key: str,
    ) -> ContextValue | None:
        """Return a key's value, or None when it has none."""

        _checked(slice_id, key)

        with self._database.transaction(read_only=True) as session:
            row = session.fetchone(
                "SELECT document FROM context_values WHERE slice = ? AND key = ?",
                (slice_id, key),
            )

        return None if row is None else ContextValue.model_validate_json(_document(row))

    def values(
        self,
        slice_id: str,
    ) -> tuple[ContextValue, ...]:
        """Return every value of a slice, by key."""

        _checked(slice_id)

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                "SELECT document FROM context_values WHERE slice = ?",
                (slice_id,),
            )

        return tuple(
            sorted(
                (ContextValue.model_validate_json(_document(row)) for row in rows),
                key=lambda value: value.key,
            )
        )

    def history(
        self,
        slice_id: str,
        *,
        key: str | None = None,
    ) -> tuple[ContextWrite, ...]:
        """Return every write to a slice, or to one key of it, oldest first."""

        _checked(slice_id, key)
        rows: Sequence[Row]

        with self._database.transaction(read_only=True) as session:
            if key is None:
                rows = session.fetchall(
                    "SELECT document FROM context_writes WHERE slice = ? ORDER BY revision",
                    (slice_id,),
                )
            else:
                rows = session.fetchall(
                    "SELECT document FROM context_writes WHERE slice = ? AND key = ? "
                    "ORDER BY revision",
                    (slice_id, key),
                )

        return tuple(ContextWrite.model_validate_json(_document(row)) for row in rows)

    def fold(
        self,
        slice_id: str,
        *,
        through: int,
    ) -> tuple[ContextWrite, ...]:
        """Remove each write up to `through` that a later write superseded; return those removed."""

        _checked(slice_id)

        with self._database.transaction(lock="context_writes") as session:
            rows = session.fetchall(
                "SELECT document FROM context_writes WHERE slice = ? ORDER BY revision",
                (slice_id,),
            )
            removed = superseded(
                [ContextWrite.model_validate_json(_document(row)) for row in rows], through
            )

            for write in removed:
                session.execute(
                    "DELETE FROM context_writes WHERE slice = ? AND revision = ?",
                    (slice_id, write.revision),
                )

        return removed


class SQLiteContextRepository(SqlContextRepository):
    """Keep a mutable context in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


__all__ = [
    "CONTEXT_TABLES",
    "ContextRepository",
    "InMemoryContextRepository",
    "SQLiteContextRepository",
    "SqlContextRepository",
    "superseded",
]
