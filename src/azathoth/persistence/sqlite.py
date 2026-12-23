"""SQLite, the database Azathoth keeps by default (ADR 0102)."""

import os
import sqlite3
import threading
import weakref
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Final

from azathoth.persistence.database import (
    READ_ONLY_LOCK_MESSAGE,
    InitializationOutcome,
    Parameter,
    Row,
    Table,
    run_backfills,
)
from azathoth.persistence.dialect import Dialect, identifier, render
from azathoth.persistence.errors import (
    IntegrityError,
    NestedTransactionError,
    ReadOnlyTransactionError,
)
from azathoth.persistence.location import SQLiteLocation

BUSY_TIMEOUT_SECONDS: Final = 30.0
"""How long a transaction waits for another process's to commit before it gives up."""

JOURNAL_MODE: Final = "wal"
"""The journal mode a file is put in, so readers carry on while a writer commits."""

READ_ONLY_ERROR_NAME: Final = "SQLITE_READONLY"
"""The SQLite error a write under `PRAGMA query_only` raises."""

_INHERITED: Final[list[sqlite3.Connection]] = []
"""Connections a forked process inherited, kept so that it never closes its parent's."""

_FILES: Final[dict[Path, "_File"]] = {}
"""The files this process has databases on, each with the connections it holds to it."""

_FILES_LOCK: Final = threading.Lock()
"""What keeps two threads from changing `_FILES` at once."""

_DEPARTED: Final[list[Path]] = []
"""The files of databases no longer used, each once for each such database, yet to be counted.

A database's finalizer only adds its file here: a finalizer may run in the
middle of any code, holding any lock, so it takes none. The next database
opened, or the next transaction begun, counts them.
"""


def _close_owned(
    connection: sqlite3.Connection,
    pid: int,
) -> None:
    """Close a connection this process opened; keep, unused, one a forked process inherited."""

    if os.getpid() == pid:
        connection.close()
    else:
        _INHERITED.append(connection)


class _Held:
    """One thread's connection to one file, with the process and the thread it was opened in.

    The connection is closed when it is released, or when the thread that
    held it ends and nothing holds it any more. Its thread holds `lock` for
    the length of each transaction, so another thread closes it only
    between transactions: SQLite must never have a connection closed under
    a statement it is running.
    """

    def __init__(
        self,
        connection: sqlite3.Connection,
    ) -> None:
        self.connection = connection
        self.pid = os.getpid()
        self.thread = threading.get_ident()
        self.lock = threading.Lock()
        self.pending = False
        self._closing = weakref.finalize(self, _close_owned, connection, self.pid)

    @property
    def closed(
        self,
    ) -> bool:
        """Return whether the connection was released."""

        return not self._closing.alive

    def release(
        self,
    ) -> None:
        """Close the connection, unless it is a parent process's, which is kept and never used."""

        self._closing()

    def release_between_transactions(
        self,
    ) -> None:
        """Close the connection once no transaction is running on it.

        Its own thread, in a transaction, leaves it to be closed when the
        transaction ends; any other thread waits for the transaction to end.
        A forked process never waits on its parent's, which it keeps unused.
        """

        if self.pid != os.getpid():
            self.release()
            return

        if self.thread == threading.get_ident():
            if self.lock.locked():
                self.pending = True
            else:
                self.release()

            return

        with self.lock:
            self.release()


class _File:
    """The connections this process's threads hold to one file, and how many databases use it.

    Every database on the file shares them, one a thread. When the last
    database on the file is no longer used, its connections are closed.
    """

    def __init__(
        self,
    ) -> None:
        self.threads = threading.local()
        self.held: weakref.WeakSet[_Held] = weakref.WeakSet()
        self.lock = threading.Lock()
        self.users = 0

    def release_all(
        self,
    ) -> None:
        """Close every connection to the file, each between its transactions."""

        with self.lock:
            every = list(self.held)
            self.held.clear()

        for each in every:
            each.release_between_transactions()


def _using(
    path: Path,
) -> _File:
    """Return the file at a path, counting one more database that uses it."""

    _settle()

    with _FILES_LOCK:
        file = _FILES.get(path)

        if file is None:
            file = _FILES[path] = _File()

        file.users += 1

        return file


def _left(
    path: Path,
) -> None:
    """Note that a database on a file is no longer used; `_settle` counts it."""

    _DEPARTED.append(path)


def _settle() -> None:
    """Count the databases no longer used, and close the connections to files none uses."""

    if not _DEPARTED:
        return

    unused: list[_File] = []

    with _FILES_LOCK:
        while _DEPARTED:
            path = _DEPARTED.pop()
            file = _FILES.get(path)

            if file is None:
                continue

            file.users -= 1

            if file.users <= 0:
                del _FILES[path]
                unused.append(file)

    for file in unused:
        file.release_all()


