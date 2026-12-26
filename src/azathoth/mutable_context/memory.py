"""What a step reads and writes as memory: the wiki and the mutable context (ADR 0172).

The memory a step reaches is the one its runner is given, else the one made
current inside `providing_memory`, else the one Azathoth's environment
configures, opened by the command line, which the engine never imports.

A step of a tree started for production reads and writes the instance's
slice of the context. A step of any other tree, a benchmark, an experiment
or a run not invoked, writes its tree's own slice, and reads the instance's
values with its tree's over them, so what it writes never reaches another
tree.

A step of a tree that acts for an agent may reach the agent's slice instead
of the instance's, in the same way: production's reads and writes it, and
any other tree writes its own slice of the agent's and reads the agent's
values with it over them (ADR 0174). A tree that acts for no agent has no
agent's slice to reach.

A step of a tree that acts for an agent may read another agent's slice
too, naming it `agent:` and its ID, when a grant lets its agent read it;
it reads it as it stands, and never writes it (ADR 0175).
"""

import importlib
import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final, Protocol
from uuid import UUID

from pydantic import JsonValue

from azathoth.context import RunLineage, StepLineage
from azathoth.mutable_context.shapes import (
    CONTEXT_INSTANCE_SLICE,
    ContextValue,
    agent_of,
    agent_slice,
    run_agent_slice,
    run_slice,
)
from azathoth.mutable_context.storage import ContextRepository
from azathoth.wiki import Reader, WikiAccess

if TYPE_CHECKING:
    from azathoth.agents import Agent

ENVIRONMENT_MEMORY_MODULE: Final = "azathoth.cli.memory"
"""The module that opens the memory Azathoth's environment configures."""

NO_AGENT_REFUSAL: Final = "A run that acts for no agent has no agent's slice of the context."
"""Why a run that acts for no agent cannot reach an agent's slice."""

NO_WRITE_REFUSAL: Final = (
    "A step never writes another agent's slice; it writes the instance's or its own agent's."
)
"""Why a step cannot write another agent's slice, granted or not (ADR 0175)."""

SLICE_NAMED_REFUSAL: Final = (
    "A step reaches the `instance` slice, its `agent`'s, or `agent:` and another agent's ID; "
    "got {named!r}."
)
"""Why a slice a step names is refused."""

_ACTIVE: ContextVar["MemoryAccess | None"] = ContextVar("azathoth_active_memory", default=None)


class AgentReader(Protocol):
    """Find an agent by its ID, as a run checks the agent its tree acts for (ADR 0174)."""

    def agent(
        self,
        agent_id: UUID,
    ) -> "Agent | None":
        """Return the agent with this ID, or None."""

        ...

    def may_read(
        self,
        reader_id: UUID,
        agent_id: UUID,
    ) -> bool:
        """Return whether a grant lets the reader's runs read the agent's slice (ADR 0175)."""

        ...


class MemoryAccess:
    """Reach the wiki and the mutable context a step reads, and the agents runs act for.

    Without agents, a run never checks the agent its tree acts for.
    """

    def __init__(
        self,
        wiki: WikiAccess,
        context: ContextRepository,
        agents: AgentReader | None = None,
    ) -> None:
        self._wiki = wiki
        self._context = context
        self._agents = agents

    @property
    def agents(
        self,
    ) -> AgentReader | None:
        """Return the agents runs act for, if this memory reaches them (ADR 0174)."""

        return self._agents

    @property
    def wiki(
        self,
    ) -> WikiAccess:
        """Return the wiki."""

        return self._wiki

    @property
    def context(
        self,
    ) -> ContextRepository:
        """Return the mutable context."""

        return self._context


def active_memory() -> MemoryAccess | None:
    """Return the memory made current for the running work, if any."""

    return _ACTIVE.get()


@contextmanager
def providing_memory(
    access: MemoryAccess,
) -> Iterator[MemoryAccess]:
    """Read this memory for the work inside the block; the previous one is restored afterwards."""

    token = _ACTIVE.set(access)

    try:
        yield access
    finally:
        _ACTIVE.reset(token)


def environment_memory() -> MemoryAccess:
    """Return the memory Azathoth's own environment configures.

    It is opened by the command line, which the engine never imports, so the
    module is found by name the first time it is needed.
    """

    module = importlib.import_module(ENVIRONMENT_MEMORY_MODULE)
    access: MemoryAccess = module.environment_memory()

    return access


class ContextScope(StrEnum):
    """Whose slice of the context a step reaches: the instance's, or its tree's agent's."""

    INSTANCE = "instance"
    AGENT = "agent"


class ContextScopeError(ValueError):
    """Raised when a step reaches the agent's slice and its tree acts for no agent."""


@dataclass(frozen=True)
class ContextReach:
    """The slices a step reaches: the one it reads, any it reads over it, and the one it writes.

    `read` is the instance's or the agent's slice; `over` is its tree's own
    slice of it, when its tree was not started for production, which is the
    one it writes; otherwise it writes `read`.
    """

    read: str
    over: str | None

    @property
    def written(
        self,
    ) -> str:
        """Return the slice a step writes: its tree's own, else the one it reads."""

        return self.over or self.read


