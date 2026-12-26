"""Read and write the mutable context from the command line (ADR 0172).

`azathoth context list`, `show` and `history` read a slice, the instance's
unless `--slice` names an agent's; `set` sets a key's value, given as JSON,
and `unset` removes it. `context compactor show`, `set` and `clear` show,
name and clear the workflow that compacts the context, and `context
compact` compacts a slice with it (ADR 0176). Each asks
the service API's `context`, here or on a remote. `context fold` removes
the writes a compaction superseded from this machine's database alone.
"""

import json
import sys
from collections.abc import Callable
from typing import TypeVar
from uuid import UUID

from pydantic import BaseModel, JsonValue

from azathoth import api
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.context_folding import fold_context
from azathoth.cli.dispatching.context import ContextHandlers
from azathoth.cli.service import service_instance
from azathoth.mutable_context import (
    ContextValue,
    ContextWrite,
    ContextWriteKind,
    ContextWriter,
)
from azathoth.mutable_context.contracts import CompactGroup
from azathoth.sensitivity import Sensitivity
from azathoth.wiki import EVERYONE_COMPARTMENT

T = TypeVar("T")


def _asked(
    ask: Callable[[api.MutableContext], T],
) -> T | None:
    """Ask the context, here or on a remote; print why it refused and return None when it did."""

    try:
        return ask(service_instance(CliRuntimeConfiguration.from_environment()).context)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return None


def _json(
    value: JsonValue,
) -> str:
    """Return a value as one line of JSON."""

    return json.dumps(value, ensure_ascii=False)


def writer_phrase(
    writer: ContextWriter,
) -> str:
    """Return who made a write or a change, as `by` and whom."""

    if writer.author is not None:
        return f"by {writer.author.name}"

    if writer.run_id is not None and writer.step_id is not None:
        return f"by step {writer.step_id} of run {writer.run_id}"

    if writer.run_id is not None:
        return f"by run {writer.run_id}"

    return "by no one named"


def _filed(
    item: ContextValue | ContextWrite,
) -> str:
    """Return where a value or write is filed and how it is labelled, when not the default."""

    said = []

    if item.compartments != (EVERYONE_COMPARTMENT,):
        said.append(f"filed in {', '.join(item.compartments)}")

    if item.sensitivity is not None:
        said.append(item.sensitivity.value)

    return "".join(f"; {each}" for each in said)


def render_value(
    value: ContextValue,
) -> str:
    """Return one value, as `azathoth context show` prints it."""

    return (
        f"{value.key} = {_json(value.value)}  (revision {value.revision}, "
        f"{writer_phrase(value.written_by)}, {value.written_at.isoformat()}{_filed(value)})"
    )


def render_values(
    listed: api.ContextValues,
) -> str:
    """Return every value of a slice, as `azathoth context list` prints them."""

    heading = f"Slice {listed.slice}, revision {listed.revision}"

    if not listed.values:
        return f"{heading}: no values"

    return "\n".join([f"{heading}:", *(f"  {render_value(value)}" for value in listed.values)])


def render_write(
    write: ContextWrite,
) -> str:
    """Return one write, as `azathoth context history` prints it."""

    made = (
        f"set {write.key} = {_json(write.value)}"
        if write.kind is ContextWriteKind.SET
        else f"unset {write.key}"
    )

    return (
        f"{write.revision} {made}  "
        f"({writer_phrase(write.written_by)}, {write.written_at.isoformat()}{_filed(write)})"
    )


def render_history(
    history: api.ContextHistory,
) -> str:
    """Return every write to a slice, or to one key, as `azathoth context history` prints them."""

    named = "" if history.key is None else f"{history.key} in "
    heading = f"History of {named}slice {history.slice}, revision {history.revision}"

    if not history.writes:
        return f"{heading}: no writes"

    return "\n".join([f"{heading}:", *(f"  {render_write(write)}" for write in history.writes)])


def _printed(
    value: BaseModel,
    output: str,
    render: Callable[[T], str],
    shown: T,
) -> int:
    """Print a reading as JSON or as lines, and return the exit code."""

    print(value.model_dump_json(indent=2) if output == "json" else render(shown))

    return 0


def context_list(
    slice_id: str,
    output: str,
) -> int:
    """Print every value of a slice, by key."""

    listed = _asked(lambda context: context.list(slice=slice_id))

    if listed is None:
        return 1

    return _printed(listed, output, render_values, listed)


def context_show(
    key: str,
    slice_id: str,
    output: str,
) -> int:
    """Print one key's value."""

    value = _asked(lambda context: context.get(key, slice=slice_id))

    if value is None:
        return 1

    return _printed(value, output, render_value, value)


def context_set(
    key: str,
    value: JsonValue,
    slice_id: str,
    compartments: tuple[str, ...] | None,
    sensitivity: Sensitivity | None,
) -> int:
    """Set one key's value, and print it as kept."""

    kept = _asked(
        lambda context: context.set(
            key,
            value,
            slice=slice_id,
            compartments=(EVERYONE_COMPARTMENT,) if compartments is None else compartments,
            sensitivity=sensitivity,
        )
    )

    if kept is None:
        return 1

    print(f"Set {key} in slice {slice_id} at revision {kept.revision}.")
    print(render_value(kept))

    return 0


