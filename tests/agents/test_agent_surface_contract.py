"""Contract tests pinning what agents, spend and budgets are before 8c changes them.

Agent loops (ADR 0175) add a loop workflow to an agent, an agent's spend
and caps, grants to read another agent's slice, and pause a paused agent's
children. These tests pin what an agent holds and how it changes, what the
service API's agents answer and which actions they are, what the spend
ledger and the budgets keep, and which slices a step reaches, so that
every change to them is a deliberate one. A paused agent's child stops as
its root does, since pausing children (ADR 0175) changed that on purpose,
and a step reads another agent's slice only by a grant, never writing it,
since grants (ADR 0175) changed that on purpose too.
"""

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

import pytest

from azathoth.agents import (
    AGENT_TABLES,
    Agent,
    AgentChange,
    AgentChangeKind,
    AgentEnding,
    AgentStatus,
    InMemoryAgentRepository,
)
from azathoth.api.agents import Agents
from azathoth.api.calls import SERVICE_CALLS
from azathoth.api.models import PausedRun, PausedRuns
from azathoth.budgets import MODEL_SPEND_TABLES, SpentCall
from azathoth.budgets.caps import BUDGET_SCOPES, BUDGET_TABLES, Budget
from azathoth.context import LineageRun, RunLineage
from azathoth.mutable_context import ContextWriter, InMemoryContextRepository
from azathoth.mutable_context.memory import ContextScope, MemoryAccess
from azathoth.persistence import Table
from azathoth.remote import Action, AuditEventKind
from azathoth.tools import ToolExecutionError
from azathoth.wiki import (
    InMemoryCompartmentGrants,
    InMemoryRunMemory,
    InMemoryWikiRepository,
    WikiAccess,
)
from azathoth.workflows import ContextRead, RunAgentPausedError, WorkflowRunner
from tests.tools.test_context_tools import execute, memory

__all__ = ["memory"]

AGENT_FIELDS = (
    "id",
    "name",
    "status",
    "revision",
    "created_by",
    "created_at",
    "changed_at",
    "ending",
    "loop_workflow_id",
)
"""What an agent holds: the workflow it loops on too (ADR 0175)."""

CHANGE_FIELDS = (
    "agent_id",
    "kind",
    "revision",
    "changed_by",
    "changed_at",
    "reason",
    "loop_workflow_id",
)
"""What each change to an agent holds."""

ENDING_FIELDS = ("ended_by", "ended_at", "reason")
"""What an ended agent's tombstone holds."""

STATUSES = ("active", "paused", "stopped", "ended")
"""Every status an agent can have."""

CHANGES = ("created", "paused", "resumed", "stopped", "ended", "looped")
"""Every kind of change made to an agent."""

AGENT_COLUMNS = {
    "agents": ("agent_id", "created_at", "status", "document"),
    "agent_changes": ("agent_id", "revision", "kind", "changed_at", "document"),
    "agent_grants": ("reader_id", "agent_id", "revision", "kind", "changed_at", "document"),
}
"""The columns agents are kept in."""

AGENT_CALLS = {
    "agents.list": ((Action.READ_AGENTS,), (AuditEventKind.AGENT_READ,)),
    "agents.get": ((Action.READ_AGENTS,), (AuditEventKind.AGENT_READ,)),
    "agents.history": ((Action.READ_AGENTS,), (AuditEventKind.AGENT_READ,)),
    "agents.paused_runs": ((Action.READ_AGENTS,), (AuditEventKind.AGENT_READ,)),
    "agents.create": ((Action.MANAGE_AGENTS,), (AuditEventKind.AGENT_CREATED,)),
    "agents.launch": (
        (Action.MANAGE_AGENTS, Action.INVOKE),
        (AuditEventKind.AGENT_LAUNCHED,),
    ),
    "agents.set_loop": ((Action.MANAGE_AGENTS,), (AuditEventKind.AGENT_LOOPED,)),
    "agents.grants": ((Action.READ_AGENTS,), (AuditEventKind.AGENT_READ,)),
    "agents.grant": ((Action.MANAGE_AGENTS,), (AuditEventKind.AGENT_GRANTED,)),
    "agents.revoke": ((Action.MANAGE_AGENTS,), (AuditEventKind.AGENT_REVOKED,)),
    "agents.pause": ((Action.MANAGE_AGENTS,), (AuditEventKind.AGENT_PAUSED,)),
    "agents.resume": ((Action.MANAGE_AGENTS,), (AuditEventKind.AGENT_RESUMED,)),
    "agents.stop": ((Action.MANAGE_AGENTS,), (AuditEventKind.AGENT_STOPPED,)),
    "agents.end": ((Action.MANAGE_AGENTS,), (AuditEventKind.AGENT_ENDED,)),
}
"""Every call of the service API's agents, with its actions and what it audits."""

PAUSED_RUN_FIELDS = (
    "run_id",
    "workflow_id",
    "invocation_id",
    "paused_at",
    "paused_children",
    "command",
)
"""What the service API says of a root run a pause stopped, and how many of its tree with it."""

SPENT_CALL_FIELDS = (
    "id",
    "kind",
    "asked",
    "provider",
    "model",
    "asked_at",
    "answered_at",
    "prompt_tokens",
    "completion_tokens",
    "cost_usd",
    "cost_basis",
    "workflow_id",
    "run_id",
    "step_id",
    "attempt",
    "root_run_id",
    "agent_id",
    "ceiling_usd",
)
"""What the spend ledger keeps of each model call: the agent a step's tree acts for too."""

