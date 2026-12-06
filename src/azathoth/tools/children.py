"""Child workflows run in their parent's process (ADR 0159).

A `workflow` implementation runs no source. Its entrypoint names an operation
of the engine's, and `run` invokes one deployed workflow as a child and gives
back its result. The child is invoked as `azathoth workflow invoke` invokes
it: it runs its promoted production state, records its own invocation and
run, and records the lineage of the step that started it (ADR 0104). It is
invoked under the idempotency key of that step's attempt (ADR 0105), so a
parent that is resumed reuses the child it already ran. Nothing starts a
process, and the child reaches every provider its parent's environment turns
on, with no environment to grant.

What invokes a child is a `ChildWorkflows`. The one made current for the work
inside `providing_child_workflows` is used; otherwise, the one Azathoth's own
environment configures, as a child process would have found it.
"""

import asyncio
import importlib
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final, Protocol
from uuid import UUID

from pydantic import JsonValue, TypeAdapter, ValidationError

from azathoth.context import (
    LineageError,
    StepLineage,
    WorkflowDepthError,
    WorkflowLineage,
    active_step_lineage,
    child_lineage,
)
from azathoth.tools.exceptions import (
    ToolExecutionError,
    UnsupportedToolRuntimeError,
)
from azathoth.tools.implementation import (
    WORKFLOW_RUN_OPERATION,
    WORKFLOW_TOOL_RUNTIME,
    ToolImplementation,
)

CHILD_WAIT_SECONDS: Final = 1.0
"""How long to wait before asking again for a child another process still runs."""

ENVIRONMENT_CHILD_WORKFLOWS_MODULE: Final = "azathoth.cli.children"
"""The module that composes the child workflows Azathoth's environment configures."""

_OUTPUT_ADAPTER = TypeAdapter(dict[str, JsonValue])


class ChildWorkflowError(ToolExecutionError):
    """Raised when a child workflow cannot be invoked, or did not succeed."""


class ChildWorkflowRunningError(ChildWorkflowError):
    """Raised when another process still runs the child an idempotency key names."""

    def __init__(
        self,
        message: str,
        *,
        invocation_id: UUID,
    ) -> None:
        super().__init__(message)
        self.invocation_id = invocation_id


@dataclass(frozen=True)
class ChildWorkflowCall:
    """One child to invoke: the workflow, its input, its key and its lineage.

    A child started outside a step has no key and no lineage, and is a root.
    """

    workflow_id: UUID
    input: JsonValue
    idempotency_key: str | None = None
    lineage: WorkflowLineage | None = None


class ChildWorkflows(Protocol):
    """Invoke child workflows, and find the invocation a key recorded."""

    async def invoke(
        self,
        call: ChildWorkflowCall,
    ) -> JsonValue:
        """Invoke one child and return its result.

        Raises:
            ChildWorkflowRunningError: Another process still runs the
                invocation the call's key names.
            ChildWorkflowError: The child could not be invoked, or failed.
        """

        ...

    def invocation_id(
        self,
        idempotency_key: str,
    ) -> UUID | None:
        """Return the invocation a key recorded, or None when it recorded none."""

        ...


_ACTIVE: ContextVar[ChildWorkflows | None] = ContextVar(
    "azathoth_active_child_workflows",
    default=None,
)


def active_child_workflows() -> ChildWorkflows | None:
    """Return the child workflows made current for the running work, if any."""

    return _ACTIVE.get()


@contextmanager
def providing_child_workflows(
    children: ChildWorkflows,
) -> Iterator[ChildWorkflows]:
    """Invoke children with these for the work inside the block.

    The previous ones are restored afterwards.
    """

    token = _ACTIVE.set(children)

    try:
        yield children
    finally:
        _ACTIVE.reset(token)


def environment_child_workflows() -> ChildWorkflows:
    """Return the child workflows Azathoth's own environment configures.

    They are composed by the command line, which tools never import, so the
    module is found by name the first time it is needed.
    """

    module = importlib.import_module(ENVIRONMENT_CHILD_WORKFLOWS_MODULE)
    children: ChildWorkflows = module.environment_child_workflows()

    return children


def child_idempotency_key(
    step: StepLineage,
) -> str:
    """Return the key a step attempt's child is invoked under (ADR 0105)."""

    return f"azathoth:{step.step.run_id}:{step.step.step_id}:{step.step.attempt}"


