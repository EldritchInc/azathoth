"""Context tools: a step reads and writes the mutable context, in process (ADR 0172).

A context implementation names one of the engine's operations: `get` or
`set`. It runs only in a step of a run, as that step: it reads the
instance's slice as the step's run reads, through the wiki's grants, and
writes it as the step, labelled at least as sensitive as the run. The
memory used is the one made current inside `providing_memory`; otherwise,
the one Azathoth's own environment configures.

A read says what it read: the lines a model is shown, and, as a step's
declared reads are recorded, its kind, target, revision and the digest of
those lines, which the step's output keeps.
"""

from datetime import UTC, datetime

from pydantic import JsonValue, ValidationError

from azathoth.context import active_step_lineage
from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    ContextWriter,
    check_key,
)
from azathoth.mutable_context.memory import (
    MemoryAccess,
    active_memory,
    context_lines,
    environment_memory,
)
from azathoth.revisions import json_digest
from azathoth.sensitivity import Sensitivity, most_sensitive, stored_sensitivity
from azathoth.tools.exceptions import ToolExecutionError, UnsupportedToolRuntimeError
from azathoth.tools.implementation import (
    CONTEXT_GET_OPERATION,
    CONTEXT_SET_OPERATION,
    CONTEXT_TOOL_RUNTIME,
    ToolImplementation,
)
from azathoth.wiki import EVERYONE_COMPARTMENT


def read_record(
    kind: str,
    target: JsonValue,
    *,
    revision: int,
    shown: JsonValue,
) -> dict[str, JsonValue]:
    """Return what a tool read, as a step's declared reads are recorded, but for its variable.

    `shown` is what the step was given, whose digest the record keeps.
    """

    return {
        "kind": kind,
        "target": target,
        "revision": revision,
        "digest": json_digest(shown),
        "cut": 0,
    }


def _refused(
    exc: Exception,
) -> str:
    """Return why the context refused a write, in its own words."""

    if isinstance(exc, ValidationError):
        return str(exc.errors()[0]["msg"]).removeprefix("Value error, ")

    return str(exc)


class ContextToolExecutor:
    """Execute context tool implementations: the step's reads and writes of the mutable context."""

    def __init__(
        self,
        access: MemoryAccess | None = None,
    ) -> None:
        self._access = access

    async def execute(
        self,
        implementation: ToolImplementation,
        inputs: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        """Run the operation the implementation names, as the running step.

        Raises:
            UnsupportedToolRuntimeError: The implementation is not a context
                implementation.
            ToolExecutionError: No step is running, the inputs are not what
                the operation takes, or the context refused the write.
        """

        if implementation.runtime != CONTEXT_TOOL_RUNTIME:
            raise UnsupportedToolRuntimeError(
                "ContextToolExecutor only supports the 'context' runtime."
            )

        step = active_step_lineage()

        if step is None:
            raise ToolExecutionError(
                f"Tool implementation {implementation.id} reaches the mutable context only from "
                "a step of a run."
            )

        access = self._access or active_memory() or environment_memory()
        key = inputs.get("key")

        if key is not None:
            try:
                check_key(key if isinstance(key, str) else "")
            except ValueError as exc:
                raise ToolExecutionError(
                    f"Tool implementation {implementation.id} was given key {key!r}: {exc}"
                ) from exc

        assert key is None or isinstance(key, str)

        if implementation.entrypoint == CONTEXT_GET_OPERATION:
            reader = access.wiki.reader(step)
            context = access.context
            held = (
                context.values(CONTEXT_INSTANCE_SLICE)
                if key is None
                else tuple(
                    value
                    for value in (context.value(CONTEXT_INSTANCE_SLICE, key),)
                    if value is not None
                )
            )
            shown = [
                (value.key, value.value)
                for value in held
                if reader.may_see(value.compartments, value.sensitivity)
            ]
            text = "\n".join(context_lines(shown, key=key))

            return {
                "values": dict(shown),
                "text": text,
                "read": read_record(
                    "context",
                    {"slice": CONTEXT_INSTANCE_SLICE, "key": key},
                    revision=context.revision(CONTEXT_INSTANCE_SLICE),
                    shown=text,
                ),
            }

        if implementation.entrypoint == CONTEXT_SET_OPERATION:
            return {"value": self._set(implementation, inputs, access, key)}

        raise ToolExecutionError(
            f"Tool implementation {implementation.id} names operation "
            f"{implementation.entrypoint!r}, which Azathoth does not run."
        )

    def _set(
        self,
        implementation: ToolImplementation,
        inputs: dict[str, JsonValue],
        access: MemoryAccess,
        key: str | None,
    ) -> JsonValue:
        """Set one key as the running step, labelled at least as the run is, and return it.

        Raises:
            ToolExecutionError: The inputs are not what a write takes, or the
                context refused it.
        """

        step = active_step_lineage()

        assert step is not None

        if key is None or "value" not in inputs:
            raise ToolExecutionError(
                f"Tool implementation {implementation.id} sets a key to a value, and was given "
                "no key or no value."
            )

        compartments = inputs.get("compartments", [EVERYONE_COMPARTMENT])

        if not isinstance(compartments, list) or not all(
            isinstance(name, str) for name in compartments
        ):
            raise ToolExecutionError(
                f"Tool implementation {implementation.id} was given compartments "
                f"{compartments!r}; compartments are a list of names."
            )

        named = inputs.get("sensitivity")

        try:
            given = None if named is None else Sensitivity(str(named))
        except ValueError as exc:
            raise ToolExecutionError(
                f"Tool implementation {implementation.id} was given sensitivity {named!r}; a "
                "label is public, internal or restricted."
            ) from exc

        label = stored_sensitivity(most_sensitive((given, step.sensitivity)))

        try:
            written = access.context.set_value(
                CONTEXT_INSTANCE_SLICE,
                key,
                inputs["value"],
                written_by=ContextWriter.of_run(step.step.run_id, step.step.step_id),
                written_at=datetime.now(UTC),
                compartments=tuple(str(name) for name in compartments),
                sensitivity=label,
            )
        except ValueError as exc:
            raise ToolExecutionError(_refused(exc)) from exc

        value: JsonValue = written.model_dump(mode="json")

        return value


__all__ = [
    "ContextToolExecutor",
    "read_record",
]
