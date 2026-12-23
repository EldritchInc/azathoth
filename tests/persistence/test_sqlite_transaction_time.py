"""Tests that time SQLite transactions, and report what one costs where the suite runs.

A transaction that writes and one that only reads are each run many times
on a file in the test's own directory, and the median of each is reported
after the run, beside its slowest tests. Nothing fails on a number: a
runner's disk decides what a transaction costs, and the report is there so
a change to how transactions open can be seen in CI's own log.
"""

from collections.abc import Callable
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Literal

import pytest

from azathoth.persistence.sqlite import SQLiteDatabase, SQLiteSession
from tests.conftest import TIMING_PREFIX, pytest_terminal_summary, timing_lines

TRANSACTIONS = 200
"""How many of each transaction are timed."""


def timed(
    database: SQLiteDatabase,
    block: Callable[[SQLiteSession, int], object],
    *,
    read_only: bool = False,
) -> list[float]:
    """Return how long each of `TRANSACTIONS` transactions running `block` took, in seconds."""

    seconds: list[float] = []

    for number in range(TRANSACTIONS):
        started = perf_counter()

        with database.transaction(read_only=read_only) as session:
            block(session, number)

        seconds.append(perf_counter() - started)

    return seconds


def milliseconds(
    seconds: list[float],
) -> float:
    """Return the median of some durations in seconds, in milliseconds to a microsecond."""

    return round(median(seconds) * 1000, 3)


def test_sqlite_transactions_are_timed_and_reported(
    tmp_path: Path,
    record_property: Callable[[str, object], None],
) -> None:
    database = SQLiteDatabase(tmp_path / "timed.db")

    with database.transaction() as session:
        session.execute("CREATE TABLE timed (number INTEGER PRIMARY KEY)")

    writes = timed(
        database,
        lambda session, number: session.execute("INSERT INTO timed (number) VALUES (?)", (number,)),
    )
    reads = timed(
        database,
        lambda session, number: session.fetchone(
            "SELECT number FROM timed WHERE number = ?", (number,)
        ),
        read_only=True,
    )

    with database.transaction(read_only=True) as session:
        assert session.fetchone("SELECT COUNT(*) FROM timed") == (TRANSACTIONS,)

    assert len(writes) == len(reads) == TRANSACTIONS

    record_property(f"{TIMING_PREFIX}SQLite write transaction, median ms", milliseconds(writes))
    record_property(f"{TIMING_PREFIX}SQLite read transaction, median ms", milliseconds(reads))


def test_only_properties_named_as_timings_are_reported() -> None:
    assert timing_lines(
        [
            (f"{TIMING_PREFIX}SQLite write transaction, median ms", 0.25),
            ("unrelated", "kept out"),
            (f"{TIMING_PREFIX}SQLite read transaction, median ms", 0.125),
        ]
    ) == [
        "SQLite write transaction, median ms: 0.25",
        "SQLite read transaction, median ms: 0.125",
    ]


class Reporter:
    """Stand in for pytest's terminal reporter: what the run passed, and what was written."""

    def __init__(
        self,
        passed: list[pytest.TestReport],
    ) -> None:
        self.stats: dict[str, list[pytest.TestReport]] = {"passed": passed}
        self.written: list[str] = []

    def section(
        self,
        title: str,
    ) -> None:
        self.written.append(f"= {title} =")

    def write_line(
        self,
        line: str,
    ) -> None:
        self.written.append(line)


def report(
    when: Literal["setup", "call", "teardown"],
    *properties: tuple[str, object],
) -> pytest.TestReport:
    """Return a passed test's report for one phase, carrying its recorded properties."""

    return pytest.TestReport(
        nodeid="tests/test_example.py::test_timed",
        location=("tests/test_example.py", 0, "test_timed"),
        keywords={},
        outcome="passed",
        longrepr=None,
        when=when,
        user_properties=list(properties),
    )


def test_the_timings_are_reported_after_the_run_once_each() -> None:
    timing = (f"{TIMING_PREFIX}one thing, median ms", 1.5)
    reporter = Reporter(
        [report("setup", timing), report("call", timing, ("other", 2)), report("teardown", timing)]
    )

    pytest_terminal_summary(reporter, 0, None)  # type: ignore[arg-type]

    assert reporter.written == ["= timings =", "one thing, median ms: 1.5"]


def test_a_run_without_timings_reports_none() -> None:
    reporter = Reporter([report("call", ("other", 2))])

    pytest_terminal_summary(reporter, 0, None)  # type: ignore[arg-type]

    assert reporter.written == []
