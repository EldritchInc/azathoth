"""Tests for the context tools a step reads and writes the mutable context through (ADR 0172).

`context_get` reads the instance's slice as the step's run reads: only what
its grants let it see, as the lines a model is shown, with a record of
what it read beside them. `context_set` writes one key as the step,
labelled at least as sensitive as the run, and every write is kept. Both
run only in a step. A step of a tree not started for production writes its
tree's own slice, and reads the instance's values with its tree's over
them, so no other tree, production's included, sees what it wrote.
"""

import asyncio
from typing import Any
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.context import StepLineage, running_step
from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    ContextWriter,
    InMemoryContextRepository,
    run_slice,
)
from azathoth.mutable_context.memory import MemoryAccess, providing_memory
from azathoth.revisions import json_digest
from azathoth.sensitivity import Sensitivity
from azathoth.standard import standard_tool_documents
from azathoth.tools import (
    CONTEXT_OPERATIONS,
    CONTEXT_TOOL_RUNTIME,
    ContextToolExecutor,
    ToolExecutionError,
    ToolImplementation,
    UnsupportedToolRuntimeError,
)
from azathoth.tools.dispatch import supported_tool_runtimes
from azathoth.wiki import (
    CompartmentGrant,
    InMemoryCompartmentGrants,
    InMemoryRunMemory,
    InMemoryWikiRepository,
    WikiAccess,
)
from tests.wiki.test_wiki_access import OTHER_ROOT_RUN, ROOT_RUN, STEP, step
from tests.wiki.test_wiki_shapes import GIVEN


def implementation(
    operation: str,
) -> ToolImplementation:
    """Return the standard implementation of one context operation."""

    (found,) = (
        candidate
        for document in standard_tool_documents()
        for candidate in document.implementations
        if candidate.runtime == CONTEXT_TOOL_RUNTIME and candidate.entrypoint == operation
    )

    return found


def running(
    label: Sensitivity | None = None,
    *,
    production: bool = True,
    root: UUID = ROOT_RUN,
    agent: UUID | None = None,
) -> StepLineage:
    """Return a step of a run Eris started, production or not, labelled as given.

    Its tree acts for `agent`, when given (ADR 0174).
    """

    return step(production=production, root=root).model_copy(
        update={"sensitivity": label, "agent_id": agent}
    )


def execute(
    memory: MemoryAccess,
    operation: str,
    inputs: dict[str, JsonValue],
    *,
    label: Sensitivity | None = None,
    production: bool = True,
    root: UUID = ROOT_RUN,
    agent: UUID | None = None,
) -> dict[str, JsonValue]:
    """Run one context operation as a step of a tree, production or not, labelled as given."""

    async def run() -> dict[str, JsonValue]:
        with (
            running_step(running(label, production=production, root=root, agent=agent)),
            providing_memory(memory),
        ):
            return await ContextToolExecutor().execute(implementation(operation), inputs)

    return asyncio.run(run())


def put(
    memory: MemoryAccess,
    key: str,
    value: JsonValue,
    *compartments: str,
    sensitivity: Sensitivity | None = None,
) -> None:
    """Set a key of the instance's slice, as an operator."""

    memory.context.set_value(
        CONTEXT_INSTANCE_SLICE,
        key,
        value,
        written_by=ContextWriter(),
        written_at=GIVEN,
        compartments=compartments or ("everyone",),
        sensitivity=sensitivity,
    )


@pytest.fixture
def memory() -> MemoryAccess:
    """Return an empty wiki, with team:a granted Eris, and an empty mutable context."""

    grants = InMemoryCompartmentGrants()
    grants.grant(
        CompartmentGrant(principal="Eris Discordia", compartment="team:a", granted_at=GIVEN)
    )
    wiki = WikiAccess(InMemoryWikiRepository(), InMemoryRunMemory(), grants)

    return MemoryAccess(wiki, InMemoryContextRepository())


# The tools


def test_the_standard_library_has_a_context_tool_per_operation_declaring_what_it_does() -> None:
    declared = {
        (found.entrypoint, tuple(found.side_effects or ()))
        for operation in CONTEXT_OPERATIONS
        for found in (implementation(operation),)
    }

    assert declared == {("get", ("read",)), ("set", ("write",))}
    assert CONTEXT_TOOL_RUNTIME in supported_tool_runtimes()


