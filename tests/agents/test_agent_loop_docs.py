"""Tests that ADR 0175, the READMEs and the changelog say how agents keep working.

Each names what the code does: how far a pause reaches and the exit status
a paused command gives, the columns that keep an agent's spend and caps,
the change and calls that launch an agent and name its loop, what `agent
run` waits, and the grants that let one agent's runs read another's slice.
"""

import re
from pathlib import Path

from azathoth.agents import AGENT_TABLES, AgentChangeKind, AgentGrantKind
from azathoth.api.agents import LAUNCH_FAILED_PREFIX
from azathoth.api.models import PausedRun
from azathoth.budgets import MODEL_SPEND_TABLES
from azathoth.budgets.caps import BUDGET_TABLES
from azathoth.cli.agent_loop import MAX_BACKOFF_SECONDS
from azathoth.cli.termination import PAUSED_STATUS
from azathoth.remote import Action, AuditEventKind
from azathoth.workflows import RunAgentPausedError
from tests.agents.test_agent_surface_contract import columns

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0175-keep-agents-working.md"

ADR_URL = "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0175-keep-agents-working.md"

README_LINK = "[ADR 0175](../../../docs/adrs/0175-keep-agents-working.md)"

READMES = tuple(
    ROOT / "src" / "azathoth" / package / "README.md"
    for package in ("api", "cli", "workflows", "mutable_context", "standard", "budgets")
)

CHANGELOG = ROOT / "CHANGELOG.md"

AUDITS = (
    AuditEventKind.AGENT_LAUNCHED,
    AuditEventKind.AGENT_LOOPED,
    AuditEventKind.AGENT_GRANTED,
    AuditEventKind.AGENT_REVOKED,
)

CALLS = (
    "agents.launch",
    "agents.set_loop",
    "agents.grant",
    "agents.revoke",
    "agents.grants",
    "agents.paused_runs",
    "spend.report",
    "budgets.set",
    "budgets.clear",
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


def test_the_decision_is_accepted_indexed_and_amends_0164_and_0174() -> None:
    decision = flat(ADR)

    assert status(ADR) == "- Status: Accepted"
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")
    assert "This amends ADR 0164" in decision
    assert "This amends ADR 0174: a child no longer carries on" in decision
    assert "This amends ADR 0174: an agent's slice is its own to write" in decision
    assert status(ADRS / "0164-cap-what-an-instance-spends-on-models.md") == (
        "- Status: Accepted; amended by ADR 0175"
    )
    assert status(ADRS / "0174-run-workflows-for-agents.md") == (
        "- Status: Accepted; amended by ADR 0175"
    )


def test_the_decision_names_how_far_a_pause_reaches() -> None:
    decision = flat(ADR)

    assert f"`{RunAgentPausedError.__name__}`" in decision
    assert "`paused_children`" in decision
    assert "paused_children" in PausedRun.model_fields
    assert PAUSED_STATUS == 75
    assert f"exits with status {PAUSED_STATUS}" in decision


def test_the_decision_names_the_columns_that_keep_spend_and_caps_by_agent() -> None:
    decision = flat(ADR)
    spend = columns(MODEL_SPEND_TABLES)
    caps = columns(BUDGET_TABLES)

    assert "agent_id" in spend["model_spend"]
    assert "agent_id" in spend["spend_reservations"]
    assert "agent_id" in caps["budgets"]

    for column in ("model_spend.agent_id", "budgets.agent_id", "spend_reservations.agent_id"):
        assert f"`{column}`" in decision, column

    assert "`per day of agent <ID>`" in decision
    assert "`--agent <AGENT_ID>`" in decision


def test_the_decision_names_the_loop_the_launch_and_the_grants() -> None:
    decision = flat(ADR)

    assert f"`{AgentChangeKind.LOOPED.value}`" in decision
    assert "`loop_workflow_id`" in decision
    assert LAUNCH_FAILED_PREFIX.startswith("Its launch workflow did not succeed")
    assert "the agent is stopped, the reason saying why" in decision
    assert MAX_BACKOFF_SECONDS == 3600
    assert "up to an hour" in decision
    assert [kind.value for kind in AgentGrantKind] == ["granted", "revoked"]
    assert "agent_grants" in [table.name for table in AGENT_TABLES]
    assert "Schema version 11 adds `agent_grants`" in decision
    assert "`context_set` never writes another agent's slice" in decision

    for action in (Action.READ_AGENTS, Action.MANAGE_AGENTS, Action.INVOKE):
        assert f"`{action.value}`" in decision, action

    for kind in AUDITS:
        assert f"`{kind.value}`" in decision, kind

    for call in CALLS:
        assert f"`{call}`" in decision, call


def test_each_readme_links_the_decision() -> None:
    for readme in READMES:
        assert README_LINK in readme.read_text(encoding="utf-8"), readme


def test_the_changelog_says_how_agents_keep_working_and_links_the_decision() -> None:
    entry = unreleased()

    assert f"[ADR 0175]({ADR_URL})" in entry
    assert "### Agent Loops" in CHANGELOG.read_text(encoding="utf-8")

    for named in (
        "`paused_children`",
        "status 75",
        "`model_spend.agent_id`",
        "`azathoth spend --agent <AGENT_ID>`",
        "`azathoth budget set --per-day 5 --agent <AGENT_ID>`",
        "`azathoth agent launch`",
        "`looped`",
        "`azathoth agent run <AGENT_ID>`",
        "`--every`",
        "`--times`",
        "`azathoth agent grant <READER_ID> --reads <AGENT_ID>`",
        '`slice: "agent:<AGENT_ID>"`',
        "`agent_grants`",
        "`agent_launched`",
        "`agent_looped`",
        "`agent_granted`",
        "`agent_revoked`",
    ):
        assert named in entry, named
