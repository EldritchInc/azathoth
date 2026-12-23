"""What a step reads and writes as memory: the wiki and the mutable context (ADR 0172).

The memory a step reaches is the one its runner is given, else the one made
current inside `providing_memory`, else the one Azathoth's environment
configures, opened by the command line, which the engine never imports.

A step of a tree started for production reads and writes the instance's
slice of the context. A step of any other tree, a benchmark, an experiment
or a run not invoked, writes its tree's own slice, and reads the instance's
values with its tree's over them, so what it writes never reaches another
tree.
"""

import importlib
import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Final

from pydantic import JsonValue

from azathoth.context import RunLineage, StepLineage
from azathoth.mutable_context.shapes import CONTEXT_INSTANCE_SLICE, ContextValue, run_slice
from azathoth.mutable_context.storage import ContextRepository
from azathoth.wiki import Reader, WikiAccess

ENVIRONMENT_MEMORY_MODULE: Final = "azathoth.cli.memory"
"""The module that opens the memory Azathoth's environment configures."""

_ACTIVE: ContextVar["MemoryAccess | None"] = ContextVar("azathoth_active_memory", default=None)


class MemoryAccess:
    """Reach the wiki and the mutable context a step reads."""

    def __init__(
        self,
        wiki: WikiAccess,
        context: ContextRepository,
    ) -> None:
        self._wiki = wiki
        self._context = context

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


def tree_slice(
    lineage: RunLineage | StepLineage | None,
) -> str | None:
    """Return the slice a tree not started for production writes, or None for production.

    A run with no lineage reads and writes as production does.
    """

    if lineage is None or lineage.production:
        return None

    return run_slice(lineage.root.run_id)


def written_slice(
    lineage: RunLineage | StepLineage | None,
) -> str:
    """Return the slice a step of this lineage writes: its tree's, else the instance's."""

    return tree_slice(lineage) or CONTEXT_INSTANCE_SLICE


def visible_values(
    context: ContextRepository,
    reader: Reader,
    *,
    key: str | None,
    over: str | None,
) -> list[tuple[str, JsonValue]]:
    """Return the instance's values a reader may see, by key, with a tree's over them.

    `over` is the tree's slice, when the reader's tree is not production's:
    a key it holds a value for that the reader may see shows that value.
    """

    held: dict[str, JsonValue] = {}

    for slice_id in (CONTEXT_INSTANCE_SLICE, *((over,) if over is not None else ())):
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
) -> dict[str, JsonValue]:
    """Return what a read of the context read: the instance's slice, a key, and a tree's slice."""

    target: dict[str, JsonValue] = {"slice": CONTEXT_INSTANCE_SLICE, "key": key}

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
    "MemoryAccess",
    "active_memory",
    "context_lines",
    "environment_memory",
    "providing_memory",
    "read_target",
    "tree_slice",
    "visible_values",
    "written_slice",
]
