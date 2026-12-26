"""Tests for a declared read of another agent's slice, by a grant (ADR 0175).

A `context` read names `agent:` and another agent's ID, kept under that
name, and reads that agent's slice as it stands when a grant lets the
run's agent read it; without one the step's read fails.
"""

from collections.abc import Iterator
from uuid import UUID

import pytest

from azathoth.agents import AgentGrantKind, InMemoryAgentRepository
from azathoth.mutable_context import ContextWriter, InMemoryContextRepository, agent_slice
from azathoth.mutable_context.memory import MemoryAccess
from azathoth.wiki import CompartmentGrant, InMemoryCompartmentGrants, WikiAccess
from azathoth.workflows import ContextRead, WorkflowMemoryReadError, describe_read
from tests.wiki.test_wiki_shapes import GIVEN
from tests.workflows.test_agent_memory_reads import acting, agents, reading
from tests.workflows.test_memory_reads import Stores, stores

__all__ = ["stores"]

WRITER = ContextWriter()

READER = UUID("c1750000-0000-4000-8000-000000000901")

READ = UUID("c1750000-0000-4000-8000-000000000902")


@pytest.fixture
def held() -> InMemoryAgentRepository:
    """Return the reader and the agent it may be granted to read."""

    kept = InMemoryAgentRepository()
    kept.create("Courier", created_by=WRITER, created_at=GIVEN, agent_id=READER)
    kept.create("Archivist", created_by=WRITER, created_at=GIVEN, agent_id=READ)

    return kept


@pytest.fixture
def memory(
    stores: Stores,
    held: InMemoryAgentRepository,
) -> Iterator[MemoryAccess]:
    """Return the wiki, with team:a granted Alice, an empty context, and the agents."""

    grants = InMemoryCompartmentGrants()
    grants.grant(CompartmentGrant(principal="Alice", compartment="team:a", granted_at=GIVEN))

    yield MemoryAccess(WikiAccess(*stores, grants), InMemoryContextRepository(), held)


def test_a_read_of_another_agents_slice_is_kept_naming_it() -> None:
    read = ContextRead.model_validate(
        {"kind": "context", "variable": "held", "max_tokens": 200, "slice": agent_slice(READ)}
    )

    assert read.slice == agent_slice(READ)
    assert read.scope == READ
    assert read.model_dump(mode="json")["slice"] == f"agent:{READ}"
    assert describe_read(read) == f"held: every value of agent {READ}'s context, up to 200 tokens"


@pytest.mark.parametrize("named", ["agents", f"run:{READ}", "agent:not-an-id", f"agent:{READ}/x"])
def test_a_read_naming_no_slice_a_step_reads_is_refused(
    named: str,
) -> None:
    with pytest.raises(ValueError, match="A step reaches the `instance` slice"):
        ContextRead.model_validate(
            {"kind": "context", "variable": "held", "max_tokens": 200, "slice": named}
        )


@pytest.mark.parametrize("production", [True, False])
def test_a_granted_agents_slice_is_read_as_it_stands(
    memory: MemoryAccess,
    held: InMemoryAgentRepository,
    production: bool,
) -> None:
    agents(memory, "tone", "formal", agent_slice(READ))
    held.grant(READER, READ, AgentGrantKind.GRANTED, changed_by=WRITER, changed_at=GIVEN)

    payload = reading(
        memory,
        ContextRead(variable="held", key="tone", max_tokens=800, slice=agent_slice(READ)),
        acting(production=production, agent=READER),
    )

    assert payload["text"] == 'tone = "formal"'
    assert payload["target"] == {"slice": agent_slice(READ), "key": "tone"}


def test_an_agents_slice_no_grant_lets_the_run_read_fails_the_read(
    memory: MemoryAccess,
) -> None:
    with pytest.raises(WorkflowMemoryReadError, match=f"may not read the slice of agent {READ}"):
        reading(
            memory,
            ContextRead(variable="held", max_tokens=800, slice=agent_slice(READ)),
            acting(production=True, agent=READER),
        )
