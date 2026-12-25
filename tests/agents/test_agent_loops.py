"""Tests for the workflow an agent loops on, kept as a change of its own (ADR 0175).

An agent may be created looping on a workflow, and a `looped` change names
another or clears it in any status but ended, leaving the status as it
was. Every such change is kept with the workflow it named.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.agents import (
    AgentChange,
    AgentChangeKind,
    AgentEndedError,
    AgentRepository,
    AgentStatus,
    InMemoryAgentRepository,
    SQLiteAgentRepository,
)
from azathoth.mutable_context import ContextWriter

AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

WRITER = ContextWriter()

LOOP = UUID("c1750000-0000-4000-8000-000000000501")

OTHER_LOOP = UUID("c1750000-0000-4000-8000-000000000502")


@pytest.fixture(params=["memory", "sqlite"])
def agents(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[AgentRepository]:
    """Return an empty store of agents, in memory and in SQLite in turn."""

    if request.param == "memory":
        yield InMemoryAgentRepository()
    else:
        yield SQLiteAgentRepository(tmp_path / "azathoth.db")


def test_an_agent_is_created_looping_on_a_workflow(
    agents: AgentRepository,
) -> None:
    agent = agents.create("Archivist", created_by=WRITER, created_at=AT, loop_workflow_id=LOOP)

    (created,) = agents.changes(agent.id)

    assert agent.loop_workflow_id == LOOP
    assert agents.agent(agent.id) == agent
    assert (created.kind, created.loop_workflow_id) == (AgentChangeKind.CREATED, LOOP)


def test_a_looped_change_names_or_clears_the_loop_and_keeps_the_status(
    agents: AgentRepository,
) -> None:
    agent = agents.create("Archivist", created_by=WRITER, created_at=AT)
    agents.change(agent.id, AgentChangeKind.PAUSED, changed_by=WRITER, changed_at=AT)

    named = agents.change(
        agent.id,
        AgentChangeKind.LOOPED,
        changed_by=WRITER,
        changed_at=AT,
        reason="nightly digest",
        loop_workflow_id=LOOP,
    )
    other = agents.change(
        agent.id,
        AgentChangeKind.LOOPED,
        changed_by=WRITER,
        changed_at=AT,
        loop_workflow_id=OTHER_LOOP,
    )
    cleared = agents.change(agent.id, AgentChangeKind.LOOPED, changed_by=WRITER, changed_at=AT)

    assert (named.status, named.loop_workflow_id, named.revision) == (AgentStatus.PAUSED, LOOP, 3)
    assert other.loop_workflow_id == OTHER_LOOP
    assert (cleared.status, cleared.loop_workflow_id) == (AgentStatus.PAUSED, None)
    assert [(change.kind, change.loop_workflow_id) for change in agents.changes(agent.id)] == [
        (AgentChangeKind.CREATED, None),
        (AgentChangeKind.PAUSED, None),
        (AgentChangeKind.LOOPED, LOOP),
        (AgentChangeKind.LOOPED, OTHER_LOOP),
        (AgentChangeKind.LOOPED, None),
    ]


def test_another_change_keeps_the_loop(
    agents: AgentRepository,
) -> None:
    agent = agents.create("Archivist", created_by=WRITER, created_at=AT, loop_workflow_id=LOOP)

    stopped = agents.change(agent.id, AgentChangeKind.STOPPED, changed_by=WRITER, changed_at=AT)

    assert stopped.loop_workflow_id == LOOP
    assert agents.changes(agent.id)[-1].loop_workflow_id is None


def test_an_ended_agents_loop_is_never_changed(
    agents: AgentRepository,
) -> None:
    agent = agents.create("Archivist", created_by=WRITER, created_at=AT)
    agents.change(agent.id, AgentChangeKind.ENDED, changed_by=WRITER, changed_at=AT)

    with pytest.raises(AgentEndedError):
        agents.change(
            agent.id,
            AgentChangeKind.LOOPED,
            changed_by=WRITER,
            changed_at=AT,
            loop_workflow_id=LOOP,
        )


def test_only_a_creation_or_a_looped_change_names_a_loop() -> None:
    with pytest.raises(ValidationError, match="Only an agent's creation or a looped change"):
        AgentChange(
            agent_id=UUID(int=1),
            kind=AgentChangeKind.PAUSED,
            revision=2,
            changed_by=WRITER,
            changed_at=AT,
            loop_workflow_id=LOOP,
        )
