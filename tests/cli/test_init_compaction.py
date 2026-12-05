"""Tests that `azathoth init` removes repeated provider model observations.

Azathoth 1.7.0 recorded a model observed unchanged again on every run, as its
fingerprint changed from one process to the next. `init` removes the repeats
once, says how many, and says nothing when there are none.
"""

from pathlib import Path

import pytest

from azathoth.cli import initialize_database
from azathoth.providers import SQLiteProviderModelObservationRepository
from tests.cli.test_init import configure
from tests.cli.test_tool_install_standard import ALREADY_INSTALLED, INSTALLED
from tests.providers.test_observation_compaction import observed, save_as_before


def test_init_removes_the_repeated_observations_and_says_how_many(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    database = configure(tmp_path / "azathoth.db", monkeypatch)
    repository = SQLiteProviderModelObservationRepository(database)
    repository.save(observed(hour=1))

    for hour in (2, 3, 4):
        save_as_before(database, observed(hour=hour))

    assert initialize_database() == 0
    assert capsys.readouterr().out == (
        f"Database: {database} (existing)\n"
        "Removed 3 repeated provider model observations.\n"
        f"{INSTALLED}"
    )
    assert len(repository.observations()) == 1


def test_one_repeat_is_named_in_the_singular(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    database = configure(tmp_path / "azathoth.db", monkeypatch)
    repository = SQLiteProviderModelObservationRepository(database)
    repository.save(observed(hour=1))
    save_as_before(database, observed(hour=2))

    assert initialize_database() == 0
    assert "Removed 1 repeated provider model observation.\n" in capsys.readouterr().out


def test_init_says_nothing_of_observations_when_none_repeat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    database = configure(tmp_path / "azathoth.db", monkeypatch)
    SQLiteProviderModelObservationRepository(database).save(observed(hour=1))

    assert initialize_database() == 0

    capsys.readouterr()

    assert initialize_database() == 0
    assert capsys.readouterr().out == f"Database: {database} (existing)\n{ALREADY_INSTALLED}"
