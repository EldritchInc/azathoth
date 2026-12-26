"""Context tools: a step reads and writes the mutable context, in process (ADR 0172).

A context implementation names one of the engine's operations: `get` or
`set`. It runs only in a step of a run, as that step: it reads the
instance's slice as the step's run reads, through the wiki's grants, and
writes it as the step, labelled at least as sensitive as the run. A step of
a tree not started for production writes its tree's own slice instead, and
reads the instance's values with its tree's over them. Given `slice:
"agent"`, either reaches the slice of the agent the step's tree acts for in
the same way, and is refused in a tree that acts for none (ADR 0174).
`context_get` given `slice: "agent:<ID>"` reads another agent's slice when
a grant lets the step's agent read it; nothing writes one (ADR 0175). The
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
    ContextWriter,
    check_key,
)
from azathoth.mutable_context.memory import (
    NO_WRITE_REFUSAL,
    ContextReach,
    ContextScope,
    ContextScopeError,
    MemoryAccess,
    active_memory,
    context_lines,
    context_reach,
    environment_memory,
    granted_reach,
    reached,
    read_target,
    visible_values,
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


def _reach(
    implementation: ToolImplementation,
    inputs: dict[str, JsonValue],
    access: MemoryAccess,
) -> ContextReach:
    """Return the slices the running step reaches: the instance's, its agent's, or another's.

    `context_get` reads another agent's slice, named `agent:` and its ID,
    when a grant lets the step's agent read it; `context_set` never writes
    one (ADR 0175).

    Raises:
        ToolExecutionError: The slice named is none of them, is the agent's
            in a tree that acts for no agent, is another agent's no grant
            lets the step's agent read, or is another agent's to write.
    """

    step = active_step_lineage()
    named = inputs.get("slice", ContextScope.INSTANCE.value)

    try:
        scope = reached(str(named))
    except ValueError as exc:
        raise ToolExecutionError(
            f"Tool implementation {implementation.id} was given slice {named!r}; a step reaches "
            "the `instance` slice or its `agent`'s, or reads `agent:` and another agent's ID."
        ) from exc

    try:
        if isinstance(scope, ContextScope):
            return context_reach(step, scope)

        if implementation.entrypoint == CONTEXT_SET_OPERATION:
            if step is not None and scope == step.agent_id:
                return context_reach(step, ContextScope.AGENT)

            raise ToolExecutionError(NO_WRITE_REFUSAL)

        return granted_reach(access.agents, step, scope)
    except ContextScopeError as exc:
        raise ToolExecutionError(str(exc)) from exc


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

        reach = _reach(implementation, inputs, access)

        if implementation.entrypoint == CONTEXT_GET_OPERATION:
            context = access.context
            shown = visible_values(
                context, access.wiki.reader(step), key=key, over=reach.over, read=reach.read
            )
            text = "\n".join(context_lines(shown, key=key))

            return {
                "values": dict(shown),
                "text": text,
                "read": read_record(
                    "context",
                    read_target(key=key, over=reach.over, read=reach.read),
                    revision=context.revision(reach.read),
                    shown=text,
                ),
            }

        if implementation.entrypoint == CONTEXT_SET_OPERATION:
            return {"value": self._set(implementation, inputs, access, key, reach)}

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
        reach: ContextReach,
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
                reach.written,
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
