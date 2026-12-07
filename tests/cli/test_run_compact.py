"""Tests of `azathoth run compact`, and of what `init` says of runs stored whole (ADR 0160).

`run compact` stores every run and journal written before 1.8 once, a batch
at a time, and says how far it has come after each batch, so an interrupted
compaction shows what it finished and is picked up by running it again.
`init` says how many runs and journals are left to compact, and nothing when
none are.
"""

from pathlib import Path

import pytest

from azathoth.cli import build_parser, initialize_database, main
from azathoth.cli.parsing.targets import NEVER_ON_A_REMOTE
from azathoth.cli.run_compaction import (
    ALREADY_STORED_ONCE,
    stored_whole_notice,
)
from azathoth.persistence import SQLiteDatabase
from azathoth.persistence.repositories import SCHEMA_TABLES
from azathoth.workflows import SqlRunJournalRepository, SqlWorkflowRunRepository
from azathoth.workflows.run_compaction import DEFAULT_BATCH_SIZE, StoredWhole, stored_whole
from tests.cli.test_init import configure
from tests.cli.test_tool_install_standard import ALREADY_INSTALLED
from tests.persistence.test_run_compaction import append_whole, journal, save_whole
from tests.workflows.test_run_storage import chain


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


def stored_before_1_8(
    database: SQLiteDatabase,
    *,
    runs: int,
    journals: int,
) -> None:
    """Store runs and journals as 1.7 stored them, and one run and journal as 1.8 does."""

    for _ in range(runs):
        save_whole(database, chain(2))

    for _ in range(journals):
        for entry in journal(2):
            append_whole(database, entry)

    SqlWorkflowRunRepository(database).save(chain(2, SqlRunJournalRepository(database)))


# Parsing


def test_run_compact_takes_a_batch_size() -> None:
    assert build_parser().parse_args(("run", "compact")).run_compact_batch_size == (
        DEFAULT_BATCH_SIZE
    )
    assert (
        build_parser().parse_args(("run", "compact", "--batch-size", "5")).run_compact_batch_size
        == 5
    )


@pytest.mark.parametrize("size", ("0", "-1", "many"))
def test_run_compact_refuses_a_batch_size_that_is_not_positive(
    size: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as raised:
        main(("run", "compact", "--batch-size", size))

    assert raised.value.code == 2
    assert "Expected a positive integer" in capsys.readouterr().err


def test_run_compact_never_runs_on_a_remote() -> None:
    assert NEVER_ON_A_REMOTE["run compact"] == (
        "run compact rewrites this machine's database, so it takes no --remote."
    )


# Compacting


def test_run_compact_says_when_everything_is_stored_once(
    database: SQLiteDatabase,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stored_before_1_8(database, runs=0, journals=0)

    assert main(("run", "compact")) == 0
    assert capsys.readouterr().out == f"{ALREADY_STORED_ONCE}\n"


def test_run_compact_says_how_far_it_has_come_after_each_batch(
    database: SQLiteDatabase,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stored_before_1_8(database, runs=3, journals=2)

    assert main(("run", "compact", "--batch-size", "2")) == 0
    assert capsys.readouterr().out == (
        "Runs: 2 of 3 stored once.\nRuns: 3 of 3 stored once.\nJournals: 2 of 2 stored once.\n"
    )
    assert stored_whole(database) == StoredWhole(runs=0, journals=0)

    assert main(("run", "compact")) == 0
    assert capsys.readouterr().out == f"{ALREADY_STORED_ONCE}\n"


def test_run_compact_says_what_it_could_not_do(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "azathoth.db").mkdir()
    configure(tmp_path / "azathoth.db", monkeypatch)

    assert main(("run", "compact")) == 1
    assert capsys.readouterr().err.startswith(
        f"Unable to compact the runs in {tmp_path / 'azathoth.db'}: "
    )


# What init says


@pytest.mark.parametrize(
    ("left", "said"),
    [
        (
            StoredWhole(runs=3, journals=2),
            "3 runs and 2 journals were stored before 1.8; azathoth run compact stores each once.",
        ),
        (
            StoredWhole(runs=1, journals=1),
            "1 run and 1 journal were stored before 1.8; azathoth run compact stores each once.",
        ),
        (
            StoredWhole(runs=1, journals=0),
            "1 run was stored before 1.8; azathoth run compact stores each once.",
        ),
        (
            StoredWhole(runs=0, journals=4),
            "4 journals were stored before 1.8; azathoth run compact stores each once.",
        ),
        (StoredWhole(runs=0, journals=0), None),
    ],
)
def test_the_notice_names_what_is_left(
    left: StoredWhole,
    said: str | None,
) -> None:
    assert stored_whole_notice(left) == said


def test_init_says_how_many_runs_and_journals_are_left_to_compact(
    database: SQLiteDatabase,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stored_before_1_8(database, runs=2, journals=1)

    assert initialize_database() == 0

    out = capsys.readouterr().out

    assert (
        "2 runs and 1 journal were stored before 1.8; azathoth run compact stores each once.\n"
    ) in out


def test_init_says_nothing_of_runs_once_they_are_stored_once(
    database: SQLiteDatabase,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stored_before_1_8(database, runs=2, journals=1)

    assert main(("run", "compact")) == 0
    assert initialize_database() == 0

    capsys.readouterr()

    assert initialize_database() == 0
    assert capsys.readouterr().out.endswith(f"(existing)\n{ALREADY_INSTALLED}")
