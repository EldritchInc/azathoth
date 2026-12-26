"""Mutable context command dispatch for the Azathoth CLI (ADR 0172)."""

from argparse import Namespace
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from azathoth.cli.parsing.context import (
    CONTEXT_ACTION_ATTRIBUTE,
    CONTEXT_COMPACT_ACTION,
    CONTEXT_COMPACTOR_ACTION,
    CONTEXT_COMPACTOR_ACTION_ATTRIBUTE,
    CONTEXT_COMPACTOR_CLEAR_ACTION,
    CONTEXT_COMPACTOR_SET_ACTION,
    CONTEXT_COMPACTOR_SHOW_ACTION,
    CONTEXT_COMPARTMENTS_ATTRIBUTE,
    CONTEXT_DRY_RUN_ATTRIBUTE,
    CONTEXT_FOLD_ACTION,
    CONTEXT_HISTORY_ACTION,
    CONTEXT_KEY_ATTRIBUTE,
    CONTEXT_LIST_ACTION,
    CONTEXT_OUTPUT_ATTRIBUTE,
    CONTEXT_SENSITIVITY_ATTRIBUTE,
    CONTEXT_SET_ACTION,
    CONTEXT_SHOW_ACTION,
    CONTEXT_SLICE_ATTRIBUTE,
    CONTEXT_UNSET_ACTION,
    CONTEXT_VALUE_ATTRIBUTE,
    CONTEXT_WORKFLOW_ATTRIBUTE,
)
from azathoth.sensitivity import Sensitivity


@dataclass(frozen=True)
class ContextHandlers:
    """What each context command runs, returning its exit code."""

    list: Callable[[str, str], int]
    show: Callable[[str, str, str], int]
    set: Callable[[str, JsonValue, str, tuple[str, ...] | None, Sensitivity | None], int]
    unset: Callable[[str, str], int]
    history: Callable[[str | None, str, str], int]
    compactor: Callable[[str], int]
    set_compactor: Callable[[UUID, str], int]
    clear_compactor: Callable[[str], int]
    compact: Callable[[str, str], int]
    fold: Callable[[str, bool], int]


def dispatch_context_command(
    arguments: Namespace,
    *,
    handlers: ContextHandlers,
) -> int | None:
    """Dispatch one parsed context command; None when it names no action."""

    action = cast(str | None, getattr(arguments, CONTEXT_ACTION_ATTRIBUTE, None))

    if action is None:
        return None

    output = cast(str, getattr(arguments, CONTEXT_OUTPUT_ATTRIBUTE, "text"))

    if action == CONTEXT_COMPACTOR_ACTION:
        return _compactor(arguments, output, handlers)

    slice_id = cast(str, getattr(arguments, CONTEXT_SLICE_ATTRIBUTE))
    key = cast(str | None, getattr(arguments, CONTEXT_KEY_ATTRIBUTE, None))

    if action == CONTEXT_LIST_ACTION:
        return handlers.list(slice_id, output)

    if action == CONTEXT_HISTORY_ACTION:
        return handlers.history(key, slice_id, output)

    if action == CONTEXT_COMPACT_ACTION:
        return handlers.compact(slice_id, output)

    if action == CONTEXT_FOLD_ACTION:
        return handlers.fold(slice_id, bool(getattr(arguments, CONTEXT_DRY_RUN_ATTRIBUTE)))

    assert key is not None

    if action == CONTEXT_SHOW_ACTION:
        return handlers.show(key, slice_id, output)

    if action == CONTEXT_SET_ACTION:
        compartments = cast(list[str] | None, getattr(arguments, CONTEXT_COMPARTMENTS_ATTRIBUTE))

        return handlers.set(
            key,
            cast(JsonValue, getattr(arguments, CONTEXT_VALUE_ATTRIBUTE)),
            slice_id,
            None if compartments is None else tuple(compartments),
            cast(Sensitivity | None, getattr(arguments, CONTEXT_SENSITIVITY_ATTRIBUTE)),
        )

    if action == CONTEXT_UNSET_ACTION:
        return handlers.unset(key, slice_id)

    return None


def _compactor(
    arguments: Namespace,
    output: str,
    handlers: ContextHandlers,
) -> int | None:
    """Dispatch one `context compactor` command; None when it names no action."""

    action = cast(str | None, getattr(arguments, CONTEXT_COMPACTOR_ACTION_ATTRIBUTE, None))

    if action == CONTEXT_COMPACTOR_SHOW_ACTION:
        return handlers.compactor(output)

    if action == CONTEXT_COMPACTOR_SET_ACTION:
        return handlers.set_compactor(
            cast(UUID, getattr(arguments, CONTEXT_WORKFLOW_ATTRIBUTE)), output
        )

    if action == CONTEXT_COMPACTOR_CLEAR_ACTION:
        return handlers.clear_compactor(output)

    return None


__all__ = [
    "ContextHandlers",
    "dispatch_context_command",
]
