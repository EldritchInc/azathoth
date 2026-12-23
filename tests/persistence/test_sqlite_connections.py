"""Tests that each thread keeps one SQLite connection and lets go of it when it must.

A thread runs each of its transactions on one connection, read-only ones
included, which leave it writable, shared by every database on the file; a
transaction begun inside another's gets one of its own for its length.
Each thread has its own. `close()`
closes them all, every other database's on the same file too, and leaves
nothing in the write-ahead log, as does a thread that ended, and the last
database on a file no longer used, once the process next opens or uses
one. A process forked from one that held a connection opens its own.
"""

import gc
import os
import shutil
import sqlite3
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from azathoth.persistence import ReadOnlyTransactionError
from azathoth.persistence.sqlite import SQLiteDatabase

CONNECT: Callable[..., sqlite3.Connection] = sqlite3.connect
"""SQLite's own connect, which the tests' own reads use, uncounted."""


@pytest.fixture
def opened(
    monkeypatch: pytest.MonkeyPatch,
) -> list[str]:
    """Count each connection SQLite opens, by the file it opens."""

    seen: list[str] = []

    def counting(
        database: Any,
        *arguments: Any,
        **keywords: Any,
    ) -> sqlite3.Connection:
        seen.append(str(database))

        return CONNECT(database, *arguments, **keywords)

    monkeypatch.setattr("azathoth.persistence.sqlite.sqlite3.connect", counting)

    return seen


@pytest.fixture
def database(
    tmp_path: Path,
) -> Iterator[SQLiteDatabase]:
    """Return a database on a file in the test's directory with one table, closed after."""

    opened = SQLiteDatabase(tmp_path / "held.db")

    with opened.transaction() as session:
        session.execute("CREATE TABLE things (number INTEGER PRIMARY KEY)")

    yield opened

    opened.close()


def insert(
    database: SQLiteDatabase,
    number: int,
) -> None:
    """Keep one row."""

    with database.transaction() as session:
        session.execute("INSERT INTO things (number) VALUES (?)", (number,))


def numbers(
    path: Path,
) -> list[int]:
    """Return the rows of a file as a fresh connection reads them."""

    with CONNECT(path) as connection:
        rows = connection.execute("SELECT number FROM things ORDER BY number").fetchall()

    connection.close()

    return [row[0] for row in rows]


def write_ahead_log(
    database: SQLiteDatabase,
) -> Path:
    """Return the path of a database's write-ahead log."""

    return database.path.with_name(f"{database.path.name}-wal")


def in_a_thread(
    work: Callable[[], None],
) -> None:
    """Run some work on a thread of its own, to its end."""

    thread = threading.Thread(target=work)
    thread.start()
    thread.join()


def test_a_thread_runs_every_transaction_on_one_connection(
    opened: list[str],
    database: SQLiteDatabase,
) -> None:
    for number in range(5):
        insert(database, number)

    with database.transaction(read_only=True) as session:
        assert session.fetchone("SELECT COUNT(*) FROM things") == (5,)

    insert(database, 5)

    assert opened == [str(database.path)]
    assert database.connections() == 1


def test_a_read_only_transaction_leaves_its_connection_writable(
    database: SQLiteDatabase,
) -> None:
    with pytest.raises(ReadOnlyTransactionError), database.transaction(read_only=True) as session:
        session.execute("INSERT INTO things (number) VALUES (1)")

    insert(database, 2)

    assert numbers(database.path) == [2]
    assert database.connections() == 1


def test_each_thread_has_its_own_connection(
    opened: list[str],
    database: SQLiteDatabase,
) -> None:
    insert(database, 1)

    worker = threading.Thread(target=lambda: insert(database, 2))
    held = threading.Event()
    done = threading.Event()

    def holding() -> None:
        insert(database, 3)
        held.set()
        done.wait()

    keeper = threading.Thread(target=holding)
    keeper.start()
    held.wait()
    worker.start()
    worker.join()

    assert database.connections() == 2
    assert len(opened) == 3

    done.set()
    keeper.join()


def test_closing_closes_every_connection_and_leaves_nothing_in_the_log(
    database: SQLiteDatabase,
    tmp_path: Path,
) -> None:
    insert(database, 1)
    in_a_thread(lambda: insert(database, 2))

    database.close()

    assert database.connections() == 0
    assert not write_ahead_log(database).exists()

    copy = tmp_path / "copy.db"
    shutil.copyfile(database.path, copy)

    assert numbers(copy) == [1, 2]


def test_closing_one_database_on_a_file_closes_every_other_on_it(
    database: SQLiteDatabase,
) -> None:
    other = SQLiteDatabase(database.path)
    insert(other, 1)
    insert(database, 2)

    database.close()

    assert other.connections() == 0
    assert not write_ahead_log(database).exists()

    insert(other, 3)

    assert numbers(database.path) == [1, 2, 3]
    other.close()


def test_a_closed_database_opens_again_when_it_is_next_used(
    opened: list[str],
    database: SQLiteDatabase,
) -> None:
    insert(database, 1)
    database.close()
    insert(database, 2)

    assert len(opened) == 2
    assert numbers(database.path) == [1, 2]