@pytest.mark.parametrize(
    "fields",
    [
        {"entrypoint": "forget"},
        {"entrypoint": "get", "source": "print('{}')"},
    ],
)
def test_a_context_implementation_names_an_operation_and_carries_no_source(
    fields: dict[str, Any],
) -> None:
    with pytest.raises(ValueError):
        ToolImplementation.model_validate(
            {**implementation("get").model_dump(mode="json"), **fields}
        )


# Reading


def test_a_step_reads_what_its_run_may_see_and_what_it_read(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")
    put(memory, "team", "granted", "team:a")
    put(memory, "theirs", "not shown", "team:b")
    put(memory, "secret", "not shown either", sensitivity=Sensitivity.RESTRICTED)

    shown = execute(memory, "get", {})
    text = 'team = "granted"\ntone = "formal"'

    assert shown["values"] == {"team": "granted", "tone": "formal"}
    assert shown["text"] == text
    assert shown["read"] == {
        "kind": "context",
        "target": {"slice": "instance", "key": None},
        "revision": 4,
        "digest": json_digest(text),
        "cut": 0,
    }


def test_a_step_reads_one_key_and_one_it_may_not_see_as_no_value(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")
    put(memory, "theirs", "not shown", "team:b")

    one = execute(memory, "get", {"key": "tone"})
    hidden = execute(memory, "get", {"key": "theirs"})
    unset = execute(memory, "get", {"key": "never"})

    assert (one["values"], one["text"]) == ({"tone": "formal"}, 'tone = "formal"')
    assert (hidden["values"], hidden["text"]) == ({}, "theirs: no value")
    assert unset["text"] == "never: no value"
    assert isinstance(one["read"], dict)
    assert one["read"]["target"] == {"slice": "instance", "key": "tone"}


def test_a_restricted_run_reads_restricted_values(
    memory: MemoryAccess,
) -> None:
    put(memory, "secret", "shown", sensitivity=Sensitivity.RESTRICTED)

    shown = execute(memory, "get", {"key": "secret"}, label=Sensitivity.RESTRICTED)

    assert shown["values"] == {"secret": "shown"}


def test_an_empty_context_reads_as_holding_nothing(
    memory: MemoryAccess,
) -> None:
    shown = execute(memory, "get", {})

    assert (shown["values"], shown["text"]) == ({}, "No values are held.")
    assert isinstance(shown["read"], dict)
    assert shown["read"]["revision"] == 0


# Writing


def test_a_step_sets_a_key_as_itself_filed_for_everyone(
    memory: MemoryAccess,
) -> None:
    written = execute(memory, "set", {"key": "tone", "value": {"register": "formal"}})["value"]
    kept = memory.context.value(CONTEXT_INSTANCE_SLICE, "tone")

    assert kept is not None
    assert written == kept.model_dump(mode="json")
    assert kept.value == {"register": "formal"}
    assert kept.compartments == ("everyone",)
    assert kept.sensitivity is None
    assert kept.written_by == ContextWriter.of_run(ROOT_RUN, STEP)


def test_a_write_is_labelled_at_least_as_the_run_is(
    memory: MemoryAccess,
) -> None:
    execute(memory, "set", {"key": "plain", "value": 1, "sensitivity": "public"})
    execute(
        memory,
        "set",
        {"key": "raised", "value": 2, "sensitivity": "public"},
        label=Sensitivity.RESTRICTED,
    )
    execute(memory, "set", {"key": "asked", "value": 3, "sensitivity": "restricted"})

    labels = {
        value.key: value.sensitivity for value in memory.context.values(CONTEXT_INSTANCE_SLICE)
    }

    assert labels == {
        "asked": Sensitivity.RESTRICTED,
        "plain": None,
        "raised": Sensitivity.RESTRICTED,
    }


def test_a_write_files_in_the_compartments_given_and_only_their_readers_see_it(
    memory: MemoryAccess,
) -> None:
    execute(memory, "set", {"key": "team", "value": "a", "compartments": ["team:a"]})
    execute(memory, "set", {"key": "other", "value": "b", "compartments": ["team:b"]})

    assert execute(memory, "get", {})["values"] == {"team": "a"}


def test_the_last_writer_wins_and_every_write_is_kept(
    memory: MemoryAccess,
) -> None:
    execute(memory, "set", {"key": "tone", "value": "formal"})
    execute(memory, "set", {"key": "tone", "value": "plain"})

    history = memory.context.history(CONTEXT_INSTANCE_SLICE, key="tone")

    assert execute(memory, "get", {"key": "tone"})["values"] == {"tone": "plain"}
    assert [write.value for write in history] == ["formal", "plain"]


# Trees not started for production


def test_a_trial_trees_write_is_kept_to_its_own_slice(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")

    written = execute(memory, "set", {"key": "tone", "value": "trial"}, production=False)
    kept = memory.context.value(run_slice(ROOT_RUN), "tone")

    assert kept is not None
    assert written["value"] == kept.model_dump(mode="json")
    assert kept.written_by == ContextWriter.of_run(ROOT_RUN, STEP)
    assert memory.context.value(CONTEXT_INSTANCE_SLICE, "tone") is not None
    assert execute(memory, "get", {"key": "tone"})["values"] == {"tone": "formal"}


def test_a_trial_tree_reads_its_own_writes_over_the_instances(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")
    put(memory, "pace", "slow")
    execute(memory, "set", {"key": "tone", "value": "trial"}, production=False)

    shown = execute(memory, "get", {}, production=False)
    text = 'pace = "slow"\ntone = "trial"'

    assert shown["values"] == {"pace": "slow", "tone": "trial"}
    assert shown["read"] == {
        "kind": "context",
        "target": {"slice": "instance", "key": None, "over": f"run:{ROOT_RUN}"},
        "revision": 2,
        "digest": json_digest(text),
        "cut": 0,
    }


def test_another_tree_never_sees_a_trial_trees_writes(
    memory: MemoryAccess,
) -> None:
    execute(memory, "set", {"key": "tone", "value": "trial"}, production=False)

    other = execute(memory, "get", {"key": "tone"}, production=False, root=OTHER_ROOT_RUN)

    assert other["values"] == {}
    assert other["text"] == "tone: no value"


def test_a_trial_trees_writes_are_read_through_the_grants_too(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")
    execute(
        memory,
        "set",
        {"key": "tone", "value": "theirs", "compartments": ["team:b"]},
        production=False,
    )

    assert execute(memory, "get", {}, production=False)["values"] == {"tone": "formal"}


# What fails the step


@pytest.mark.parametrize(
    ("operation", "inputs", "said"),
    [
        ("get", {"key": " tone"}, "was given key"),
        ("get", {"key": 3}, "was given key"),
        ("set", {"value": 1}, "no key or no value"),
        ("set", {"key": "tone"}, "no key or no value"),
        ("set", {"key": "tone", "value": 1, "compartments": "team:a"}, "list of names"),
        ("set", {"key": "tone", "value": 1, "compartments": [3]}, "list of names"),
        ("set", {"key": "tone", "value": 1, "sensitivity": "secret"}, "public, internal"),
        ("set", {"key": "tone", "value": "x" * 70000}, "characters of JSON"),
        ("set", {"key": "tone", "value": 1, "compartments": ["a", "a"]}, "each compartment"),
    ],
)
def test_what_an_operation_cannot_use_fails_the_step_saying_why(
    memory: MemoryAccess,
    operation: str,
    inputs: dict[str, JsonValue],
    said: str,
) -> None:
    with pytest.raises(ToolExecutionError, match=said):
        execute(memory, operation, inputs)

    assert memory.context.history(CONTEXT_INSTANCE_SLICE) == ()


def test_the_context_is_reached_only_from_a_step(
    memory: MemoryAccess,
) -> None:
    async def outside() -> dict[str, JsonValue]:
        with providing_memory(memory):
            return await ContextToolExecutor().execute(implementation("get"), {})

    with pytest.raises(ToolExecutionError, match="only from a step of a run"):
        asyncio.run(outside())


def test_a_context_executor_runs_only_context_implementations(
    memory: MemoryAccess,
) -> None:
    (wiki,) = (
        candidate
        for document in standard_tool_documents()
        for candidate in document.implementations
        if candidate.runtime == "wiki" and candidate.entrypoint == "page"
    )

    async def run() -> dict[str, JsonValue]:
        with running_step(running()):
            return await ContextToolExecutor(memory).execute(wiki, {})

    with pytest.raises(UnsupportedToolRuntimeError):
        asyncio.run(run())


def test_the_memory_given_the_executor_is_the_one_it_uses(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")

    async def run() -> dict[str, JsonValue]:
        with running_step(running()):
            return await ContextToolExecutor(memory).execute(implementation("get"), {})

    assert asyncio.run(run())["values"] == {"tone": "formal"}
