"""Tests that ADR 0172, the READMEs and the changelog say how a step reads memory.

Each names what the code does: the mutable context's slices, limits and
tables, the actions and audit kinds a remote has, each kind of read and its
limits, the event and journal entry a read lands in, and the standard tools
and their runtime.
"""

import re
from pathlib import Path

from azathoth.mutable_context import (
    AGENT_SLICE_PREFIX,
    CONTEXT_INSTANCE_SLICE,
    CONTEXT_TABLES,
    MAX_CONTEXT_KEY_LENGTH,
    RUN_SLICE_PREFIX,
)
from azathoth.mutable_context.shapes import MAX_CONTEXT_VALUE_LENGTH
from azathoth.prompting import MEMORY_READ_EVENT_TYPE
from azathoth.remote import Action, AuditEventKind
from azathoth.tools import CONTEXT_TOOL_RUNTIME
from azathoth.wiki.pages import MAX_TOPIC_DEPTH
from azathoth.wiki.recall import MAX_RECALLED
from azathoth.workflows import (
    MAX_LINK_HOPS,
    MAX_READ_TOKENS,
    JournalMemoryRead,
    MemoryReadKind,
    RecordedRead,
    WorkflowMemoryReadError,
)

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0172-give-a-step-the-memory-it-reads.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0172-give-a-step-the-memory-it-reads.md"
)

READMES = tuple(
    ROOT / "src" / "azathoth" / package / "README.md"
    for package in ("mutable_context", "workflows", "api", "cli", "standard")
)

CHANGELOG = ROOT / "CHANGELOG.md"

ACTIONS = (Action.READ_CONTEXT, Action.WRITE_CONTEXT)

AUDITS = (AuditEventKind.CONTEXT_READ, AuditEventKind.CONTEXT_SET, AuditEventKind.CONTEXT_UNSET)

TOOLS = ("context_get", "context_set", "wiki_page", "wiki_recall")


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


def test_the_decision_is_accepted_indexed_and_amends_0153_and_0165() -> None:
    assert status(ADR) == "- Status: Accepted; amended by ADR 0174, ADR 0176"
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")
    assert "This amends ADR 0165" in flat(ADR)
    assert "This amends ADR 0153" in flat(ADR)
    assert status(ADRS / "0153-replaying-model-calls.md").startswith(
        "- Status: Accepted; amended by ADR 0172"
    )
    assert status(ADRS / "0165-give-workflows-the-mechanics-of-a-wiki.md").endswith(", ADR 0172")


def test_the_decision_names_the_contexts_slices_limits_and_tables() -> None:
    decision = flat(ADR)

    assert f"`{CONTEXT_INSTANCE_SLICE}`" in decision
    assert f"`{AGENT_SLICE_PREFIX}`" in decision
    assert f"up to {MAX_CONTEXT_KEY_LENGTH} characters" in decision
    assert f"up to {MAX_CONTEXT_VALUE_LENGTH} characters of compact JSON" in decision

    for table in CONTEXT_TABLES:
        assert f"`{table.name}`" in decision, table.name

    assert "Schema version 11" in decision


def test_the_decision_and_changelog_say_a_trial_tree_keeps_its_writes_to_itself() -> None:
    decision = flat(ADR)
    entry = unreleased()

    assert f"`{RUN_SLICE_PREFIX}`" in decision
    assert f"`{RUN_SLICE_PREFIX}`" in entry
    assert "A tree not started for production keeps its writes to itself." in decision
    assert "so it changes nothing another run reads" in entry
    assert "a `run:` slice is read there, never written" in entry

    for readme in READMES:
        assert f"`{RUN_SLICE_PREFIX}`" in readme.read_text(encoding="utf-8"), readme


def test_the_decision_names_the_actions_and_audits_a_remote_has() -> None:
    decision = flat(ADR)
    entry = unreleased()

    for action in (*ACTIONS, Action.READ_RESTRICTED):
        assert f"`{action.value}`" in decision, action

    for action in ACTIONS:
        assert f"`{action.value}`" in entry, action

    for audit in AUDITS:
        assert f"`{audit.value}`" in decision, audit
        assert f"`{audit.value}`" in entry, audit


def test_the_decision_names_each_kind_of_read_and_its_limits() -> None:
    decision = flat(ADR)

    for kind in MemoryReadKind:
        assert f"`{kind.value}`" in decision, kind
        assert f"`{kind.value}`" in unreleased(), kind

    for constant in ("MAX_LINK_HOPS", "MAX_TOPIC_DEPTH", "MAX_RECALLED", "MAX_READ_TOKENS"):
        assert f"`{constant}`" in decision, constant

    assert (MAX_LINK_HOPS, MAX_TOPIC_DEPTH, MAX_RECALLED, MAX_READ_TOKENS) == (3, 8, 50, 32_000)


def test_the_decision_names_what_a_read_lands_in_and_is_recorded_as() -> None:
    decision = flat(ADR)

    assert f"`{MEMORY_READ_EVENT_TYPE}`" in decision
    assert JournalMemoryRead.model_fields["type"].default == MEMORY_READ_EVENT_TYPE

    for name in (RecordedRead, WorkflowMemoryReadError):
        assert f"`{name.__name__}`" in decision, name.__name__

    for field in ("WorkflowStepRun.reads", "RunStepDetail.reads", "`run show`"):
        assert field in decision, field


def test_the_decision_and_changelog_name_the_tools_and_their_runtime() -> None:
    decision = flat(ADR)
    entry = unreleased()

    assert f"`{CONTEXT_TOOL_RUNTIME}` runtime" in decision
    assert f"`{CONTEXT_TOOL_RUNTIME}` runtime" in entry

    for tool in TOOLS:
        assert f"`{tool}`" in decision, tool
        assert f"`{tool}`" in entry, tool


def test_the_readmes_link_the_decision() -> None:
    for readme in READMES:
        assert f"(../../../docs/adrs/{ADR.name})" in readme.read_text(encoding="utf-8"), readme


def test_the_changelog_says_how_a_step_reads_memory() -> None:
    entry = unreleased()

    assert "### Memory in a Step" in entry
    assert f"[ADR 0172]({ADR_URL})" in entry

    for named in (
        "`azathoth context list`, `show`, `set`, `unset` and `history`",
        "`reads`",
        "`memory.read`",
        "`workflow show`",
        "`run show`",
        "`azathoth init`",
    ):
        assert named in entry, named
