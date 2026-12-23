"""Tests that ADR 0169, the READMEs and the changelog say how the judge and weigher run.

Each names what the code does: the tables the decision added, the event
holding a run's models, the action and audit kinds a remote has, what it
asks for a pass over restricted evidence, how an attempt comes to nothing,
how a claim ends when judged again, and why a submission is under review.
"""

import re
from pathlib import Path

from azathoth.api.calls import RESTRICTED_JUDGING, RESTRICTED_WAITING, RESTRICTED_WEIGHING
from azathoth.context import RUN_MODELS_EVENT_TYPE
from azathoth.prompting.exceptions import ModelNotAllowedError
from azathoth.remote import Action, AuditEventKind
from azathoth.wiki import (
    ClaimEndKind,
    JudgingAttemptOutcome,
    ReviewState,
    contract_examples,
    contract_violations,
    judged_records,
)
from azathoth.wiki.roles import MAX_ROLE_MODELS
from azathoth.wiki.storage import WIKI_TABLES

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0169-run-the-judge-and-the-weigher-the-wiki-names.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0169-run-the-judge-and-the-weigher-the-wiki-names.md"
)

READMES = tuple(
    ROOT / "src" / "azathoth" / package / "README.md" for package in ("wiki", "api", "cli")
)

CHANGELOG = ROOT / "CHANGELOG.md"

ADDED_TABLES = (
    "wiki_workflows",
    "wiki_judging_attempts",
    "wiki_weighing_attempts",
    "wiki_rejudgings",
)

AUDITS = (
    AuditEventKind.WIKI_WORKFLOW_SET,
    AuditEventKind.WIKI_WORKFLOW_CLEARED,
    AuditEventKind.WIKI_VERDICT,
    AuditEventKind.WIKI_WEIGHT,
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


def test_the_decision_is_accepted_indexed_and_amends_0104_and_0165() -> None:
    assert status(ADR) == "- Status: Accepted; amended by ADR 0170, ADR 0171"
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")
    assert "This amends ADR 0165" in flat(ADR)
    assert "It amends ADR 0104" in flat(ADR)
    assert status(ADRS / "0165-give-workflows-the-mechanics-of-a-wiki.md").endswith(
        ", ADR 0169, ADR 0170, ADR 0172"
    )
    assert status(ADRS / "0104-record-lineage-in-a-childs-initial-context.md").endswith(
        ", ADR 0169"
    )


def test_the_decision_names_every_table_it_added_and_the_runs_models() -> None:
    decision = flat(ADR)
    kept = {table.name for table in WIKI_TABLES}

    for name in ADDED_TABLES:
        assert name in kept, name
        assert f"`{name}`" in decision, name

    assert "`wiki_claim_weights.seen`" in decision
    assert f"`{RUN_MODELS_EVENT_TYPE}`" in decision
    assert f"`{ModelNotAllowedError.__name__}`" in decision
    assert f"at most {MAX_ROLE_MODELS} of each" in decision

    for named in (contract_examples, contract_violations, judged_records):
        assert f"`{named.__name__}`" in decision, named.__name__


def test_the_decision_names_the_action_audits_and_what_a_remote_asks() -> None:
    decision = flat(ADR)

    assert f"`{Action.JUDGE_WIKI.value}`" in decision

    for audit in AUDITS:
        assert f"`{audit.value}`" in decision, audit
        assert f"`{audit.value}`" in unreleased(), audit

    for condition in (RESTRICTED_JUDGING, RESTRICTED_WEIGHING, RESTRICTED_WAITING):
        assert f"`{condition.action.value}`" in decision
        assert condition.when in decision, condition.when


def test_the_decision_names_how_runs_come_to_nothing_and_claims_are_judged_again() -> None:
    decision = flat(ADR)

    for outcome in JudgingAttemptOutcome:
        assert f"`{outcome.value}`" in decision, outcome

    for state in ReviewState:
        assert f"`{state.value}`" in decision, state

    assert f"as `{ClaimEndKind.REJUDGED.value}` by it" in decision
    assert "`JudgeInput.rejudges`" in decision


def test_the_readmes_link_the_decision() -> None:
    for readme in READMES:
        assert f"(../../../docs/adrs/{ADR.name})" in readme.read_text(encoding="utf-8"), readme


def test_the_changelog_says_how_the_judge_and_weigher_run() -> None:
    entry = unreleased()

    assert "### Running the Judge and the Weigher" in entry
    assert f"[ADR 0169]({ADR_URL})" in entry

    for command in (
        "`azathoth wiki judge run`",
        "`azathoth wiki weigher run`",
        "`wiki judge waiting`",
        "`wiki weigher waiting`",
        "`wiki receipt --no-reasons`",
    ):
        assert command in entry, command

    assert f"`{Action.JUDGE_WIKI.value}`" in entry
    assert "running the judge comes later" not in entry
