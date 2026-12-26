"""Tests for grants that let one agent's runs read another agent's slice (ADR 0175).

A grant names the agent that reads and the agent read. It is given and
revoked as changes kept with who made them, when and why, so it stands
only between a grant and its revocation. Neither agent may have been
ended when it is given, and no agent is granted its own slice.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.agents import (
    AgentChangeKind,
    AgentEndedError,
    AgentGrant,
    AgentGrantError,
    AgentGrantKind,
    AgentNotFoundError,
    AgentRepository,
    InMemoryAgentRepository,
    SQLiteAgentRepository,
)
from azathoth.mutable_context import ContextWriter

AT = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)

WRITER = ContextWriter()

MISSING = UUID("c1750000-0000-4000-8000-0000000008ff")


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


def two(
    agents: AgentRepository,
) -> tuple[UUID, UUID]:
    """Create a reader and an agent it may be granted to read; return their IDs."""

    reader = agents.create("Courier", created_by=WRITER, created_at=AT)
    read = agents.create("Archivist", created_by=WRITER, created_at=AT)

    return reader.id, read.id


def change(
    agents: AgentRepository,
    reader: UUID,
    read: UUID,
    kind: AgentGrantKind,
    *,
    minutes: int = 0,
    reason: str | None = None,
) -> AgentGrant:
    """Give or revoke a grant, at noon plus some minutes."""

    return agents.grant(
        reader,
        read,
        kind,
        changed_by=WRITER,
        changed_at=AT + timedelta(minutes=minutes),
        reason=reason,
    )


def test_a_grant_stands_from_its_giving_until_its_revocation_and_is_kept(
    agents: AgentRepository,
) -> None:
    reader, read = two(agents)

    assert not agents.may_read(reader, read)

    given = change(agents, reader, read, AgentGrantKind.GRANTED, reason="digests")

    assert (given.kind, given.revision, given.reason) == (AgentGrantKind.GRANTED, 1, "digests")
    assert agents.may_read(reader, read)
    assert not agents.may_read(read, reader)

    change(agents, reader, read, AgentGrantKind.REVOKED, minutes=1)
    change(agents, reader, read, AgentGrantKind.GRANTED, minutes=2)

    assert agents.may_read(reader, read)
    assert [grant.kind for grant in agents.grant_history(reader, read)] == [
        AgentGrantKind.GRANTED,
        AgentGrantKind.REVOKED,
        AgentGrantKind.GRANTED,
    ]
    assert [grant.revision for grant in agents.grant_history(reader, read)] == [1, 2, 3]


def test_the_grants_that_stand_are_listed_oldest_first(
    agents: AgentRepository,
) -> None:
    reader, read = two(agents)
    third = agents.create("Scribe", created_by=WRITER, created_at=AT).id
    change(agents, read, third, AgentGrantKind.GRANTED, minutes=1)
    change(agents, reader, read, AgentGrantKind.GRANTED, minutes=2)
    change(agents, reader, third, AgentGrantKind.GRANTED, minutes=3)
    change(agents, reader, third, AgentGrantKind.REVOKED, minutes=4)

    assert [(grant.reader_id, grant.agent_id) for grant in agents.grants()] == [
        (read, third),
        (reader, read),
    ]


def test_a_grant_that_stands_is_not_given_again_nor_one_that_does_not_revoked(
    agents: AgentRepository,
) -> None:
    reader, read = two(agents)

    with pytest.raises(AgentGrantError, match="so nothing is revoked"):
        change(agents, reader, read, AgentGrantKind.REVOKED)

    change(agents, reader, read, AgentGrantKind.GRANTED)

    with pytest.raises(AgentGrantError, match=f"may read the slice of agent {read} already"):
        change(agents, reader, read, AgentGrantKind.GRANTED)

    assert len(agents.grant_history(reader, read)) == 1


def test_a_grant_names_two_agents_that_exist_neither_ended(
    agents: AgentRepository,
) -> None:
    reader, read = two(agents)

    with pytest.raises(AgentNotFoundError):
        change(agents, reader, MISSING, AgentGrantKind.GRANTED)

    with pytest.raises(AgentNotFoundError):
        change(agents, MISSING, read, AgentGrantKind.GRANTED)

    change(agents, reader, read, AgentGrantKind.GRANTED)
    agents.change(read, AgentChangeKind.ENDED, changed_by=WRITER, changed_at=AT)

    with pytest.raises(AgentEndedError):
        change(agents, read, reader, AgentGrantKind.GRANTED)

    revoked = change(agents, reader, read, AgentGrantKind.REVOKED, minutes=1)

    assert revoked.kind is AgentGrantKind.REVOKED


def test_no_agent_is_granted_its_own_slice(
    agents: AgentRepository,
) -> None:
    reader, _ = two(agents)

    with pytest.raises(ValidationError, match="reads its own slice already"):
        change(agents, reader, reader, AgentGrantKind.GRANTED)
