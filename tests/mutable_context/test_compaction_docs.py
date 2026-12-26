"""Tests that ADR 0176, the READMEs and the changelog say how the mutable context is compacted.

Each names what the code does: the compactor's contract and where its
schemas are published, the tables a compaction is kept in, the action and
audit kinds a remote has and that compacting is of high privilege, what a
compaction records and how an attempt that comes to none is said, the
command that folds superseded writes and why it never runs on a remote,
and that pruning a tree removes its slice.
"""

import re
from pathlib import Path

from azathoth.cli.parsing.targets import NEVER_ON_A_REMOTE
from azathoth.mutable_context import (
    COMPACTION_TABLES,
    CompactionAttemptOutcome,
    ContextCompaction,
)
from azathoth.mutable_context.contracts import MAX_COMPACTION_WRITES, CompactInput, CompactOutput
from azathoth.remote import Action, AuditEventKind
from azathoth.remote.seams import HIGH_PRIVILEGE_ACTIONS
from azathoth.workflows.run_pruning import REMOVED_WITH_A_TREE

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0176-compact-the-mutable-context.md"

ADR_URL = "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0176-compact-the-mutable-context.md"

README_LINK = "[ADR 0176](../../../docs/adrs/0176-compact-the-mutable-context.md)"

READMES = tuple(
    ROOT / "src" / "azathoth" / package / "README.md"
    for package in ("api", "cli", "mutable_context")
)

CHANGELOG = ROOT / "CHANGELOG.md"

AUDITS = (
    AuditEventKind.CONTEXT_COMPACTOR_SET,
    AuditEventKind.CONTEXT_COMPACTOR_CLEARED,
    AuditEventKind.CONTEXT_COMPACTED,
)

CALLS = (
    "context.compactor",
    "context.set_compactor",
    "context.clear_compactor",
    "context.compact",
)


def flat(
    path: Path,
) -> str:
    """Return a document with its lines joined, as prose reads across them."""

    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def unreleased() -> str:
    """Return the changelog's unreleased entry, its lines joined."""

    entry = CHANGELOG.read_text(encoding="utf-8").split("\n## Unreleased\n", 1)[1]

    return re.sub(r"\s+", " ", entry.split("\n## ", 1)[0])


def status(
    path: Path,
) -> str:
    """Return a record's status line."""

    return next(
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("- Status:")
    )


def test_the_decision_is_accepted_indexed_and_amends_0127_and_0172() -> None:
    decision = flat(ADR)

    assert status(ADR) == "- Status: Accepted"
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")
    assert "This amends ADR 0127: seven actions are of high privilege, not six." in decision
    assert "This amends ADR 0172" in decision
    assert status(ADRS / "0127-the-remote-serves-the-service-api.md").endswith(
        ", ADR 0174, ADR 0176"
    )
    assert status(ADRS / "0172-give-a-step-the-memory-it-reads.md") == (
        "- Status: Accepted; amended by ADR 0174, ADR 0176"
    )


def test_the_decision_names_the_contract_and_where_it_is_published() -> None:
    decision = flat(ADR)

    for model in (CompactInput, CompactOutput):
        assert f"`{model.__name__}`" in decision, model

    assert "`MAX_COMPACTION_WRITES`" in decision
    assert MAX_COMPACTION_WRITES == 1000
    assert "`docs/schemas/context-compactor-input.json`" in decision
    assert "`context-compactor-output.json`" in decision

    for side in ("input", "output"):
        assert (ROOT / "docs" / "schemas" / f"context-compactor-{side}.json").is_file()


def test_the_decision_names_every_table_and_what_a_compaction_keeps() -> None:
    decision = flat(ADR)

    for table in COMPACTION_TABLES:
        assert f"`{table.name}`" in decision, table.name

    for field in ("since", "through", "kept"):
        assert f"`{field}`" in decision, field

    assert {"since", "through"} <= set(ContextCompaction.model_fields)

    for outcome in CompactionAttemptOutcome:
        assert f"`{outcome.value}`" in decision, outcome


def test_the_decision_names_the_action_audits_and_calls_a_remote_has() -> None:
    decision = flat(ADR)

    assert Action.COMPACT_CONTEXT in HIGH_PRIVILEGE_ACTIONS
    assert len(HIGH_PRIVILEGE_ACTIONS) == 7
    assert f"`{Action.COMPACT_CONTEXT.value}`" in decision
    assert "`read_restricted`" in decision

    for kind in AUDITS:
        assert f"`{kind.value}`" in decision, kind

    for call in CALLS:
        assert f"`{call}`" in decision, call


def test_the_decision_names_folding_and_pruning_a_trees_slice() -> None:
    decision = flat(ADR)

    assert "`ContextRepository.fold`" in decision
    assert "`azathoth context fold`" in decision
    assert NEVER_ON_A_REMOTE["context fold"].rstrip(".") in decision
    assert "`run prune`" in decision
    assert REMOVED_WITH_A_TREE == ("context_values", "context_writes")


def test_each_readme_links_the_decision() -> None:
    for readme in READMES:
        assert README_LINK in readme.read_text(encoding="utf-8"), readme


def test_the_changelog_says_how_the_context_is_compacted_and_links_the_decision() -> None:
    entry = unreleased()

    assert f"[ADR 0176]({ADR_URL})" in entry
    assert "### Context Compaction" in CHANGELOG.read_text(encoding="utf-8")

    for named in (
        "`azathoth context compactor show`",
        "`azathoth context compact`",
        "`azathoth context fold`",
        "`run prune`",
        "`context_workflows`",
        "`context_compactions`",
        "`context_compaction_attempts`",
        "`compact_context`",
        "`context_compacted`",
        "`read_restricted`",
        "`examples/workflows/context-compactor.json`",
    ):
        assert named in entry, named
