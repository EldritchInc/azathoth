"""Tests for what an agent is and where agents are kept (ADR 0174).

An agent is active from its creation, can be paused and resumed, stopped
and resumed, and ended for ever, keeping a tombstone. Every change is kept
in the order made, and none is ever changed or removed.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.agents import (
    AGENT_TABLES,
    Agent,
    AgentChangeKind,
    AgentChangeRefusedError,
    AgentEndedError,
    AgentNotFoundError,
    AgentRepository,
    AgentStatus,
    InMemoryAgentRepository,
    SQLiteAgentRepository,
)
from azathoth.mutable_context import ContextWriter
from azathoth.persistence.repositories import SCHEMA_TABLES, open_repositories
from azathoth.revisions import Author

AGENT = UUID("8b000000-0000-4000-8000-000000000101")

OTHER = UUID("8b000000-0000-4000-8000-000000000102")

RUN = UUID("8b000000-0000-4000-8000-000000000103")

AT = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)

BY_OPERATOR = ContextWriter.of_author(Author(name="Eris", email="eris@example.com"))

BY_RUN = ContextWriter.of_run(RUN)


@pytest.fixture(params=["memory", "sqlite"])
def store(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[AgentRepository]:
    yield (
        InMemoryAgentRepository()
        if request.param == "memory"
        else SQLiteAgentRepository(tmp_path / "azathoth.db")
    )


def at(
    minutes: int,
) -> datetime:
    """Return a moment some minutes after the first."""

    return AT + timedelta(minutes=minutes)


def change(
    store: AgentRepository,
    kind: AgentChangeKind,
    minutes: int,
    reason: str | None = None,
) -> Agent:
    """Make a change to the agent, as the operator, some minutes after the first."""

    return store.change(AGENT, kind, changed_by=BY_OPERATOR, changed_at=at(minutes), reason=reason)


def test_a_created_agent_is_active_at_its_first_revision(
    store: AgentRepository,
) -> None:
    agent = store.create("Concierge", created_by=BY_OPERATOR, created_at=AT, agent_id=AGENT)

    assert agent == Agent(
        id=AGENT,
        name="Concierge",
        status=AgentStatus.ACTIVE,
        revision=1,
        created_by=BY_OPERATOR,
        created_at=AT,
        changed_at=AT,
    )
    assert store.agent(AGENT) == agent
    assert [(each.kind, each.revision) for each in store.changes(AGENT)] == [
        (AgentChangeKind.CREATED, 1)
    ]


def test_an_agent_created_without_an_id_is_given_a_new_one(
    store: AgentRepository,
) -> None:
    first = store.create("One", created_by=BY_RUN, created_at=AT)
    second = store.create("One", created_by=BY_RUN, created_at=AT)

    assert first.id != second.id
    assert first.created_by == BY_RUN


def test_an_agent_is_paused_resumed_stopped_and_resumed(
    store: AgentRepository,
) -> None:
    store.create("Concierge", created_by=BY_OPERATOR, created_at=AT, agent_id=AGENT)

    seen = [
        change(store, AgentChangeKind.PAUSED, 1).status,
        change(store, AgentChangeKind.RESUMED, 2).status,
        change(store, AgentChangeKind.STOPPED, 3, "too chatty").status,
        change(store, AgentChangeKind.RESUMED, 4).status,
    ]
    agent = store.agent(AGENT)

    assert seen == [
        AgentStatus.PAUSED,
        AgentStatus.ACTIVE,
        AgentStatus.STOPPED,
        AgentStatus.ACTIVE,
    ]
    assert agent is not None
    assert (agent.revision, agent.changed_at, agent.ending) == (5, at(4), None)
    assert [(each.kind, each.revision, each.reason) for each in store.changes(AGENT)] == [
        (AgentChangeKind.CREATED, 1, None),
        (AgentChangeKind.PAUSED, 2, None),
        (AgentChangeKind.RESUMED, 3, None),
        (AgentChangeKind.STOPPED, 4, "too chatty"),
        (AgentChangeKind.RESUMED, 5, None),
    ]


def test_an_ended_agent_keeps_a_tombstone_and_is_never_changed_again(
    store: AgentRepository,
) -> None:
    store.create("Concierge", created_by=BY_OPERATOR, created_at=AT, agent_id=AGENT)
    change(store, AgentChangeKind.PAUSED, 1)
    ended = change(store, AgentChangeKind.ENDED, 2, "replaced")

    assert ended.status is AgentStatus.ENDED
    assert ended.ending is not None
    assert (ended.ending.ended_by, ended.ending.ended_at, ended.ending.reason) == (
        BY_OPERATOR,
        at(2),
        "replaced",
    )

    for kind in AgentChangeKind:
        with pytest.raises(AgentEndedError, match=f"Agent {AGENT} was ended"):
            change(store, kind, 3)

    assert store.agent(AGENT) == ended
    assert len(store.changes(AGENT)) == 3


@pytest.mark.parametrize(
    ("first", "refused"),
    [
        ((), AgentChangeKind.RESUMED),
        ((AgentChangeKind.PAUSED,), AgentChangeKind.PAUSED),
        ((AgentChangeKind.STOPPED,), AgentChangeKind.PAUSED),
        ((AgentChangeKind.STOPPED,), AgentChangeKind.STOPPED),
        ((), AgentChangeKind.CREATED),
    ],
)
def test_a_change_its_status_does_not_allow_is_refused_and_nothing_kept(
    store: AgentRepository,
    first: tuple[AgentChangeKind, ...],
    refused: AgentChangeKind,
) -> None:
    store.create("Concierge", created_by=BY_OPERATOR, created_at=AT, agent_id=AGENT)

    for minutes, kind in enumerate(first, start=1):
        change(store, kind, minutes)

    before = store.agent(AGENT)

    with pytest.raises(AgentChangeRefusedError, match="so it cannot be"):
        change(store, refused, 9)

    assert store.agent(AGENT) == before
    assert len(store.changes(AGENT)) == 1 + len(first)


def test_an_unknown_agent_is_none_and_cannot_be_changed(
    store: AgentRepository,
) -> None:
    assert store.agent(OTHER) is None
    assert store.changes(OTHER) == ()

    with pytest.raises(AgentNotFoundError, match=f"No agent has ID {OTHER}."):
        store.change(OTHER, AgentChangeKind.PAUSED, changed_by=BY_OPERATOR, changed_at=AT)


def test_an_id_is_never_given_twice(
    store: AgentRepository,
) -> None:
    store.create("Concierge", created_by=BY_OPERATOR, created_at=AT, agent_id=AGENT)

    with pytest.raises(ValueError, match="already"):
        store.create("Again", created_by=BY_OPERATOR, created_at=AT, agent_id=AGENT)

    assert len(store.changes(AGENT)) == 1


def test_agents_are_listed_oldest_first_and_the_ended_only_when_asked(
    store: AgentRepository,
) -> None:
    store.create("Second", created_by=BY_OPERATOR, created_at=at(1), agent_id=OTHER)
    store.create("First", created_by=BY_OPERATOR, created_at=AT, agent_id=AGENT)
    change(store, AgentChangeKind.ENDED, 2)

    assert [agent.name for agent in store.agents()] == ["Second"]
    assert [agent.name for agent in store.agents(ended=True)] == ["First", "Second"]


@pytest.mark.parametrize("name", ["", " Concierge", "Concierge ", "two\nlines", "x" * 256])
def test_a_name_that_is_not_one_line_with_no_space_around_it_is_refused(
    store: AgentRepository,
    name: str,
) -> None:
    with pytest.raises(ValueError, match="An agent's name is"):
        store.create(name, created_by=BY_OPERATOR, created_at=AT, agent_id=AGENT)

    assert store.agent(AGENT) is None


def test_a_reason_longer_than_a_thousand_characters_is_refused(
    store: AgentRepository,
) -> None:
    store.create("Concierge", created_by=BY_OPERATOR, created_at=AT, agent_id=AGENT)

    with pytest.raises(ValidationError):
        change(store, AgentChangeKind.ENDED, 1, "x" * 1001)

    agent = store.agent(AGENT)

    assert agent is not None
    assert agent.status is AgentStatus.ACTIVE


def test_an_agent_has_a_tombstone_exactly_when_it_was_ended() -> None:
    agent = Agent(
        id=AGENT,
        name="Concierge",
        status=AgentStatus.ACTIVE,
        revision=1,
        created_by=BY_OPERATOR,
        created_at=AT,
        changed_at=AT,
    )

    with pytest.raises(ValidationError, match="exactly when it was ended"):
        Agent.model_validate({**agent.model_dump(), "status": "ended"})


def test_an_instance_opens_its_agents_and_its_schema_has_their_tables(
    tmp_path: Path,
) -> None:
    repositories = open_repositories(tmp_path / "azathoth.db")
    agent = repositories.agents.create("Concierge", created_by=BY_OPERATOR, created_at=AT)

    assert open_repositories(tmp_path / "azathoth.db").agents.agent(agent.id) == agent
    assert all(table in SCHEMA_TABLES for table in AGENT_TABLES)
    assert [table.name for table in AGENT_TABLES] == ["agents", "agent_changes", "agent_grants"]
