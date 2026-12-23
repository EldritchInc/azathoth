"""Tests that ADR 0170, the READMEs and the changelog say how the wiki is recalled.

Each names what the code does: the tables the decision added, how many
times a reading is tried, how a claim stands and how a recall searched and
matched, its limits, the actions and audit kinds a remote has, and what it
asks of a recall that would embed.
"""

import re
from pathlib import Path

from azathoth.api.calls import RECALL_EMBEDDING, RESTRICTED_RECALL
from azathoth.api.wiki import _READ_TRIES
from azathoth.remote import Action, AuditEventKind
from azathoth.wiki import (
    MAX_ASKED_LENGTH,
    MAX_RECALLED,
    MIN_SIMILARITY,
    ClaimStanding,
    EvidenceKindSeen,
    Matched,
    RecallMethod,
    embedded,
    text_digest,
    visible_subject,
    would_embed,
)
from azathoth.wiki.storage import WIKI_TABLES

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0170-recall-what-the-wiki-knows-and-how-far-to-trust-it.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0170-recall-what-the-wiki-knows-and-how-far-to-trust-it.md"
)

READMES = tuple(
    ROOT / "src" / "azathoth" / package / "README.md"
    for package in ("wiki", "api", "cli", "standard")
)

CHANGELOG = ROOT / "CHANGELOG.md"

ADDED_TABLES = ("wiki_revision", "wiki_embedding_settings", "wiki_embeddings")

AUDITS = (AuditEventKind.WIKI_EMBEDDING_SET, AuditEventKind.WIKI_EMBEDDING_CLEARED)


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


def test_the_decision_is_accepted_indexed_and_amends_0165_and_0169() -> None:
    assert status(ADR) == "- Status: Accepted"
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")
    assert "This amends ADR 0165" in flat(ADR)
    assert "It amends ADR 0169" in flat(ADR)
    assert status(ADRS / "0165-give-workflows-the-mechanics-of-a-wiki.md").endswith(
        ", ADR 0170, ADR 0172"
    )
    assert status(ADRS / "0169-run-the-judge-and-the-weigher-the-wiki-names.md") == (
        "- Status: Accepted; amended by ADR 0170, ADR 0171"
    )


def test_the_decision_names_every_table_it_added_and_how_often_a_reading_is_tried() -> None:
    decision = flat(ADR)
    kept = {table.name for table in WIKI_TABLES}

    for name in ADDED_TABLES:
        assert name in kept, name
        assert f"`{name}`" in decision, name

    assert f"up to {_READ_TRIES} times" in decision
    assert "`ConflictError`" in decision


def test_the_decision_names_how_a_claim_stands_and_how_a_recall_searched() -> None:
    decision = flat(ADR)

    for named in (*ClaimStanding, *RecallMethod, *Matched):
        assert f"`{named.value}`" in decision, named

    for constant in ("MAX_RECALLED", "MAX_ASKED_LENGTH", "MIN_SIMILARITY"):
        assert f"`{constant}`" in decision, constant

    assert (MAX_RECALLED, MAX_ASKED_LENGTH, MIN_SIMILARITY) == (50, 1000, 0.3)

    for function in (embedded, text_digest, visible_subject, would_embed):
        assert f"`{function.__name__}`" in decision, function.__name__

    assert f"`{EvidenceKindSeen.__name__}`" in decision


def test_the_decision_names_the_actions_audits_and_what_a_remote_asks() -> None:
    decision = flat(ADR)

    for action in (Action.READ_WIKI_EVIDENCE, Action.JUDGE_WIKI):
        assert f"`{action.value}`" in decision, action

    for audit in AUDITS:
        assert f"`{audit.value}`" in decision, audit
        assert f"`{audit.value}`" in unreleased(), audit

    for condition in (RESTRICTED_RECALL, RECALL_EMBEDDING):
        assert f"`{condition.action.value}`" in decision
        assert condition.when in decision, condition.when


def test_the_decision_says_a_step_never_embeds() -> None:
    decision = flat(ADR)

    assert "`wiki_recall`" in decision
    assert "A step recalls as its run, and never embeds." in decision


def test_the_readmes_link_the_decision() -> None:
    for readme in READMES:
        assert f"(../../../docs/adrs/{ADR.name})" in readme.read_text(encoding="utf-8"), readme


def test_the_changelog_says_how_the_wiki_is_recalled() -> None:
    entry = unreleased()

    assert "### Recalling From the Wiki" in entry
    assert f"[ADR 0170]({ADR_URL})" in entry

    for named in (
        "`azathoth wiki recall`",
        "`azathoth wiki embedding show`, `set` and `clear`",
        "`wiki_recall`",
        f"`{Action.RUN_WORKFLOW.value}` too only when the recall would embed",
    ):
        assert named in entry, named

    for standing in ClaimStanding:
        assert f"`{standing.value}`" in entry, standing
