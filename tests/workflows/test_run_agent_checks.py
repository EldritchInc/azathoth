"""Tests for how a run checks the agent its tree acts for before each layer (ADRs 0174 and 0175).

An active agent's run carries on, and so does any run that acts for no
agent or whose memory reaches no agents. A paused agent stops a run of any
depth, recording so in its journal. A stopped or ended
agent, or one that cannot be found, halts a run of any depth. A journal
names the runs paused for an agent until each is resumed.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from azathoth.agents import AgentChangeKind, InMemoryAgentRepository
from azathoth.context import LineageRun, RunLineage
from azathoth.mutable_context import ContextWriter, InMemoryContextRepository
from azathoth.mutable_context.memory import MemoryAccess
from azathoth.persistence.repositories import open_repositories
from azathoth.wiki import (
    InMemoryCompartmentGrants,
    InMemoryRunMemory,
    InMemoryWikiRepository,
    WikiAccess,
)
from azathoth.workflows import (
    InMemoryRunJournalRepository,
    JournalRunPaused,
    JournalRunResumed,
    RunAgentEndedError,
    RunAgentPausedError,
    RunAgentStoppedError,
    RunJournalEntry,
    RunJournalRepository,
    WorkflowRunner,
    agent_halt,
)

AT = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

WRITER = ContextWriter()

ROOT = LineageRun(workflow_id=UUID(int=1), run_id=UUID(int=2))


def memory(
    agents: InMemoryAgentRepository | None,
) -> MemoryAccess:
    """Return an empty wiki and context, reaching these agents, or none."""

    wiki = WikiAccess(InMemoryWikiRepository(), InMemoryRunMemory(), InMemoryCompartmentGrants())

    return MemoryAccess(wiki, InMemoryContextRepository(), agents)


def lineage(
    agent_id: UUID | None,
    *,
    depth: int = 0,
) -> RunLineage:
    """Return a run's lineage at a depth of its tree, acting for an agent or none."""

    run = ROOT if depth == 0 else LineageRun(workflow_id=UUID(int=3), run_id=UUID(int=4))

    return RunLineage(run=run, depth=depth, root=ROOT, agent_id=agent_id)


def agents_with(
    *changes: AgentChangeKind,
) -> tuple[InMemoryAgentRepository, UUID]:
    """Return agents holding one, changed as given, and its ID."""

    agents = InMemoryAgentRepository()
    agent = agents.create("Archivist", created_by=WRITER, created_at=AT)

    for kind in changes:
        agents.change(agent.id, kind, changed_by=WRITER, changed_at=AT, reason=None)

    return agents, agent.id


def checked(
    agents: InMemoryAgentRepository | None,
    run: RunLineage,
) -> RuntimeError | None:
    """Return what a runner over these agents halts a run of this lineage with, if anything."""

    return WorkflowRunner(memory=memory(agents))._agent_halt(run, journal=None)


def test_an_active_agents_run_carries_on() -> None:
    agents, agent_id = agents_with()

    assert checked(agents, lineage(agent_id)) is None


def test_a_run_acting_for_no_agent_or_reaching_no_agents_carries_on() -> None:
    agents, agent_id = agents_with(AgentChangeKind.STOPPED)

    assert checked(agents, lineage(None)) is None
    assert checked(None, lineage(agent_id)) is None


def test_a_paused_agent_stops_its_root_run() -> None:
    agents, agent_id = agents_with(AgentChangeKind.PAUSED)

    with pytest.raises(RunAgentPausedError) as stopped:
        checked(agents, lineage(agent_id))

    assert (stopped.value.agent_id, stopped.value.run_id) == (agent_id, ROOT.run_id)
    assert str(stopped.value) == (
        f"Agent {agent_id} is paused, so run {ROOT.run_id} stopped before its next step; "
        "resuming the agent resumes it."
    )


def test_a_paused_agent_stops_its_child_run_too() -> None:
    agents, agent_id = agents_with(AgentChangeKind.PAUSED)

    with pytest.raises(RunAgentPausedError) as stopped:
        checked(agents, lineage(agent_id, depth=1))

    assert stopped.value.run_id == UUID(int=4)


@pytest.mark.parametrize("depth", [0, 1])
def test_a_stopped_or_ended_agent_halts_a_run_of_any_depth(
    depth: int,
) -> None:
    stopped, stopped_id = agents_with(AgentChangeKind.STOPPED)
    ended, ended_id = agents_with(AgentChangeKind.ENDED)

    halted = checked(stopped, lineage(stopped_id, depth=depth))
    gone = checked(ended, lineage(ended_id, depth=depth))

    assert isinstance(halted, RunAgentStoppedError)
    assert str(halted) == f"Agent {stopped_id} was stopped, so the run stopped here."
    assert isinstance(gone, RunAgentEndedError)
    assert str(gone) == f"Agent {ended_id} was ended, so the run stopped here."


def test_an_agent_that_cannot_be_found_halts_a_run_as_one_ended() -> None:
    missing = uuid4()
    halted = agent_halt(missing, None)

    assert isinstance(halted, RunAgentEndedError)
    assert str(halted) == f"No agent has ID {missing}, so the run stopped here."
    assert isinstance(checked(InMemoryAgentRepository(), lineage(missing)), RunAgentEndedError)


# The journal


def entry(
    run_id: UUID,
    position: int,
    event: JournalRunPaused | JournalRunResumed,
    *,
    minutes: int = 0,
) -> RunJournalEntry:
    """Return one entry of a run's journal."""

    return RunJournalEntry(
        run_id=run_id,
        position=position,
        workflow_id=ROOT.workflow_id,
        recorded_at=AT + timedelta(minutes=minutes),
        event=event,
    )


@pytest.fixture(params=["memory", "sqlite"])
def journal(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> RunJournalRepository:
    """Return an empty journal, in memory and in SQLite in turn."""

    if request.param == "memory":
        return InMemoryRunJournalRepository()

    return open_repositories(tmp_path / "azathoth.db").run_journal


def test_a_journal_names_the_runs_paused_for_an_agent_until_each_is_resumed(
    journal: RunJournalRepository,
) -> None:
    agent, other = uuid4(), uuid4()
    first, second, resumed, theirs = uuid4(), uuid4(), uuid4(), uuid4()
    pause = JournalRunPaused(agent_id=agent, paused_at=AT)

    journal.append(entry(first, 1, pause, minutes=1))
    journal.append(entry(resumed, 1, pause, minutes=2))
    journal.append(entry(resumed, 2, JournalRunResumed(resumed_at=AT), minutes=3))
    journal.append(entry(theirs, 1, JournalRunPaused(agent_id=other, paused_at=AT), minutes=4))
    journal.append(entry(second, 1, pause, minutes=5))

    assert journal.paused_runs(agent) == (first, second)
    assert journal.paused_runs(other) == (theirs,)
    assert journal.paused_runs(uuid4()) == ()