class WorkflowToolExecutor:
    """Execute workflow tool implementations: invoke child workflows in process (ADR 0159).

    A child started by a step records that step's lineage, one level deeper,
    and is invoked under its attempt's key; one that would be nested beyond
    the limit is refused before anything is recorded. A child another
    process still runs is waited for. The implementation's timeout bounds
    the whole call, and a child still running when it passes is cancelled.
    """

    def __init__(
        self,
        children: ChildWorkflows | None = None,
        *,
        default: Callable[[], ChildWorkflows] = environment_child_workflows,
        wait_seconds: float = CHILD_WAIT_SECONDS,
    ) -> None:
        self._children = children
        self._default = default
        self._wait_seconds = wait_seconds

    async def execute(
        self,
        implementation: ToolImplementation,
        inputs: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        """Run the operation the implementation names with structured inputs.

        Raises:
            UnsupportedToolRuntimeError: The implementation is not a workflow
                implementation.
            ToolExecutionError: The call is not well formed, or the child
                was refused, failed, timed out or gave no JSON object.
        """

        if implementation.runtime != WORKFLOW_TOOL_RUNTIME:
            raise UnsupportedToolRuntimeError(
                "WorkflowToolExecutor only supports the 'workflow' runtime."
            )

        if implementation.entrypoint != WORKFLOW_RUN_OPERATION:
            raise ToolExecutionError(
                f"Tool implementation {implementation.id} names operation "
                f"{implementation.entrypoint!r}, which Azathoth does not run."
            )

        workflow_id, child_input = self._call(implementation, inputs)

        return self._decode_output(
            implementation,
            await self.invoke(
                workflow_id,
                child_input,
                timeout_seconds=implementation.timeout_seconds,
            ),
        )

    async def invoke(
        self,
        workflow_id: UUID,
        child_input: JsonValue,
        *,
        timeout_seconds: float | None,
    ) -> JsonValue:
        """Invoke one child from the running step, and return its result.

        Raises:
            ToolExecutionError: The child was refused, failed or timed out.
        """

        step = active_step_lineage()
        key = child_idempotency_key(step) if step is not None else None

        try:
            lineage = child_lineage(step, workflow_id=workflow_id) if step is not None else None
        except (WorkflowDepthError, LineageError) as exc:
            raise ChildWorkflowError(str(exc)) from exc

        children = self._children or active_child_workflows() or self._default()
        call = ChildWorkflowCall(
            workflow_id=workflow_id,
            input=child_input,
            idempotency_key=key,
            lineage=lineage,
        )

        try:
            async with asyncio.timeout(timeout_seconds):
                return await self._until_finished(children, call)
        except TimeoutError as exc:
            invocation_id = children.invocation_id(key) if key is not None else None
            invocation = f" invocation {invocation_id}" if invocation_id is not None else ""

            assert timeout_seconds is not None

            raise ChildWorkflowError(
                f"Child workflow {workflow_id}{invocation} timed out after "
                f"{timeout_seconds:g} seconds."
            ) from exc

    async def _until_finished(
        self,
        children: ChildWorkflows,
        call: ChildWorkflowCall,
    ) -> JsonValue:
        """Invoke a child, waiting while another process still runs it."""

        while True:
            started = time.monotonic()

            try:
                return await children.invoke(call)
            except ChildWorkflowRunningError:
                waited = time.monotonic() - started
                await asyncio.sleep(max(self._wait_seconds - waited, 0.0))

    @staticmethod
    def _call(
        implementation: ToolImplementation,
        inputs: dict[str, JsonValue],
    ) -> tuple[UUID, JsonValue]:
        """Return the workflow and the input a `run` call names."""

        call = inputs.get("call")

        if not isinstance(call, dict) or "input" not in call:
            raise ToolExecutionError(
                f"Tool implementation {implementation.id} was called without a call naming "
                "a workflow_id and an input."
            )

        workflow_id = call.get("workflow_id")

        try:
            return UUID(str(workflow_id)), call["input"]
        except ValueError as exc:
            raise ChildWorkflowError(
                f"Child workflow {workflow_id!r} is not a workflow ID."
            ) from exc

    @staticmethod
    def _decode_output(
        implementation: ToolImplementation,
        result: JsonValue,
    ) -> dict[str, JsonValue]:
        """Return a child's result, which must be a JSON object."""

        try:
            return _OUTPUT_ADAPTER.validate_python(result)
        except ValidationError as exc:
            raise ToolExecutionError(
                f"Tool implementation {implementation.id} produced invalid output."
            ) from exc


__all__ = [
    "CHILD_WAIT_SECONDS",
    "ENVIRONMENT_CHILD_WORKFLOWS_MODULE",
    "ChildWorkflowCall",
    "ChildWorkflowError",
    "ChildWorkflowRunningError",
    "ChildWorkflows",
    "WorkflowToolExecutor",
    "active_child_workflows",
    "child_idempotency_key",
    "environment_child_workflows",
    "providing_child_workflows",
]