def context_unset(
    key: str,
    slice_id: str,
) -> int:
    """Remove one key's value, and say so."""

    unset = _asked(lambda context: context.unset(key, slice=slice_id))

    if unset is None:
        return 1

    print(f"Unset {key} in slice {slice_id} at revision {unset.revision}.")

    return 0


def context_history(
    key: str | None,
    slice_id: str,
    output: str,
) -> int:
    """Print every write to a slice, or to one key, oldest first."""

    history = _asked(lambda context: context.history(slice=slice_id, key=key))

    if history is None:
        return 1

    return _printed(history, output, render_history, history)


def render_compactor(
    shown: api.ContextCompactor,
) -> str:
    """Return what the context names to compact it, as `context compactor show` prints it."""

    setting = shown.setting

    if setting is None or setting.workflow_id is None:
        return "The context names no compactor."

    revision = shown.production_revision
    production = (
        f"revision {revision} in production" if revision is not None else "not in production"
    )
    named = f"by {setting.set_by} at" if setting.set_by is not None else "at"

    return "\n".join(
        [
            f"Compactor: workflow {setting.workflow_id}, {production}",
            f"Named {named} {setting.set_at.isoformat()}",
        ]
    )


def _compactor_printed(
    shown: api.ContextCompactor | None,
    output: str,
) -> int:
    """Print what the context names to compact it, or return 1 when it was refused."""

    if shown is None:
        return 1

    return _printed(shown, output, render_compactor, shown)


def context_compactor(
    output: str,
) -> int:
    """Print the workflow named to compact the context."""

    return _compactor_printed(_asked(lambda context: context.compactor()), output)


def context_set_compactor(
    workflow_id: UUID,
    output: str,
) -> int:
    """Name the workflow that compacts the context, and print what is named."""

    return _compactor_printed(_asked(lambda context: context.set_compactor(workflow_id)), output)


def context_clear_compactor(
    output: str,
) -> int:
    """Name no workflow to compact the context, and print what is named."""

    return _compactor_printed(_asked(lambda context: context.clear_compactor()), output)


def _group_phrase(
    group: CompactGroup,
) -> str:
    """Return a group as its compartments, and its label when it has one."""

    named = ", ".join(group.compartments)

    return f"{named} ({group.sensitivity.value})" if group.sensitivity is not None else named


def render_compaction(
    passed: api.ContextCompactionPass,
) -> str:
    """Return what a compacting pass did, as `azathoth context compact` prints it."""

    compaction = passed.compaction

    if compaction is None:
        return f"Nothing was written to slice {passed.slice} since it was last compacted."

    state = (
        f"finished at revision {compaction.revision}"
        if compaction.finished
        else "not finished; run it again to carry it on"
    )
    lines = [
        f"Compaction {compaction.position} of slice {passed.slice}, through revision "
        f"{compaction.through}: {state}."
    ]

    for done in passed.compacted:
        changes = [
            *(f"set {key}" for key in done.sets),
            *(f"unset {key}" for key in done.unsets),
            *(f"kept {key}" for key in done.kept),
        ]
        reason = f": {done.reason}" if done.reason else ""
        lines.append(
            f"  {_group_phrase(done.group)}: {', '.join(changes) or 'nothing changed'}"
            f"  (run {done.run_id}){reason}"
        )

    for attempt in passed.failed:
        lines.append(
            f"  {_group_phrase(attempt.group)}: {attempt.outcome.value}, attempt "
            f"{attempt.attempt}: {attempt.message}"
        )

    if passed.stopped is not None:
        lines.append(f"Stopped: {passed.stopped}")

    return "\n".join(lines)


def context_compact(
    slice_id: str,
    output: str,
) -> int:
    """Compact a slice with the compactor named, and print what was done."""

    passed = _asked(lambda context: context.compact(slice=slice_id))

    if passed is None:
        return 1

    _printed(passed, output, render_compaction, passed)

    return 0 if passed.compaction is None or passed.compaction.finished else 1


CONTEXT_HANDLERS = ContextHandlers(
    list=context_list,
    show=context_show,
    set=context_set,
    unset=context_unset,
    history=context_history,
    compactor=context_compactor,
    set_compactor=context_set_compactor,
    clear_compactor=context_clear_compactor,
    compact=context_compact,
    fold=lambda slice_id, dry_run: fold_context(slice_id, dry_run=dry_run),
)
"""What each `azathoth context` command runs."""


__all__ = [
    "CONTEXT_HANDLERS",
    "context_clear_compactor",
    "context_compact",
    "context_compactor",
    "context_history",
    "context_list",
    "context_set_compactor",
    "context_set",
    "context_show",
    "context_unset",
    "render_compaction",
    "render_compactor",
    "render_history",
    "render_value",
    "render_values",
    "render_write",
    "writer_phrase",
]
