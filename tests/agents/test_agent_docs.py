"""Tests that ADR 0174, the READMEs and the changelog say what agents are and what runs do.

Each names what the code does: an agent's statuses, changes and tables,
the actions and audit kinds a remote has and which are of high privilege,
the event a root run records and the lineage its tree carries, the slices
a step reaches, and what a run does before each layer when its agent is no
longer active.
"""

import re
from pathlib import Path

from azathoth.agents import AGENT_TABLES, AgentChangeKind, AgentStatus
from azathoth.context import RUN_AGENT_EVENT_TYPE
from azathoth.mutable_context import AGENT_SLICE_PREFIX, TREE_AGENT_SEPARATOR
from azathoth.mutable_context.memory import ContextScope
from azathoth.remote import Action, AuditEventKind
from azathoth.remote.seams import HIGH_PRIVILEGE_ACTIONS
from azathoth.workflows import (
    AGENT_HALT_CODES,
    JournalRunPaused,
    RunAgentEndedError,
    RunAgentPausedError,
    RunAgentStoppedError,
)

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0174-run-workflows-for-agents.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0174-run-workflows-for-agents.md"
)

README_LINK = "[ADR 0174](../../../docs/adrs/0174-run-workflows-for-agents.md)"

READMES = tuple(
    ROOT / "src" / "azathoth" / package / "README.md"
    for package in ("api", "cli", "workflows", "mutable_context", "standard")
)

CHANGELOG = ROOT / "CHANGELOG.md"

AUDITS = (
    AuditEventKind.AGENT_READ,
    AuditEventKind.AGENT_CREATED,
    AuditEventKind.AGENT_PAUSED,
    AuditEventKind.AGENT_RESUMED,
    AuditEventKind.AGENT_STOPPED,
    AuditEventKind.AGENT_ENDED,
)

CALLS = ("list", "get", "history", "paused_runs", "create", "pause", "resume", "stop", "end")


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

    assert status(ADR) == "- Status: Accepted; amended by ADR 0175"
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")
    assert "This amends ADR 0127: six actions are of high privilege, not five." in decision
    assert "This amends ADR 0172" in decision
    assert ", ADR 0174" in status(ADRS / "0127-the-remote-serves-the-service-api.md")
    assert status(ADRS / "0172-give-a-step-the-memory-it-reads.md").startswith(
        "- Status: Accepted; amended by ADR 0174"
    )


def test_the_decision_names_every_status_change_and_table() -> None:
    decision = flat(ADR)

    # Agent loops added `looped`, decided by ADR 0175.
    decided_later = (AgentChangeKind.LOOPED,)

    for named in (*AgentStatus, *(kind for kind in AgentChangeKind if kind not in decided_later)):
        assert f"`{named.value}`" in decision, named

    # Grants added `agent_grants`, decided by ADR 0175.
    for table in (table for table in AGENT_TABLES if table.name != "agent_grants"):
        assert f"`{table.name}`" in decision, table.name

    assert "Schema version 11 adds `agents` and `agent_changes`" in decision


def test_the_decision_names_the_actions_audits_and_calls_a_remote_has() -> None:
    decision = flat(ADR)

    assert Action.MANAGE_AGENTS in HIGH_PRIVILEGE_ACTIONS
    assert Action.READ_AGENTS not in HIGH_PRIVILEGE_ACTIONS
    # Context compaction added `compact_context`, decided by ADR 0176.
    assert len(HIGH_PRIVILEGE_ACTIONS) == 7

    for action in (Action.READ_AGENTS, Action.MANAGE_AGENTS):
        assert f"`{action.value}`" in decision, action

    for kind in AUDITS:
        assert f"`{kind.value}`" in decision, kind

    for call in CALLS:
        assert f"`{call}`" in decision or f"`agents.{call}`" in decision, call


def test_the_decision_names_what_a_run_records_and_reaches() -> None:
    decision = flat(ADR)

    assert f"`{RUN_AGENT_EVENT_TYPE}`" in decision
    assert "`agent_id`" in decision
    assert f"`{AGENT_SLICE_PREFIX}`" in decision
    assert f"`{TREE_AGENT_SEPARATOR}{AGENT_SLICE_PREFIX}`" in decision
    assert f"`{ContextScope.AGENT.value}`" in decision
    assert f"`{ContextScope.INSTANCE.value}`" in decision


def test_the_decision_names_what_a_run_does_when_its_agent_is_not_active() -> None:
    decision = flat(ADR)

    assert f"`{JournalRunPaused.model_fields['type'].default}`" in decision

    for error in (RunAgentPausedError, RunAgentStoppedError, RunAgentEndedError):
        assert f"`{error.__name__}`" in decision, error

    for code in AGENT_HALT_CODES.values():
        assert f"`{code}`" in decision, code

    assert {
        RunAgentStoppedError.__name__: "agent_stopped",
        RunAgentEndedError.__name__: "agent_ended",
    } == AGENT_HALT_CODES


def test_each_readme_links_the_decision() -> None:
    for readme in READMES:
        assert README_LINK in readme.read_text(encoding="utf-8"), readme


def test_the_changelog_says_what_agents_are_and_links_the_decision() -> None:
    entry = unreleased()

    assert f"[ADR 0174]({ADR_URL})" in entry
    assert "### Agents" in CHANGELOG.read_text(encoding="utf-8")

    for named in (
        "`--agent <AGENT_ID>`",
        "`agent_id`",
        '`slice: "agent"`',
        "`run:<ROOT_RUN_ID>/agent:<AGENT_ID>`",
        "`run.paused`",
        "`agent_stopped`",
        "`agent_ended`",
        "`agents.paused_runs`",
        "`read_agents`",
        "`manage_agents`",
        "`Agent ID:`",
    ):
        assert named in entry, named
