"""Tests that ADR 0165, the READMEs and the changelog say what the wiki's mechanics do.

Each names what the code does: the tables the wiki keeps, the caller's
event, the key a step submits under, the compartments a run reads, the
actions a remote asks, and a refusal as the code says it.
"""

import re
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.api.calls import SERVICE_CALLS
from azathoth.context import RUN_CALLER_EVENT_TYPE, Caller
from azathoth.remote import Action, AuditEventKind
from azathoth.tools import WIKI_TOOL_RUNTIME
from azathoth.tools.dispatch import supported_tool_runtimes
from azathoth.wiki import (
    EVERYONE_COMPARTMENT,
    InMemoryRunMemory,
    InMemoryWikiRepository,
    Submission,
    WikiAccess,
    WikiJudging,
    WikiJudgingError,
    caller_compartment,
)
from azathoth.wiki.storage import WIKI_TABLES
from tests.wiki.test_wiki_access import step
from tests.wiki.test_wiki_shapes import JUDGE, SUBJECT, claim, evidence, verdict
from tests.wiki.test_wiki_storage import ROUTE

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0165-give-workflows-the-mechanics-of-a-wiki.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0165-give-workflows-the-mechanics-of-a-wiki.md"
)

WIKI = ROOT / "src" / "azathoth" / "wiki" / "README.md"

CONCEPTS = ROOT / "docs" / "concepts.md"

CHANGELOG = ROOT / "CHANGELOG.md"

WIKI_ACTIONS = (Action.READ_WIKI_EVIDENCE, Action.SUBMIT_WIKI, Action.GRANT_WIKI)

WIKI_AUDITS = (
    AuditEventKind.WIKI_READ,
    AuditEventKind.WIKI_SUBMITTED,
    AuditEventKind.WIKI_GRANTED,
    AuditEventKind.WIKI_REVOKED,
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


def correction_refusal() -> str:
    """Return the refusal a new fact accepted where a claim stands fails with."""

    wiki = InMemoryWikiRepository()
    access = WikiAccess(wiki, InMemoryRunMemory())
    judging = WikiJudging(wiki)

    def submitted(
        submission: Submission,
    ) -> UUID:
        return access.submit(submission, step=None).submission_id

    judging.record_verdict(
        submitted(Submission(subjects=(ROUTE,), claims=(claim(),), evidence=(evidence(),))),
        verdict(),
        judge=JUDGE,
    )
    standing = wiki.history(SUBJECT)[0].record.id

    with pytest.raises(WikiJudgingError) as raised:
        judging.record_verdict(
            submitted(Submission(claims=(claim(),), evidence=(evidence(),))),
            verdict(),
            judge=JUDGE,
        )

    return (
        str(raised.value).replace(str(standing), "<CLAIM_ID>").replace(str(SUBJECT), "<SUBJECT_ID>")
    )


LATER_TABLES = frozenset(
    {
        "wiki_evidence",
        "wiki_submission_keys",
        "wiki_workflows",
        "wiki_judging_attempts",
        "wiki_weighing_attempts",
        "wiki_rejudgings",
        "wiki_revision",
        "wiki_embedding_settings",
        "wiki_embeddings",
    }
)
"""The wiki's tables later decisions added: ADR 0166's and ADR 0169's."""

LATER_ACTIONS = frozenset({Action.JUDGE_WIKI})
"""The wiki's actions later decisions added: ADR 0169's."""


def table_names() -> list[str]:
    """Return the name of each table ADR 0165 gave the wiki, as schema version 11 declares it."""

    return [table.name for table in WIKI_TABLES if table.name not in LATER_TABLES]


def test_the_decision_is_accepted_indexed_and_amends_0104() -> None:
    assert (
        "\n- Status: Accepted; amended by ADR 0166, ADR 0167, ADR 0169, ADR 0170, ADR 0172\n"
        in ADR.read_text(encoding="utf-8")
    )
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")

    status = next(
        line
        for line in (ADRS / "0104-record-lineage-in-a-childs-initial-context.md")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.startswith("- Status:")
    )

    assert status == "- Status: Accepted; amended by ADR 0105, ADR 0164, ADR 0165, ADR 0169"
    assert "This amends ADR 0104" in flat(ADR)


def test_the_decision_names_every_table_the_key_and_the_callers_event() -> None:
    decision = flat(ADR)

    for name in table_names():
        assert f"`{name}`" in decision, name

    assert f"`{RUN_CALLER_EVENT_TYPE}`" in decision
    assert "`azathoth:<run>:<step>:<attempt>:wiki:<position>`" in decision
    assert f"`{EVERYONE_COMPARTMENT}`" in decision
    assert caller_compartment(Caller(principal="<principal>")) == "caller:<principal>"
    assert "`caller:<principal>`" in decision


def test_the_decision_names_every_action_and_audit_kind_the_remote_has() -> None:
    decision = flat(ADR)
    asked = {
        action for call in SERVICE_CALLS if call.name.startswith("wiki.") for action in call.actions
    }

    assert asked - LATER_ACTIONS == set(WIKI_ACTIONS)

    for named in (*WIKI_ACTIONS, *WIKI_AUDITS):
        assert f"`{named.value}`" in decision, named
        assert f"`{named.value}`" in unreleased(), named


def test_the_decision_and_the_changelog_count_the_runtimes_as_the_code_does() -> None:
    runtimes = supported_tool_runtimes()

    assert WIKI_TOOL_RUNTIME in runtimes
    assert len(runtimes) == 6
    assert "A fifth tool runtime, `wiki`" in flat(ADR)
    assert "A fifth tool runtime, `wiki`" in unreleased()
    assert f"`{', '.join(sorted(runtimes))}`" in unreleased()


def test_the_wiki_readme_quotes_a_refusal_and_links_the_decision() -> None:
    readme = WIKI.read_text(encoding="utf-8")

    assert f"  {correction_refusal()}\n" in readme
    assert f"(../../../docs/adrs/{ADR.name})" in readme
    assert "[`azathoth.wiki`](../src/azathoth/wiki/README.md)" in CONCEPTS.read_text(
        encoding="utf-8"
    )

    for name in ("wiki_run_memory", "wiki_grants", "wiki_claim_weights"):
        assert f"`{name}`" in readme, name


def test_a_step_reads_as_its_caller_as_the_docs_say() -> None:
    caller = Caller(principal="Alice", authenticated=True)
    reader = WikiAccess(InMemoryWikiRepository(), InMemoryRunMemory()).reader(
        step(production=True, caller=caller)
    )

    assert reader.compartments == {EVERYONE_COMPARTMENT, "caller:Alice"}
    assert "never evidence more sensitive than its own label" in unreleased()


def test_the_changelog_says_what_the_wiki_does() -> None:
    entry = unreleased()

    assert "### The Wiki" in entry
    assert f"[ADR 0165]({ADR_URL})" in entry
    assert "`wiki_submit`, `wiki_receipt` and `wiki_read`" in entry
    assert "`azathoth wiki subjects`, `show`, `history`, `submissions` and `receipt`" in entry
    assert f"`{RUN_CALLER_EVENT_TYPE}`" in entry
