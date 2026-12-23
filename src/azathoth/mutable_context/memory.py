"""What a step reads and writes as memory: the wiki and the mutable context (ADR 0172).

The memory a step reaches is the one its runner is given, else the one made
current inside `providing_memory`, else the one Azathoth's environment
configures, opened by the command line, which the engine never imports.
"""

import importlib
import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Final

from pydantic import JsonValue

from azathoth.mutable_context.storage import ContextRepository
from azathoth.wiki import WikiAccess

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
]
