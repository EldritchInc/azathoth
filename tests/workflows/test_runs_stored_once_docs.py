"""Tests that ADR 0160, the READMEs and the changelog say how runs are stored once.

Each document quotes what `run compact`, `run prune` and `init` say
exactly, and names the numbers the code uses: the batch size, the journals
whose logs are kept, and the replay slots pruning leaves alone.
"""

import re
from pathlib import Path

from azathoth.cli.parsing.targets import NEVER_ON_A_REMOTE
from azathoth.cli.run_compaction import ALREADY_STORED_ONCE, stored_whole_notice
from azathoth.prompting import MAXIMUM_REPLAY_SLOTS
from azathoth.workflows.run_compaction import DEFAULT_BATCH_SIZE, StoredWhole
from azathoth.workflows.run_pruning import DEFAULT_PRUNE_BATCH_SIZE
from azathoth.workflows.run_storage import LOG_PREFIX_KEY
from azathoth.workflows.sql_run_journal_repository import LOGS_KEPT

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0160-store-a-runs-context-once.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0160-store-a-runs-context-once.md"
)

CLI = ROOT / "src" / "azathoth" / "cli" / "README.md"

WORKFLOWS = ROOT / "src" / "azathoth" / "workflows" / "README.md"

CHANGELOG = ROOT / "CHANGELOG.md"

NOTICE = stored_whole_notice(StoredWhole(runs=3, journals=2))


def flat(
    document: Path,
) -> str:
    """Return a document with its lines joined, as prose reads across them."""

    return re.sub(r"\s+", " ", document.read_text(encoding="utf-8"))


def unreleased() -> str:
    """Return the changelog's entry for the release under way, its lines joined."""

    entry = CHANGELOG.read_text(encoding="utf-8").split("\n## Unreleased\n", 1)[1]

    return re.sub(r"\s+", " ", entry.split("\n## ", 1)[0])


def test_the_decision_is_accepted_indexed_and_amends_the_two_it_says() -> None:
    assert "\n- Status: Accepted\n" in ADR.read_text(encoding="utf-8")
    assert "(0160-store-a-runs-context-once.md)" in (ADRS / "README.md").read_text(encoding="utf-8")

    for amended in (
        "0102-keep-durable-state-in-postgresql.md",
        "0105-resume-interrupted-runs-from-a-journal.md",
    ):
        status = next(
            line
            for line in (ADRS / amended).read_text(encoding="utf-8").splitlines()
            if line.startswith("- Status:")
        )

        assert status.endswith(", ADR 0160"), amended

    assert "This amends ADR 0102, whose runs were stored whole" in flat(ADR)


def test_the_decision_names_what_the_code_does() -> None:
    decision = flat(ADR)

    assert f'{{"{LOG_PREFIX_KEY}": k, "events": [...]}}' in decision
    assert f"the last {LOGS_KEPT} journals" in decision
    assert f"`--batch-size`, {DEFAULT_BATCH_SIZE} by default" in decision
    assert f"the latest {MAXIMUM_REPLAY_SLOTS} answers" in decision
    assert DEFAULT_PRUNE_BATCH_SIZE == DEFAULT_BATCH_SIZE
    assert f'"{NOTICE}"' in decision


def test_the_decision_names_each_command_that_never_runs_on_a_remote() -> None:
    decision = flat(ADR)

    for command in ("run compact", "run prune"):
        assert f"`{command}`" in decision or f"`azathoth {command}" in decision
        assert NEVER_ON_A_REMOTE[command] in decision

    assert "now sixteen" in decision


def test_the_command_line_quotes_what_each_command_says() -> None:
    readme = flat(CLI)

    assert NOTICE is not None
    assert NOTICE in readme
    assert ALREADY_STORED_ONCE in readme
    assert "Unable to compact the runs in <DATABASE>: <ERROR>" in readme
    assert "Runs: 230 of 230 stored once." in readme
    assert "Journals: 12 of 12 stored once." in readme
    assert "Removed 120 runs that finished before 2026-11-01T00:00:00+00:00." in readme
    assert (
        "Kept 14 that production, a benchmark, an experiment, feedback or replay still "
        "names, with the runs they started or were started by."
    ) in readme
    assert f"the latest {MAXIMUM_REPLAY_SLOTS} answers" in readme
    assert f"{DEFAULT_BATCH_SIZE} by default" in readme


def test_the_workflows_readme_names_the_modules_that_store_runs() -> None:
    readme = flat(WORKFLOWS)

    for name in (
        "store_run",
        "read_run",
        "store_journal_entry",
        "read_journal_entry",
        "stored_whole",
        "compact_runs",
        "compact_journals",
        "plan_pruning",
    ):
        assert f"`{name}`" in readme, name


def test_the_changelog_says_what_1_8_stores_and_removes() -> None:
    entry = unreleased()

    assert f"[ADR 0160]({ADR_URL})" in entry
    assert "9,592 KiB" in entry
    assert "359 KiB" in entry
    assert NOTICE is not None
    assert NOTICE in entry
    assert "`azathoth run prune --before <DATE_OR_TIME>`" in entry
    assert "Azathoth 1.7 cannot read the runs 1.8 stores." in entry
