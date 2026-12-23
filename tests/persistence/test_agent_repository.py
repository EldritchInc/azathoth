"""Tests that agents are kept the same way in either database (ADR 0174)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from azathoth.agents import AGENT_TABLES, AgentChangeKind, AgentStatus, SqlAgentRepository
from azathoth.mutable_context import ContextWriter
from azathoth.persistence import Database

AGENT = UUID("8b000000-0000-4000-8000-000000000201")

RUN = UUID("8b000000-0000-4000-8000-000000000202")

AT = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)

BY_RUN = ContextWriter.of_run(RUN)


@pytest.fixture
def agents(
    database: Database,
) -> SqlAgentRepository:
    """Initialize the agents' tables, then open the repository over them."""

    database.initialize(AGENT_TABLES)

    return SqlAgentRepository(database)


def test_an_agent_and_every_change_to_it_are_kept(
    agents: SqlAgentRepository,
) -> None:
    agents.create("Concierge", created_by=BY_RUN, created_at=AT, agent_id=AGENT)
    agents.change(
        AGENT, AgentChangeKind.PAUSED, changed_by=BY_RUN, changed_at=AT + timedelta(minutes=1)
    )
    ended = agents.change(
        AGENT,
        AgentChangeKind.ENDED,
        changed_by=ContextWriter(),
        changed_at=AT + timedelta(minutes=2),
        reason="Ended for good — and kept.",
    )

    assert agents.agent(AGENT) == ended
    assert ended.status is AgentStatus.ENDED
    assert agents.agents() == ()
    assert agents.agents(ended=True) == (ended,)
    assert [(change.kind, change.revision) for change in agents.changes(AGENT)] == [
        (AgentChangeKind.CREATED, 1),
        (AgentChangeKind.PAUSED, 2),
        (AgentChangeKind.ENDED, 3),
    ]