def test_a_database_no_longer_used_closes_its_connections_once_another_is_opened(
    tmp_path: Path,
) -> None:
    forgotten = SQLiteDatabase(tmp_path / "forgotten.db")

    with forgotten.transaction() as session:
        session.execute("CREATE TABLE things (number INTEGER PRIMARY KEY)")

    insert(forgotten, 1)
    log = write_ahead_log(forgotten)

    assert log.exists()

    del forgotten
    gc.collect()
    SQLiteDatabase(tmp_path / "next.db").close()

    assert not log.exists()
    assert numbers(tmp_path / "forgotten.db") == [1]


def test_a_thread_that_ended_closes_its_connection(
    database: SQLiteDatabase,
) -> None:
    assert database.connections() == 1

    in_a_thread(lambda: insert(database, 1))
    database_alone = database.connections()
    database.close()

    assert database_alone == 1
    assert not write_ahead_log(database).exists()


def test_a_failed_transaction_rolls_back_and_keeps_its_connection(
    opened: list[str],
    database: SQLiteDatabase,
) -> None:
    with pytest.raises(RuntimeError), database.transaction() as session:
        session.execute("INSERT INTO things (number) VALUES (1)")
        raise RuntimeError("stopped")

    insert(database, 2)

    assert numbers(database.path) == [2]
    assert len(opened) == 1


def test_a_block_that_ends_its_own_transaction_fails_and_its_connection_carries_on(
    opened: list[str],
    database: SQLiteDatabase,
) -> None:
    with pytest.raises(sqlite3.Error), database.transaction() as session:
        session.execute("INSERT INTO things (number) VALUES (1)")
        session.execute("ROLLBACK")
        session.execute("BEGIN")
        session.execute("INSERT INTO things (number) VALUES (2)")
        session.execute("COMMIT")
        session.execute("ROLLBACK")

    insert(database, 3)

    assert numbers(database.path) == [2, 3]
    assert len(opened) == 1


@pytest.mark.skipif(not hasattr(os, "fork"), reason="Only POSIX forks a process.")
def test_a_forked_process_opens_its_own_connection_and_leaves_its_parents(
    database: SQLiteDatabase,
) -> None:
    insert(database, 1)

    child = os.fork()

    if child == 0:  # pragma: no cover - the child reports by its exit status
        try:
            insert(database, 2)
            ok = database.connections() == 1
        except BaseException:
            ok = False

        os._exit(0 if ok else 1)

    _, status = os.waitpid(child, 0)
    insert(database, 3)

    assert os.waitstatus_to_exitcode(status) == 0
    assert numbers(database.path) == [1, 2, 3]


def test_closing_waits_for_another_threads_transaction_to_end(
    database: SQLiteDatabase,
) -> None:
    inside = threading.Event()
    finish = threading.Event()

    def writing() -> None:
        with database.transaction() as session:
            session.execute("INSERT INTO things (number) VALUES (1)")
            inside.set()
            finish.wait()
            session.execute("INSERT INTO things (number) VALUES (2)")

    writer = threading.Thread(target=writing)
    writer.start()
    inside.wait()

    closer = threading.Thread(target=database.close)
    closer.start()
    closer.join(timeout=0.2)
    waited = closer.is_alive()

    finish.set()
    writer.join()
    closer.join()

    assert waited
    assert numbers(database.path) == [1, 2]
    assert database.connections() == 0


def test_closing_inside_a_transaction_closes_its_connection_when_it_ends(
    opened: list[str],
    database: SQLiteDatabase,
) -> None:
    with database.transaction() as session:
        session.execute("INSERT INTO things (number) VALUES (1)")
        SQLiteDatabase(database.path).close()
        session.execute("INSERT INTO things (number) VALUES (2)")

    assert database.connections() == 0
    assert numbers(database.path) == [1, 2]

    insert(database, 3)

    assert len(opened) == 2


def test_every_database_on_a_file_shares_a_threads_connection(
    opened: list[str],
    database: SQLiteDatabase,
) -> None:
    others = [SQLiteDatabase(database.path) for _ in range(30)]

    for number, other in enumerate(others):
        insert(other, number)

    assert database.connections() == 1
    assert len(opened) == 1


def test_a_transaction_inside_another_databases_on_the_file_has_a_connection_of_its_own(
    opened: list[str],
    database: SQLiteDatabase,
) -> None:
    insert(database, 1)
    reader = SQLiteDatabase(database.path)

    with database.transaction() as session:
        session.execute("INSERT INTO things (number) VALUES (2)")

        with reader.transaction(read_only=True) as inner:
            seen = inner.fetchall("SELECT number FROM things ORDER BY number")

    assert seen == [(1,)]
    assert numbers(database.path) == [1, 2]
    assert len(opened) == 2
    assert database.connections() == 1


def test_the_last_database_on_a_file_no_longer_used_closes_its_connections(
    tmp_path: Path,
) -> None:
    path = tmp_path / "shared.db"
    first = SQLiteDatabase(path)

    with first.transaction() as session:
        session.execute("CREATE TABLE things (number INTEGER PRIMARY KEY)")

    second = SQLiteDatabase(path)
    insert(second, 1)
    log = path.with_name("shared.db-wal")

    del first
    gc.collect()

    assert second.connections() == 1
    assert log.exists()

    del second
    gc.collect()
    SQLiteDatabase(tmp_path / "next.db").close()

    assert not log.exists()
