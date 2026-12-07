"""Tests of `azathoth run prune` (ADR 0160).

`run prune --before` removes the runs that finished before a date or a time
and that nothing still needs, and says how many it removed and how many it
kept. With `--dry-run` it says the same, and removes nothing.
"""

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from azathoth.cli import build_parser, main
from azathoth.cli.parsing.targets import NEVER_ON_A_REMOTE
from azathoth.persistence import SQLiteDatabase
from azathoth.persistence.repositories import SCHEMA_TABLES
from azathoth.workflows import SqlWorkflowRunRepository
from tests.cli.test_init import configure
from tests.persistence.test_run_pruning import finished, insert


@pytest.fixture
def database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> SQLiteDatabase:
    """Point the command line at a database with its schema in place."""

    path = configure(tmp_path / "azathoth.db", monkeypatch)
    database = SQLiteDatabase(path)
    database.initialize(SCHEMA_TABLES)

    return database


# Parsing


@pytest.mark.parametrize(
    ("given", "read"),
    [
        ("2026-11-15", datetime(2026, 11, 15, tzinfo=UTC)),
        ("2026-11-15T09:30:00", datetime(2026, 11, 15, 9, 30, tzinfo=UTC)),
        (
            "2026-11-15T09:30:00-05:00",
            datetime(2026, 11, 15, 9, 30, tzinfo=timezone(timedelta(hours=-5))),
        ),
    ],
)
def test_run_prune_reads_a_date_or_a_time(
    given: str,
    read: datetime,
) -> None:
    arguments = build_parser().parse_args(("run", "prune", "--before", given))

    assert arguments.run_prune_before == read
    assert arguments.run_prune_dry_run is False
    assert (
        build_parser()
        .parse_args(("run", "prune", "--before", given, "--dry-run"))
        .run_prune_dry_run
    )


def test_run_prune_needs_to_know_before_when(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as raised:
        main(("run", "prune"))

    assert raised.value.code == 2
    assert "--before" in capsys.readouterr().err


def test_run_prune_refuses_what_is_neither_a_date_nor_a_time(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as raised:
        main(("run", "prune", "--before", "last week"))

    assert raised.value.code == 2
    assert (
        "Expected a date, such as 2026-11-01, or a time, such as "
        "2026-11-01T09:00:00-05:00, not 'last week'."
    ) in capsys.readouterr().err


def test_run_prune_never_runs_on_a_remote() -> None:
    assert NEVER_ON_A_REMOTE["run prune"] == (
        "run prune removes runs from this machine's database, so it takes no --remote."
    )


# Pruning


def test_a_dry_run_says_what_it_would_remove_and_removes_nothing(
    database: SQLiteDatabase,
    capsys: pytest.CaptureFixture[str],
) -> None:
    old = finished(database, 1)

    assert main(("run", "prune", "--before", "2026-11-15", "--dry-run")) == 0
    assert capsys.readouterr().out == (
        "Would remove 1 run that finished before 2026-11-15T00:00:00+00:00.\n"
    )
    assert SqlWorkflowRunRepository(database).get(old.id) is not None


def test_run_prune_says_what_it_removed_and_what_it_kept(
    database: SQLiteDatabase,
    capsys: pytest.CaptureFixture[str],
) -> None:
    removed = [finished(database, day) for day in (1, 2)]
    kept = finished(database, 3)
    finished(database, 20)

    insert(
        database,
        "workflow_run_feedback",
        {"feedback_id": uuid4(), "run_id": kept.id, "disposition": "good", "payload": "{}"},
    )

    assert main(("run", "prune", "--before", "2026-11-15")) == 0
    assert capsys.readouterr().out == (
        "Removed 2 runs that finished before 2026-11-15T00:00:00+00:00.\n"
        "Kept 1 that production, a benchmark, an experiment, feedback or replay "
        "still names, with the runs it started or was started by.\n"
    )

    repository = SqlWorkflowRunRepository(database)

    assert [repository.get(run.id) for run in removed] == [None, None]
    assert repository.get(kept.id) is not None


def test_run_prune_with_nothing_to_remove_says_so(
    database: SQLiteDatabase,
    capsys: pytest.CaptureFixture[str],
) -> None:
    finished(database, 20)

    assert main(("run", "prune", "--before", "2026-11-15")) == 0
    assert capsys.readouterr().out == (
        "Removed 0 runs that finished before 2026-11-15T00:00:00+00:00.\n"
    )


def test_run_prune_says_what_it_could_not_do(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "azathoth.db").mkdir()
    configure(tmp_path / "azathoth.db", monkeypatch)

    assert main(("run", "prune", "--before", "2026-11-15")) == 1
    assert capsys.readouterr().err.startswith(
        f"Unable to prune the runs in {tmp_path / 'azathoth.db'}: "
    )
