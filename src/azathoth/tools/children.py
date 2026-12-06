"""Child workflows run in their parent's process (ADR 0159).

A `workflow` implementation runs no source. Its entrypoint names an operation
of the engine's:

- `run` invokes one deployed workflow as a child and gives back its result;
- `loop` invokes one repeatedly, carrying its state from each call to the
  next, until it says it is done.

Each child is invoked as `azathoth workflow invoke` invokes it: it runs its
promoted production state, records its own invocation and run, and records
the lineage of the step that started it (ADR 0104). It is invoked under the
idempotency key of that step's attempt, and of its iteration in a loop
(ADR 0105), so a parent that is resumed reuses the children it already ran.
Nothing starts a process, and a child reaches every provider its parent's
environment turns on, with no environment to grant.

The operations take the inputs, give the outputs and report the failures of
the process implementations they replace, word for word, except that a
failure is no longer quoted as a process's exit.

What invokes a child is a `ChildWorkflows`. The one made current for the work
inside `providing_child_workflows` is used; otherwise, the one Azathoth's own
environment configures, as a child process would have found it.
"""

import asyncio
import importlib
import json
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final, Protocol, TypeGuard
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
    WORKFLOW_LOOP_OPERATION,
    WORKFLOW_RUN_OPERATION,
    WORKFLOW_TOOL_RUNTIME,
    ToolImplementation,
)

CHILD_WAIT_SECONDS: Final = 1.0
"""How long to wait before asking again for a child another process still runs."""

ENVIRONMENT_CHILD_WORKFLOWS_MODULE: Final = "azathoth.cli.children"
"""The module that composes the child workflows Azathoth's environment configures."""

LOOP_DECLARED_TIMEOUT_SECONDS: Final = 86400.0
"""The timeout a loop is bounded by when its implementation declares none."""

LOOP_MARGIN_SECONDS: Final = 60.0
"""How much of a loop's timeout its budget leaves unused (ADR 0093)."""

LOOP_DEFAULT_BUDGET_SECONDS: Final = 7140.0
"""A loop's budget when its settings give none, or less when its timeout is shorter."""

LOOP_DEFAULT_CHILD_TIMEOUT_SECONDS: Final = 600.0
"""How long one iteration's child may run when the settings do not say."""

_OUTPUT_ADAPTER = TypeAdapter(dict[str, JsonValue])


class ChildWorkflowError(ToolExecutionError):
    """Raised when a child workflow cannot be invoked, or did not succeed."""


class ChildWorkflowFailedError(ChildWorkflowError):
    """Raised when a child workflow was invoked and failed, or could not be invoked.

    `reason` is why, and `invocation_id` the invocation it recorded, when it
    recorded one.
    """

    def __init__(
        self,
        workflow_id: UUID,
        *,
        reason: str,
        invocation_id: UUID | None = None,
    ) -> None:
        invocation = f" invocation {invocation_id}" if invocation_id is not None else ""

        super().__init__(f"Child workflow {workflow_id}{invocation} failed: {reason}")

        self.workflow_id = workflow_id
        self.invocation_id = invocation_id
        self.reason = reason


class ChildWorkflowRunningError(ChildWorkflowError):
    """Raised when another process still runs the child an idempotency key names."""

    def __init__(
        self,
        workflow_id: UUID,
        *,
        invocation_id: UUID,
        reason: str,
    ) -> None:
        super().__init__(
            f"Child workflow {workflow_id} invocation {invocation_id} is still running: {reason}"
        )

        self.workflow_id = workflow_id
        self.invocation_id = invocation_id
        self.reason = reason


class _ChildTimedOutError(Exception):
    """Raised inside an operation when a child outlived its time."""

    def __init__(
        self,
        invocation_id: UUID | None,
    ) -> None:
        super().__init__()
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
            ChildWorkflowFailedError: The child could not be invoked, or
                failed.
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
    iteration: int | None = None,
) -> str:
    """Return the key a step attempt's child is invoked under (ADR 0105).

    A loop's child is keyed by its iteration too.
    """

    key = f"azathoth:{step.step.run_id}:{step.step.step_id}:{step.step.attempt}"

    return key if iteration is None else f"{key}:{iteration}"


def _is_number(
    value: JsonValue,
) -> TypeGuard[int | float]:
    """Return whether a JSON value is a number, and not a boolean."""

    return isinstance(value, int | float) and not isinstance(value, bool)


