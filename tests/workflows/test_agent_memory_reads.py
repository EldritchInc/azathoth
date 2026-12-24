"""Tests for a step's declared reads of the slice of the agent its run acts for (ADR 0174).

A `context` read with `slice: "agent"` reads the agent's slice as a read of
the instance's reads the instance's, with a trial tree's own slice of it
over it, and fails in a run that acts for no agent. A read of the
instance's names no slice, so it is kept, and digested, as it always was.
"""

from uuid import UUID

import pytest

from azathoth.context import Context, RunLineage
from azathoth.mutable_context import ContextWriter, agent_slice, run_agent_slice
from azathoth.mutable_context.memory import (
    ContextReach,
    ContextScope,
    ContextScopeError,
    MemoryAccess,
    context_reach,
)
from azathoth.workflows import (
    ContextRead,
    MemoryReadKind,
    RecordedRead,
    WorkflowMemoryReadError,
    describe_read,
    describe_recorded,
    read_memory,
)
from tests.wiki.test_wiki_shapes import GIVEN
from tests.workflows.test_memory_reads import NOW, STEP_ID, alices, lineage, memory, put, stores

__all__ = ["memory", "stores"]

AGENT = UUID("8b000000-0000-4000-8000-000000000801")


def acting(
    *,
    production: bool,
    agent: UUID | None = AGENT,
) -> RunLineage:
    """Return the lineage of Alice's root run, production or not, acting for an agent or none."""

    return lineage().model_copy(update={"production": production, "agent_id": agent})


def agents(
    memory: MemoryAccess,
    key: str,
    value: str,
    slice_id: str = agent_slice(AGENT),
) -> None:
    """Set a key of the agent's slice, or of another, as an operator."""

    memory.context.set_value(slice_id, key, value, written_by=ContextWriter(), written_at=GIVEN)


def reading(
    memory: MemoryAccess,
    read: ContextRead,
    run: RunLineage | None,
) -> dict[str, object]:
    """Read one context read as Alice's run of this lineage, and return its event's payload."""

    (event,) = read_memory(
        (read,),
        step_id=STEP_ID,
        context=Context(),
        access=memory,
        reader=alices(memory),
        at=NOW,
        lineage=run,
    )

    return dict(event.payload)


# What a lineage reaches


def test_production_reaches_the_instances_slice_or_its_agents() -> None:
    run = acting(production=True)

    assert context_reach(run) == ContextReach(read="instance", over=None)
    assert context_reach(run, ContextScope.AGENT) == ContextReach(
        read=agent_slice(AGENT), over=None
    )
    assert context_reach(run, ContextScope.AGENT).written == agent_slice(AGENT)


def test_a_trial_tree_reaches_its_own_slice_over_the_instances_or_its_agents() -> None:
    run = acting(production=False)
    root = run.root.run_id

    assert context_reach(run) == ContextReach(read="instance", over=f"run:{root}")
    assert context_reach(run, ContextScope.AGENT) == ContextReach(
        read=agent_slice(AGENT), over=run_agent_slice(root, AGENT)
    )
    assert context_reach(run, ContextScope.AGENT).written == run_agent_slice(root, AGENT)


@pytest.mark.parametrize("production", [True, False])
def test_a_tree_acting_for_no_agent_reaches_no_agents_slice(
    production: bool,
) -> None:
    with pytest.raises(ContextScopeError, match="acts for no agent"):
        context_reach(acting(production=production, agent=None), ContextScope.AGENT)

    with pytest.raises(ContextScopeError, match="acts for no agent"):
        context_reach(None, ContextScope.AGENT)


# Declaring a read


def test_a_read_of_the_agents_slice_is_kept_naming_it() -> None:
    read = ContextRead(variable="held", key="tone", max_tokens=200, slice=ContextScope.AGENT)

    assert read.model_dump(mode="json") == {
        "kind": "context",
        "variable": "held",
        "max_tokens": 200,
        "key": "tone",
        "slice": "agent",
    }
    assert read.scope is ContextScope.AGENT
    assert describe_read(read) == "held: the agent's context's value of tone, up to 200 tokens"


def test_a_read_naming_the_instances_slice_is_kept_as_one_naming_none() -> None:
    named = ContextRead.model_validate(
        {"kind": "context", "variable": "held", "max_tokens": 200, "slice": "instance"}
    )

    assert named == ContextRead(variable="held", max_tokens=200)
    assert "slice" not in named.model_dump(mode="json")
    assert named.scope is ContextScope.INSTANCE
    assert describe_read(named) == "held: every value of the context, up to 200 tokens"


def test_a_read_naming_any_other_slice_is_refused() -> None:
    with pytest.raises(ValueError, match="slice"):
        ContextRead.model_validate(
            {"kind": "context", "variable": "held", "max_tokens": 200, "slice": "agents"}
        )


# Reading


def test_a_production_run_reads_its_agents_slice(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "the instance's")
    agents(memory, "tone", "the agent's")

    payload = reading(
        memory,
        ContextRead(variable="held", key="tone", max_tokens=800, slice=ContextScope.AGENT),
        acting(production=True),
    )

    assert payload["text"] == 'tone = "the agent\'s"'
    assert payload["target"] == {"slice": agent_slice(AGENT), "key": "tone"}
    assert payload["revision"] == 1


def test_a_trial_run_reads_its_trees_slice_over_its_agents(
    memory: MemoryAccess,
) -> None:
    run = acting(production=False)
    tree = run_agent_slice(run.root.run_id, AGENT)
    agents(memory, "tone", "the agent's")
    agents(memory, "pace", "slow")
    agents(memory, "tone", "trial", slice_id=tree)

    payload = reading(
        memory, ContextRead(variable="held", max_tokens=800, slice=ContextScope.AGENT), run
    )

    assert payload["text"] == 'pace = "slow"\ntone = "trial"'
    assert payload["target"] == {"slice": agent_slice(AGENT), "key": None, "over": tree}
    assert payload["revision"] == 2


def test_a_run_acting_for_an_agent_still_reads_the_instances_slice_unless_it_names_its_agents(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "the instance's")
    agents(memory, "tone", "the agent's")

    payload = reading(
        memory, ContextRead(variable="held", key="tone", max_tokens=800), acting(production=True)
    )

    assert payload["text"] == 'tone = "the instance\'s"'
    assert payload["target"] == {"slice": "instance", "key": "tone"}


@pytest.mark.parametrize("run", [acting(production=True, agent=None), None])
def test_a_read_of_the_agents_slice_fails_in_a_run_acting_for_none(
    memory: MemoryAccess,
    run: RunLineage | None,
) -> None:
    with pytest.raises(WorkflowMemoryReadError, match="acts for no agent"):
        reading(memory, ContextRead(variable="held", max_tokens=800, slice=ContextScope.AGENT), run)


def test_a_recorded_read_of_the_agents_slice_says_so() -> None:
    recorded = RecordedRead(
        variable="held",
        kind=MemoryReadKind.CONTEXT,
        target={"slice": agent_slice(AGENT), "key": None},
        revision=3,
        digest="a" * 64,
    )

    assert describe_recorded(recorded) == (
        "held: every value of the agent's context at revision 3, digest aaaaaaaaaaaa"
    )
