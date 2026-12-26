"""Tests for `context_get` reading another agent's slice by a grant (ADR 0175).

Given `slice: "agent:<ID>"`, `context_get` reads that agent's slice as it
stands when a grant lets the step's agent read it, and is refused without
one. `context_set` never writes another agent's slice, granted or not.
"""

from uuid import UUID

import pytest

from azathoth.agents import AgentGrantKind, InMemoryAgentRepository
from azathoth.mutable_context import ContextWriter, InMemoryContextRepository, agent_slice
from azathoth.mutable_context.memory import NO_WRITE_REFUSAL, MemoryAccess
from azathoth.tools import ToolExecutionError
from tests.tools.test_context_tools import execute
from tests.wiki.test_wiki_access import ROOT_RUN
from tests.wiki.test_wiki_shapes import GIVEN

WRITER = ContextWriter()


@pytest.fixture
def agents() -> InMemoryAgentRepository:
    """Return agents holding a reader and the agent it may read."""

    return InMemoryAgentRepository()


@pytest.fixture
def memory(
    agents: InMemoryAgentRepository,
) -> MemoryAccess:
    """Return an empty wiki and context that reach the agents."""

    from azathoth.wiki import (
        InMemoryCompartmentGrants,
        InMemoryRunMemory,
        InMemoryWikiRepository,
        WikiAccess,
    )

    wiki = WikiAccess(InMemoryWikiRepository(), InMemoryRunMemory(), InMemoryCompartmentGrants())

    return MemoryAccess(wiki, InMemoryContextRepository(), agents)


def pair(
    agents: InMemoryAgentRepository,
    memory: MemoryAccess,
    *,
    granted: bool,
) -> tuple[UUID, UUID]:
    """Create a reader and an agent whose slice holds a tone; grant the read if asked."""

    reader = agents.create("Courier", created_by=WRITER, created_at=GIVEN).id
    read = agents.create("Archivist", created_by=WRITER, created_at=GIVEN).id
    memory.context.set_value(
        agent_slice(read), "tone", "formal", written_by=WRITER, written_at=GIVEN
    )

    if granted:
        agents.grant(reader, read, AgentGrantKind.GRANTED, changed_by=WRITER, changed_at=GIVEN)

    return reader, read


@pytest.mark.parametrize("production", [True, False])
def test_a_granted_agents_slice_is_read_as_it_stands(
    agents: InMemoryAgentRepository,
    memory: MemoryAccess,
    production: bool,
) -> None:
    reader, read = pair(agents, memory, granted=True)

    got = execute(
        memory,
        "get",
        {"key": "tone", "slice": agent_slice(read)},
        agent=reader,
        production=production,
    )

    assert got["values"] == {"tone": "formal"}
    assert isinstance(got["read"], dict)
    assert got["read"]["target"] == {"slice": agent_slice(read), "key": "tone"}


def test_an_agents_slice_no_grant_lets_the_step_read_is_refused(
    agents: InMemoryAgentRepository,
    memory: MemoryAccess,
) -> None:
    reader, read = pair(agents, memory, granted=False)

    with pytest.raises(
        ToolExecutionError,
        match=(
            f"^Agent {reader} may not read the slice of agent {read}; grant it with "
            f"`azathoth agent grant {reader} --reads {read}`.$"
        ),
    ):
        execute(memory, "get", {"slice": agent_slice(read)}, agent=reader)


def test_a_revoked_grant_lets_no_read_after_it(
    agents: InMemoryAgentRepository,
    memory: MemoryAccess,
) -> None:
    reader, read = pair(agents, memory, granted=True)
    execute(memory, "get", {"slice": agent_slice(read)}, agent=reader)
    agents.grant(reader, read, AgentGrantKind.REVOKED, changed_by=WRITER, changed_at=GIVEN)

    with pytest.raises(ToolExecutionError, match="may not read the slice"):
        execute(memory, "get", {"slice": agent_slice(read)}, agent=reader)


def test_a_run_acting_for_no_agent_reads_no_agents_slice(
    agents: InMemoryAgentRepository,
    memory: MemoryAccess,
) -> None:
    _, read = pair(agents, memory, granted=True)

    with pytest.raises(ToolExecutionError, match="acts for no agent"):
        execute(memory, "get", {"slice": agent_slice(read)})


def test_another_agents_slice_is_never_written_granted_or_not(
    agents: InMemoryAgentRepository,
    memory: MemoryAccess,
) -> None:
    reader, read = pair(agents, memory, granted=True)

    with pytest.raises(ToolExecutionError, match=f"^{NO_WRITE_REFUSAL}$"):
        execute(
            memory,
            "set",
            {"key": "tone", "value": "brisk", "slice": agent_slice(read)},
            agent=reader,
        )

    assert memory.context.value(agent_slice(read), "tone") is not None
    assert len(memory.context.history(agent_slice(read))) == 1


def test_naming_its_own_agents_slice_by_id_reaches_it_as_agent_does(
    agents: InMemoryAgentRepository,
    memory: MemoryAccess,
) -> None:
    reader, _ = pair(agents, memory, granted=False)

    written = execute(
        memory, "set", {"key": "tone", "value": "warm", "slice": agent_slice(reader)}, agent=reader
    )["value"]
    got = execute(memory, "get", {"slice": agent_slice(reader)}, agent=reader)

    assert isinstance(written, dict)
    assert written["slice"] == agent_slice(reader)
    assert got["values"] == {"tone": "warm"}


def test_a_root_runs_slice_is_not_a_slice_a_step_names(
    agents: InMemoryAgentRepository,
    memory: MemoryAccess,
) -> None:
    reader, _ = pair(agents, memory, granted=False)

    with pytest.raises(ToolExecutionError, match="a step reaches the `instance` slice or its"):
        execute(memory, "get", {"slice": f"run:{ROOT_RUN}"}, agent=reader)