def bound(
    parameters: Sequence[Parameter],
) -> tuple[Parameter, ...]:
    """Return statement parameters as either database binds them.

    A boolean is bound as the integer 0 or 1, which is what an `INTEGER`
    column holds in both.
    """

    return tuple(int(value) if isinstance(value, bool) else value for value in parameters)


class SQLiteSession:
    """The statements of one SQLite transaction."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        read_only: bool = False,
    ) -> None:
        self._connection = connection
        self._read_only = read_only

    def execute(
        self,
        statement: str,
        parameters: Sequence[Parameter] = (),
    ) -> int:
        return self._cursor(statement, parameters).rowcount

    def fetchone(
        self,
        statement: str,
        parameters: Sequence[Parameter] = (),
    ) -> Row | None:
        row = self._cursor(statement, parameters).fetchone()

        return None if row is None else tuple(row)

    def fetchall(
        self,
        statement: str,
        parameters: Sequence[Parameter] = (),
    ) -> list[Row]:
        return [tuple(row) for row in self._cursor(statement, parameters).fetchall()]

    def _cursor(
        self,
        statement: str,
        parameters: Sequence[Parameter],
    ) -> sqlite3.Cursor:
        try:
            return self._connection.execute(
                render(statement, Dialect.SQLITE),
                bound(parameters),
            )
        except sqlite3.IntegrityError as exc:
            raise IntegrityError(str(exc)) from exc
        except sqlite3.OperationalError as exc:
            if self._read_only and exc.sqlite_errorname == READ_ONLY_ERROR_NAME:
                raise ReadOnlyTransactionError(str(exc)) from exc

            raise


class SQLiteDatabase:
    """An SQLite file, opened once by each thread that uses it.

    Each thread keeps one connection to the file, shared by every database
    on it, and runs each of its transactions on it, so a transaction does
    not pay to open the file; one begun inside another database's on the
    same thread is given a connection of its own for its length. `close()`
    closes every connection this process holds to the file, each between
    its transactions. A connection is closed too when its thread ends, and
    a file's connections are when no database on it is used any more, once
    the process next opens a database or begins a transaction. A process
    forked from one that held a connection opens its own and never touches
    its parent's. A file is copied, moved or replaced only once the
    databases on it are closed: until then, what was last committed may
    still be in its write-ahead log, which SQLite names by the file's path.

    The file is put in WAL mode the first time it is opened, which it then
    keeps: readers see what was committed when they began reading, and
    carry on while a writer writes and commits.

    Every transaction that may write begins immediately, taking the file's
    write lock, and waits up to `BUSY_TIMEOUT_SECONDS` for another
    process's transaction to commit. A transaction that began deferred and
    then wrote could be refused at once, without waiting, whenever another
    process was writing, so processes that share a file, such as the
    children of one map (ADR 0106), would fail each other. Taking the lock
    first serializes them instead.

    A read-only transaction begins deferred, under `PRAGMA query_only`, and
    takes no write lock, so it never waits for a writer and a writer never
    waits for it. Its connection is writable again once it ends.

    A transaction begun inside another on the same thread is refused: it
    would need a second connection, which waits for the first's write lock.
    A connection whose transaction could not be rolled back is closed, and
    the thread's next transaction opens another.
    """

    def __init__(
        self,
        path: str | Path,
    ) -> None:
        self._location = SQLiteLocation(path=Path(path))
        key = Path(os.path.abspath(path))
        self._file = _using(key)
        self._journal_set = False
        self._journal_lock = threading.Lock()
        self._inside = threading.local()
        self._finalizer = weakref.finalize(self, _left, key)

    @property
    def dialect(
        self,
    ) -> Dialect:
        return Dialect.SQLITE

    @property
    def location(
        self,
    ) -> SQLiteLocation:
        return self._location

    @property
    def path(
        self,
    ) -> Path:
        """Return the database file's path."""

        return self._location.path

    def transaction(
        self,
        *,
        lock: str | None = None,
        read_only: bool = False,
    ) -> AbstractContextManager[SQLiteSession]:
        """Run a block as one transaction.

        Every transaction that may write takes `BEGIN IMMEDIATE`, which in
        SQLite locks the whole file for writing, so a lock names a table
        only to check it. A read-only transaction takes `BEGIN`, deferred.

        Raises:
            NestedTransactionError: A transaction of this database is
                already in progress on this thread.
            ValueError: Both `lock` and `read_only` were given.
        """

        if lock is not None:
            if read_only:
                raise ValueError(READ_ONLY_LOCK_MESSAGE)

            identifier(lock)

        return self._transaction(read_only=read_only)

    @contextmanager
    def _transaction(
        self,
        *,
        read_only: bool,
    ) -> Iterator[SQLiteSession]:
        if getattr(self._inside, "active", False):
            raise NestedTransactionError()

        self._inside.active = True

        try:
            with self._connected(read_only=read_only) as session:
                yield session
        finally:
            self._inside.active = False

    def connections(
        self,
    ) -> int:
        """Return how many connections to the file this process's threads hold open."""

        _settle()

        with self._file.lock:
            return sum(1 for each in self._file.held if each.pid == os.getpid() and not each.closed)

    def _open(
        self,
    ) -> _Held:
        """Open a connection to the file."""

        return _Held(
            sqlite3.connect(
                self._location.path,
                isolation_level=None,
                timeout=BUSY_TIMEOUT_SECONDS,
                check_same_thread=False,
            )
        )

    def _connection(
        self,
    ) -> tuple[_Held, bool]:
        """Return a connection for this thread's transaction, and whether it is the thread's own.

        A thread shares one connection to the file with every database on
        it. A thread whose connection is in a transaction already, begun
        through another database on the file, is given one of its own for
        this transaction alone, which is closed when it ends.
        """

        _settle()
        file = self._file
        held: _Held | None = getattr(file.threads, "held", None)

        if held is not None and (held.closed or held.pid != os.getpid()):
            self._forget(held)
            held = None

        if held is not None and held.lock.locked():
            return self._open(), False

        if held is None:
            held = self._open()
            file.threads.held = held

            with file.lock:
                file.held.add(held)

        return held, True

    def _forget(
        self,
        held: _Held,
    ) -> None:
        """Close one of this thread's connections, so its next transaction opens another."""

        file = self._file

        if getattr(file.threads, "held", None) is held:
            file.threads.held = None

        with file.lock:
            file.held.discard(held)

        held.release()

    @contextmanager
    def _connected(
        self,
        *,
        read_only: bool,
    ) -> Iterator[SQLiteSession]:
        while True:
            held, shared = self._connection()
            held.lock.acquire()

            if not held.closed:
                break

            held.lock.release()

        connection = held.connection

        try:
            self._set_journal(connection)

            if read_only:
                connection.execute("PRAGMA query_only = ON")
                connection.execute("BEGIN")
            else:
                connection.execute("BEGIN IMMEDIATE")

            try:
                yield SQLiteSession(connection, read_only=read_only)
            except BaseException:
                connection.execute("ROLLBACK")
                raise

            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                self._forget(held)

            raise
        finally:
            try:
                if read_only and not held.closed:
                    connection.execute("PRAGMA query_only = OFF")
            finally:
                held.lock.release()

            if held.pending or not shared:
                self._forget(held)

    def _set_journal(
        self,
        connection: sqlite3.Connection,
    ) -> None:
        """Put the file in WAL mode, once for this database.

        The mode is kept in the file, so this changes nothing after the
        first time. When another process holds the file and it cannot be
        changed now, or its filesystem cannot keep a WAL, the transaction
        goes ahead in the mode the file has, and the next one tries again.
        """

        if self._journal_set:
            return

        #
        # Two threads may both find the mode unset; setting it twice changes
        # nothing, and the lock keeps them from changing it at once.
        #
        with self._journal_lock:
            try:
                row = connection.execute(f"PRAGMA journal_mode = {JOURNAL_MODE}").fetchone()
            except sqlite3.OperationalError:
                return

            self._journal_set = row is not None and str(row[0]).lower() == JOURNAL_MODE

    def prepare(
        self,
        tables: Sequence[Table],
    ) -> None:
        """Create the tables that are missing, as SQLite repositories always have."""

        self.initialize(tables)

    def initialize(
        self,
        tables: Sequence[Table],
    ) -> InitializationOutcome:
        """Create every table that is missing, then run every backfill."""

        with self.transaction() as session:
            existing = {
                row[0]
                for row in session.fetchall("SELECT name FROM sqlite_master WHERE type = 'table'")
            }

            missing = [table for table in tables if table.name not in existing]

            for table in tables:
                for statement in table.statements:
                    session.execute(statement)

            run_backfills(session, tables)

        return InitializationOutcome.CREATED if missing else InitializationOutcome.CURRENT

    def close(
        self,
    ) -> None:
        """Close every connection this process holds to the file; a later transaction opens one.

        Once every database on a file is closed, nothing of it is left in
        its write-ahead log, and the file may be copied, moved or replaced.
        """

        self._file.release_all()


__all__ = [
    "BUSY_TIMEOUT_SECONDS",
    "JOURNAL_MODE",
    "SQLiteDatabase",
    "SQLiteSession",
    "bound",
]
