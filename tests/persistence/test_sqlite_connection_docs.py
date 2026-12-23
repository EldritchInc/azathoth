"""Tests that ADR 0173, the persistence README, the changelog and release validation agree.

Each says what the code and CI do: a connection for each thread, shared by
every database on a file; a transaction inside another database's on its
own connection; `close()` closing the file between transactions; a file
copied only once it is closed; and CI's Windows job unscanned, workers
stealing work, every job stopping after 25 minutes and reporting what a
transaction costs.
"""

import re
from pathlib import Path

from azathoth.persistence import NestedTransactionError
from azathoth.persistence.sqlite import BUSY_TIMEOUT_SECONDS, SQLiteDatabase
from tests.conftest import TIMING_PREFIX
from tests.container.test_workflows import job
from tests.persistence.test_sqlite_transaction_time import TRANSACTIONS

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0173-keep-an-sqlite-connection-for-each-thread.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0173-keep-an-sqlite-connection-for-each-thread.md"
)

README = ROOT / "src" / "azathoth" / "persistence" / "README.md"

VALIDATION = ROOT / "docs" / "release-validation.md"

CHANGELOG = ROOT / "CHANGELOG.md"


def flat(
    path: Path,
) -> str:
    """Return a document with its lines joined, as prose reads across them."""

    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def unreleased() -> str:
    """Return the changelog's unreleased entry, its lines joined."""

    entry = CHANGELOG.read_text(encoding="utf-8").split("\n## Unreleased\n", 1)[1]

    return re.sub(r"\s+", " ", entry.split("\n## ", 1)[0])


def test_the_decision_is_accepted_and_indexed() -> None:
    assert "- Status: Accepted\n" in ADR.read_text(encoding="utf-8")
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")


def test_the_decision_names_what_the_code_does() -> None:
    decision = flat(ADR)

    for named in (
        "`BEGIN IMMEDIATE`",
        "`query_only`",
        "`BUSY_TIMEOUT_SECONDS`",
        f"`{NestedTransactionError.__name__}`",
        f"`{SQLiteDatabase.__name__}`",
        "`close()`",
        "`--dist worksteal`",
        '"timings"',
    ):
        assert named in decision, named

    assert BUSY_TIMEOUT_SECONDS == 30.0
    assert "two hundred write transactions and two hundred read-only ones" in decision
    assert TRANSACTIONS == 200
    assert TIMING_PREFIX.startswith("timing")


def test_the_decision_matches_ci() -> None:
    tests = job("ci.yml", "tests")

    assert "    timeout-minutes: 25\n" in tests
    assert "--dist worksteal" in tests
    assert "Set-MpPreference -DisableRealtimeMonitoring $true" in tests
    assert "Every test job stops after 25 minutes." in flat(ADR)


def test_the_readme_says_how_a_thread_keeps_its_connection_and_links_the_decision() -> None:
    readme = flat(README)

    assert f"(../../../docs/adrs/{ADR.name})" in readme
    assert "Each thread keeps one connection to an SQLite file, shared by every" in readme
    assert "is given a connection of its own for its length" in readme
    assert "a file is copied, moved or replaced only once the instance on it is closed" in readme


def test_the_changelog_and_release_validation_say_the_same() -> None:
    entry = unreleased()
    validation = flat(VALIDATION)

    assert "### SQLite Connections" in entry
    assert f"[ADR 0173]({ADR_URL})" in entry
    assert "`--dist worksteal`" in entry
    assert "stops after 25 minutes" in entry
    assert "stops after 25 minutes" in validation
    assert "turns off Defender's real-time scanning" in validation
    assert "ADR 0173" in validation