class WorkflowToolExecutor:
    """Execute workflow tool implementations: invoke child workflows in process (ADR 0159).

    A child started by a step records that step's lineage, one level deeper,
    and is invoked under its attempt's key; one that would be nested beyond
    the limit is refused before anything is recorded. A child another
    process still runs is waited for. A child still running when its time
    passes is cancelled.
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

        The implementation's timeout bounds the whole operation.

        Raises:
            UnsupportedToolRuntimeError: The implementation is not a workflow
                implementation.
            ToolExecutionError: The inputs are not what the operation takes,
                or a child was refused, failed, timed out or gave what the
                operation cannot use.
        """

        if implementation.runtime != WORKFLOW_TOOL_RUNTIME:
            raise UnsupportedToolRuntimeError(
                "WorkflowToolExecutor only supports the 'workflow' runtime."
            )

        if implementation.entrypoint == WORKFLOW_RUN_OPERATION:
            return await self._run(implementation, inputs)

        if implementation.entrypoint == WORKFLOW_LOOP_OPERATION:
            try:
                async with asyncio.timeout(implementation.timeout_seconds):
                    return await self._loop(implementation, inputs)
            except TimeoutError as exc:
                assert implementation.timeout_seconds is not None

                raise ToolExecutionError(
                    f"Tool implementation {implementation.id} timed out after "
                    f"{implementation.timeout_seconds:g} seconds."
                ) from exc

        raise ToolExecutionError(
            f"Tool implementation {implementation.id} names operation "
            f"{implementation.entrypoint!r}, which Azathoth does not run."
        )

    async def _run(
        self,
        implementation: ToolImplementation,
        inputs: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        """Invoke one child and return its result, as `run_workflow` does."""

        call = inputs.get("call")

        if not isinstance(call, dict) or "input" not in call:
            raise ToolExecutionError(
                f"Tool implementation {implementation.id} was called without a call naming "
                "a workflow_id and an input."
            )

        workflow_id = call.get("workflow_id")

        try:
            child_id = UUID(str(workflow_id))
        except ValueError as exc:
            raise ChildWorkflowError(
                f"Child workflow {workflow_id!r} is not a workflow ID."
            ) from exc

        timeout = implementation.timeout_seconds

        try:
            result = await self._invoke(child_id, call["input"], timeout_seconds=timeout)
        except _ChildTimedOutError as exc:
            invocation = f" invocation {exc.invocation_id}" if exc.invocation_id else ""

            assert timeout is not None

            raise ChildWorkflowError(
                f"Child workflow {child_id}{invocation} timed out after {timeout:g} seconds."
            ) from exc

        try:
            return _OUTPUT_ADAPTER.validate_python(result)
        except ValidationError as exc:
            raise ToolExecutionError(
                f"Tool implementation {implementation.id} produced invalid output."
            ) from exc

    async def _loop(
        self,
        implementation: ToolImplementation,
        inputs: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        """Invoke a child until it is done, carrying its state, as `loop_workflow` does.

        The child receives `{"state": <state>, "iteration": <n>}` and must
        return `{"state": <next state>, "done": <bool>, "item": <optional>}`.
        The loop stops when the child is done, or after `max_iterations`
        calls, and runs for at most `budget_seconds` (ADR 0093).
        """

        settings = inputs.get("settings")

        if not isinstance(settings, dict):
            settings = {}

        workflow_id = self._loop_child(settings.get("workflow_id"))
        max_iterations = settings.get("max_iterations")

        if not isinstance(max_iterations, int) or isinstance(max_iterations, bool):
            raise ToolExecutionError("Loop settings must set max_iterations to a positive integer.")

        if max_iterations < 1:
            raise ToolExecutionError("Loop settings must set max_iterations to a positive integer.")

        child_timeout = settings.get("child_timeout_seconds", LOOP_DEFAULT_CHILD_TIMEOUT_SECONDS)

        if not _is_number(child_timeout) or child_timeout <= 0:
            raise ToolExecutionError(
                "Loop settings must set child_timeout_seconds to a positive number."
            )

        budget = self._loop_budget(implementation, settings.get("budget_seconds"))
        state = inputs["state"] if "state" in inputs else settings.get("state")
        deadline = time.monotonic() + budget
        items: list[JsonValue] = []
        completed = False
        iteration = 0

        while iteration < max_iterations and not completed:
            iteration += 1
            remaining = deadline - time.monotonic()

            if remaining <= 0:
                raise ToolExecutionError(
                    f"Loop over child workflow {workflow_id} ran out of time "
                    f"after {iteration - 1} iterations."
                )

            timeout = min(float(child_timeout), remaining)
            value = await self._iteration(workflow_id, iteration, state, timeout)

            if not isinstance(value, dict) or not isinstance(value.get("done"), bool):
                raise ToolExecutionError(
                    f"Iteration {iteration}: child workflow {workflow_id} must return an object "
                    f"with a boolean 'done', got {json.dumps(value)}."
                )

            state = value.get("state")
            completed = bool(value["done"])

            if "item" in value:
                items.append(value["item"])

        return {"items": items, "state": state, "iterations": iteration, "completed": completed}

    async def _iteration(
        self,
        workflow_id: UUID,
        iteration: int,
        state: JsonValue,
        timeout: float,
    ) -> JsonValue:
        """Invoke one iteration's child, returning the value of its declared result."""

        prefix = f"Iteration {iteration}: "

        try:
            result = await self._invoke(
                workflow_id,
                {"state": state, "iteration": iteration},
                timeout_seconds=timeout,
                iteration=iteration,
            )
        except _ChildTimedOutError as exc:
            raise ToolExecutionError(
                f"{prefix}child workflow {workflow_id} timed out after {timeout:.0f} seconds."
            ) from exc
        except ChildWorkflowFailedError as exc:
            invocation = f" invocation {exc.invocation_id}" if exc.invocation_id else ""

            raise ToolExecutionError(
                f"{prefix}child workflow {workflow_id}{invocation} failed: {exc.reason}"
            ) from exc
        except ChildWorkflowError as exc:
            raise ToolExecutionError(f"{prefix}{exc}") from exc

        return result.get("result") if isinstance(result, dict) else None

    @staticmethod
    def _loop_child(
        workflow_id: JsonValue,
    ) -> UUID:
        """Return the child a loop's settings name."""

        try:
            if isinstance(workflow_id, str) and workflow_id:
                return UUID(workflow_id)
        except ValueError:
            pass

        raise ToolExecutionError("Loop settings must name the child workflow_id.")

    @staticmethod
    def _loop_budget(
        implementation: ToolImplementation,
        budget: JsonValue,
    ) -> float:
        """Return how long a loop may run, within its timeout less a margin (ADR 0093)."""

        timeout = (
            implementation.timeout_seconds
            if implementation.timeout_seconds is not None
            else LOOP_DECLARED_TIMEOUT_SECONDS
        )
        ceiling = timeout - LOOP_MARGIN_SECONDS

        if budget is None:
            return min(LOOP_DEFAULT_BUDGET_SECONDS, ceiling)

        if not _is_number(budget) or budget <= 0:
            raise ToolExecutionError("Loop settings must set budget_seconds to a positive number.")

        seconds = float(budget)

        if seconds > ceiling:
            raise ToolExecutionError(
                f"Loop budget of {seconds:g} seconds exceeds the tool's timeout of "
                f"{timeout:g} seconds less a {LOOP_MARGIN_SECONDS:.0f}-second margin."
            )

        return seconds

    async def _invoke(
        self,
        workflow_id: UUID,
        child_input: JsonValue,
        *,
        timeout_seconds: float | None,
        iteration: int | None = None,
    ) -> JsonValue:
        """Invoke one child from the running step, and return its result.

        Raises:
            ChildWorkflowError: The child would be nested too deeply, or was
                refused or failed.
            _ChildTimedOutError: The child outlived its time, and was
                cancelled.
        """

        step = active_step_lineage()
        key = child_idempotency_key(step, iteration) if step is not None else None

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
            raise _ChildTimedOutError(
                children.invocation_id(key) if key is not None else None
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


__all__ = [
    "CHILD_WAIT_SECONDS",
    "ENVIRONMENT_CHILD_WORKFLOWS_MODULE",
    "LOOP_DECLARED_TIMEOUT_SECONDS",
    "LOOP_DEFAULT_BUDGET_SECONDS",
    "LOOP_DEFAULT_CHILD_TIMEOUT_SECONDS",
    "LOOP_MARGIN_SECONDS",
    "ChildWorkflowCall",
    "ChildWorkflowError",
    "ChildWorkflowFailedError",
    "ChildWorkflowRunningError",
    "ChildWorkflows",
    "WorkflowToolExecutor",
    "active_child_workflows",
    "child_idempotency_key",
    "environment_child_workflows",
    "providing_child_workflows",
]