SPEND_COLUMNS = {
    "model_spend": SPENT_CALL_FIELDS,
    "spend_reservations": (
        "id",
        "ceiling_usd",
        "root_run_id",
        "agent_id",
        "reserved_at",
        "expires_at",
    ),
}
"""The columns spend and its reservations are kept in."""

BUDGET_FIELDS = ("scope", "workflow_id", "agent_id", "limit_usd", "author", "set_at")
"""What a budget holds: a cap on a run, on the instance, or on one agent's runs."""

BUDGET_COLUMNS = {
    "budgets": (
        "scope",
        "workflow_id",
        "agent_id",
        "limit_usd",
        "author_name",
        "author_email",
        "set_at",
    ),
    "budget_settings": ("name", "value", "author_name", "author_email", "set_at"),
}
"""The columns budgets and their settings are kept in."""

AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

ROOT = LineageRun(workflow_id=UUID(int=1), run_id=UUID(int=2))


def columns(
    tables: Sequence[Table],
) -> dict[str, tuple[str, ...]]:
    """Return each table's columns, in the order its statement declares them."""

    declared: dict[str, tuple[str, ...]] = {}

    for table in tables:
        statement = next(statement for statement in table.statements if "CREATE TABLE" in statement)
        body = statement.split("(", 1)[1].rsplit(")", 1)[0]
        declared[table.name] = tuple(
            match.group(1)
            for line in body.splitlines()
            if (match := re.match(r"\s*([a-z_]+)\s+[A-Z]", line)) is not None
        )

    return declared


def test_an_agent_holds_what_it_holds_today() -> None:
    assert tuple(Agent.model_fields) == AGENT_FIELDS
    assert tuple(AgentChange.model_fields) == CHANGE_FIELDS
    assert tuple(AgentEnding.model_fields) == ENDING_FIELDS
    assert tuple(status.value for status in AgentStatus) == STATUSES
    assert tuple(kind.value for kind in AgentChangeKind) == CHANGES
    assert columns(AGENT_TABLES) == AGENT_COLUMNS


def test_the_service_apis_agents_answer_what_they_answer_today() -> None:
    called = {call.name: (call.actions, call.audit) for call in SERVICE_CALLS}

    assert {name: called[name] for name in called if name.startswith("agents.")} == AGENT_CALLS
    assert {name for name in dir(Agents) if not name.startswith("_")} == {
        name.removeprefix("agents.") for name in AGENT_CALLS
    }
    assert tuple(PausedRun.model_fields) == PAUSED_RUN_FIELDS
    assert tuple(PausedRuns.model_fields) == ("agent_id", "runs")


def test_the_spend_ledger_and_budgets_keep_what_they_keep_today() -> None:
    assert tuple(SpentCall.model_fields) == SPENT_CALL_FIELDS
    assert columns(MODEL_SPEND_TABLES) == SPEND_COLUMNS
    assert tuple(Budget.model_fields) == BUDGET_FIELDS
    assert BUDGET_SCOPES == ("run", "day", "week", "month")
    assert columns(BUDGET_TABLES) == BUDGET_COLUMNS


def test_a_step_reaches_the_instances_slice_its_own_agents_or_a_granted_one() -> None:
    assert tuple(scope.value for scope in ContextScope) == ("instance", "agent")

    read = ContextRead.model_validate(
        {
            "kind": "context",
            "variable": "held",
            "max_tokens": 200,
            "slice": f"agent:{UUID(int=3)}",
        }
    )

    assert read.scope == UUID(int=3)

    with pytest.raises(ValueError, match="slice"):
        ContextRead.model_validate(
            {"kind": "context", "variable": "held", "max_tokens": 200, "slice": "run:x"}
        )


def test_a_context_tool_reads_another_agents_slice_only_by_a_grant(
    memory: MemoryAccess,
) -> None:
    with pytest.raises(ToolExecutionError, match="may not read the slice of agent"):
        execute(memory, "get", {"slice": f"agent:{UUID(int=3)}"}, agent=UUID(int=4))

    with pytest.raises(ToolExecutionError, match="never writes another agent's slice"):
        execute(
            memory,
            "set",
            {"key": "k", "value": 1, "slice": f"agent:{UUID(int=3)}"},
            agent=UUID(int=4),
        )


def test_a_paused_agents_child_stops_as_its_root_does() -> None:
    agents = InMemoryAgentRepository()
    agent = agents.create("Archivist", created_by=ContextWriter(), created_at=AT)
    agents.change(agent.id, AgentChangeKind.PAUSED, changed_by=ContextWriter(), changed_at=AT)
    wiki = WikiAccess(InMemoryWikiRepository(), InMemoryRunMemory(), InMemoryCompartmentGrants())
    runner = WorkflowRunner(memory=MemoryAccess(wiki, InMemoryContextRepository(), agents))
    child = RunLineage(
        run=LineageRun(workflow_id=UUID(int=5), run_id=UUID(int=6)),
        depth=1,
        root=ROOT,
        agent_id=agent.id,
    )

    with pytest.raises(RunAgentPausedError) as stopped:
        runner._agent_halt(child, journal=None)

    assert stopped.value.run_id == UUID(int=6)