def context_reach(
    lineage: RunLineage | StepLineage | None,
    scope: ContextScope = ContextScope.INSTANCE,
) -> ContextReach:
    """Return the slices a step of this lineage reaches, of the instance's or its agent's.

    A run with no lineage reaches as production does.

    Raises:
        ContextScopeError: It reaches the agent's slice, and its tree acts for
            no agent.
    """

    agent_id = None if lineage is None else lineage.agent_id

    if scope is ContextScope.AGENT and agent_id is None:
        raise ContextScopeError(NO_AGENT_REFUSAL)

    if scope is ContextScope.AGENT and agent_id is not None:
        read = agent_slice(agent_id)
        over = None if lineage is None else run_agent_slice(lineage.root.run_id, agent_id)
    else:
        read = CONTEXT_INSTANCE_SLICE
        over = None if lineage is None else run_slice(lineage.root.run_id)

    if lineage is None or lineage.production:
        return ContextReach(read=read, over=None)

    return ContextReach(read=read, over=over)


def reached(
    named: str,
) -> ContextScope | UUID:
    """Return the slice a step names: `instance`, its `agent`'s, or another agent's ID.

    Raises:
        ValueError: It names none of them.
    """

    if named in (ContextScope.INSTANCE.value, ContextScope.AGENT.value):
        return ContextScope(named)

    try:
        agent_id = agent_of(named)
    except ValueError:
        agent_id = None

    if agent_id is None or named != agent_slice(agent_id):
        raise ValueError(SLICE_NAMED_REFUSAL.format(named=named))

    return agent_id


def granted_reach(
    agents: AgentReader | None,
    lineage: RunLineage | StepLineage | None,
    agent_id: UUID,
) -> ContextReach:
    """Return the slice a step reads of another agent's, when a grant lets its agent read it.

    Its own agent's is reached as `agent` reaches it. Another's is read as
    it stands, with no tree's slice over it, and is never written.

    Raises:
        ContextScopeError: The run acts for no agent, or no grant lets its
            agent read the other's.
    """

    reader = None if lineage is None else lineage.agent_id

    if reader is None:
        raise ContextScopeError(NO_AGENT_REFUSAL)

    if agent_id == reader:
        return context_reach(lineage, ContextScope.AGENT)

    if agents is None or not agents.may_read(reader, agent_id):
        raise ContextScopeError(
            f"Agent {reader} may not read the slice of agent {agent_id}; grant it with "
            f"`azathoth agent grant {reader} --reads {agent_id}`."
        )

    return ContextReach(read=agent_slice(agent_id), over=None)


def tree_slice(
    lineage: RunLineage | StepLineage | None,
) -> str | None:
    """Return the slice a tree not started for production writes, or None for production.

    A run with no lineage reads and writes as production does.
    """

    return context_reach(lineage).over


def written_slice(
    lineage: RunLineage | StepLineage | None,
) -> str:
    """Return the slice a step of this lineage writes: its tree's, else the instance's."""

    return context_reach(lineage).written


def visible_values(
    context: ContextRepository,
    reader: Reader,
    *,
    key: str | None,
    over: str | None,
    read: str = CONTEXT_INSTANCE_SLICE,
) -> list[tuple[str, JsonValue]]:
    """Return the values of a slice a reader may see, by key, with a tree's over them.

    `read` is the slice read, the instance's unless an agent's. `over` is the
    tree's slice of it, when the reader's tree is not production's: a key it
    holds a value for that the reader may see shows that value.
    """

    held: dict[str, JsonValue] = {}

    for slice_id in (read, *((over,) if over is not None else ())):
        values: Sequence[ContextValue] = (
            context.values(slice_id)
            if key is None
            else tuple(found for found in (context.value(slice_id, key),) if found is not None)
        )

        for value in values:
            if reader.may_see(value.compartments, value.sensitivity):
                held[value.key] = value.value

    return sorted(held.items())


def read_target(
    *,
    key: str | None,
    over: str | None,
    read: str = CONTEXT_INSTANCE_SLICE,
) -> dict[str, JsonValue]:
    """Return what a read of the context read: its slice, a key, and a tree's slice of it."""

    target: dict[str, JsonValue] = {"slice": read, "key": key}

    if over is not None:
        target["over"] = over

    return target


def context_lines(
    values: Sequence[tuple[str, JsonValue]],
    *,
    key: str | None,
) -> list[str]:
    """Return context values as the lines a model is shown: each key and its value as JSON."""

    if not values:
        return [f"{key}: no value"] if key is not None else ["No values are held."]

    return [f"{held} = {json.dumps(value, ensure_ascii=False)}" for held, value in values]


__all__ = [
    "ENVIRONMENT_MEMORY_MODULE",
    "NO_AGENT_REFUSAL",
    "NO_WRITE_REFUSAL",
    "SLICE_NAMED_REFUSAL",
    "AgentReader",
    "ContextReach",
    "ContextScope",
    "ContextScopeError",
    "MemoryAccess",
    "active_memory",
    "context_lines",
    "context_reach",
    "granted_reach",
    "reached",
    "environment_memory",
    "providing_memory",
    "read_target",
    "tree_slice",
    "visible_values",
    "written_slice",
]
