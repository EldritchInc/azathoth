"""Tests for the context tools reaching the slice of the agent a step's run acts for (ADR 0174).

Given `slice: "agent"`, `context_get` and `context_set` reach the agent's
slice as they reach the instance's: production reads and writes it, and
any other tree writes its own slice of it and reads the agent's values
with those over them. A run that acts for no agent has no agent's slice.
"""

from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    ContextWriter,
    agent_slice,
    run_agent_slice,
)
from azathoth.mutable_context.memory import MemoryAccess
from azathoth.tools import ToolExecutionError
from tests.tools.test_context_tools import execute, memory, put
from tests.wiki.test_wiki_access import ROOT_RUN
from tests.wiki.test_wiki_shapes import GIVEN

__all__ = ["memory"]

AGENT = UUID("8b000000-0000-4000-8000-000000000701")


def held(
    value: JsonValue,
) -> dict[str, JsonValue]:
    """Return what a set returned, as a value it kept."""

    assert isinstance(value, dict)

    return value


def test_a_production_step_reads_and_writes_its_agents_slice(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "the instance's")

    written = held(
        execute(
            memory, "set", {"key": "tone", "value": "the agent's", "slice": "agent"}, agent=AGENT
        )["value"]
    )
    read = execute(memory, "get", {"key": "tone", "slice": "agent"}, agent=AGENT)

    assert written["slice"] == agent_slice(AGENT)
    assert written["revision"] == 1
    assert read["values"] == {"tone": "the agent's"}
    assert read["read"] == {
        "kind": "context",
        "target": {"slice": agent_slice(AGENT), "key": "tone"},
        "revision": 1,
        "digest": held(read["read"])["digest"],
        "cut": 0,
    }
    assert memory.context.value(CONTEXT_INSTANCE_SLICE, "tone") is not None
    assert execute(memory, "get", {"key": "tone"}, agent=AGENT)["values"] == {
        "tone": "the instance's"
    }


def test_a_trial_step_writes_its_trees_slice_of_the_agents_and_reads_it_over_the_agents(
    memory: MemoryAccess,
) -> None:
    memory.context.set_value(
        agent_slice(AGENT),
        "tone",
        "the agent's",
        written_by=ContextWriter(),
        written_at=GIVEN,
    )
    memory.context.set_value(
        agent_slice(AGENT),
        "pace",
        "slow",
        written_by=ContextWriter(),
        written_at=GIVEN,
    )

    written = held(
        execute(
            memory,
            "set",
            {"key": "tone", "value": "trial", "slice": "agent"},
            production=False,
            agent=AGENT,
        )["value"]
    )
    read = execute(memory, "get", {"slice": "agent"}, production=False, agent=AGENT)

    assert written["slice"] == run_agent_slice(ROOT_RUN, AGENT)
    assert read["values"] == {"pace": "slow", "tone": "trial"}
    assert held(read["read"])["target"] == {
        "slice": agent_slice(AGENT),
        "key": None,
        "over": run_agent_slice(ROOT_RUN, AGENT),
    }
    assert held(read["read"])["revision"] == 2
    assert execute(memory, "get", {"slice": "agent"}, agent=AGENT)["values"] == {
        "pace": "slow",
        "tone": "the agent's",
    }


def test_naming_the_instances_slice_reaches_it_as_naming_none_does(
    memory: MemoryAccess,
) -> None:
    written = held(
        execute(memory, "set", {"key": "tone", "value": "x", "slice": "instance"}, agent=AGENT)[
            "value"
        ]
    )

    assert written["slice"] == CONTEXT_INSTANCE_SLICE
    assert execute(memory, "get", {"key": "tone", "slice": "instance"}) == execute(
        memory, "get", {"key": "tone"}
    )


@pytest.mark.parametrize("operation", ["get", "set"])
@pytest.mark.parametrize("production", [True, False])
def test_a_step_of_a_run_acting_for_no_agent_reaches_no_agents_slice(
    memory: MemoryAccess,
    operation: str,
    production: bool,
) -> None:
    with pytest.raises(
        ToolExecutionError,
        match="^A run that acts for no agent has no agent's slice of the context.$",
    ):
        execute(
            memory,
            operation,
            {"key": "tone", "value": "x", "slice": "agent"},
            production=production,
        )

    assert memory.context.history(CONTEXT_INSTANCE_SLICE) == ()


@pytest.mark.parametrize("named", ["agents", "", 3, None])
def test_a_slice_that_is_neither_is_refused(
    memory: MemoryAccess,
    named: JsonValue,
) -> None:
    with pytest.raises(ToolExecutionError, match="a step reaches the `instance` slice or its"):
        execute(memory, "get", {"slice": named}, agent=AGENT)
