"""Tests for the workflow runtime: child workflows invoked in their parent's process (ADR 0159)."""

import asyncio
import json
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from pydantic import JsonValue, ValidationError

from azathoth.context import (
    MAX_WORKFLOW_DEPTH,
    LineageRun,
    LineageStep,
    StepLineage,
    child_lineage,
    running_step,
)
from azathoth.tools import (
    WORKFLOW_OPERATIONS,
    WORKFLOW_TOOL_RUNTIME,
    ChildWorkflowCall,
    ChildWorkflowError,
    ChildWorkflowFailedError,
    ChildWorkflowRunningError,
    ChildWorkflows,
    ToolDefinition,
    ToolExecutionError,
    ToolImplementation,
    ToolImplementationCatalog,
    ToolImplementationResolver,
    ToolInputSchema,
    ToolOutputSchema,
    ToolRequirement,
    UnsupportedToolRuntimeError,
    WorkflowToolExecutor,
    child_idempotency_key,
    default_tool_executors,
    providing_child_workflows,
    supported_tool_runtimes,
)

TOOL_ID = UUID("c1590000-0000-4000-8000-000000000001")

CHILD_ID = UUID("c1590000-0000-4000-8000-000000000002")

INVOCATION_ID = UUID("c1590000-0000-4000-8000-000000000003")

STEP = StepLineage(
    step=LineageStep(
        workflow_id=UUID("c1590000-0000-4000-8000-000000000011"),
        run_id=UUID("c1590000-0000-4000-8000-000000000012"),
        step_id=UUID("c1590000-0000-4000-8000-000000000013"),
        attempt=2,
    ),
    depth=3,
    root=LineageRun(
        workflow_id=UUID("c1590000-0000-4000-8000-000000000021"),
        run_id=UUID("c1590000-0000-4000-8000-000000000022"),
    ),
)

RESULT: dict[str, JsonValue] = {"result": 7}


def implementation(
    **fields: object,
) -> ToolImplementation:
    """Return a workflow implementation of the `run` operation."""

    return ToolImplementation.model_validate(
        {"tool_id": TOOL_ID, "tool_version": "1.0.0", "runtime": WORKFLOW_TOOL_RUNTIME, **fields}
    )


def refusal(
    **fields: object,
) -> str:
    """Return why a workflow implementation with these fields is refused."""

    with pytest.raises(ValidationError) as raised:
        implementation(**fields)

    message: str = raised.value.errors()[0]["msg"]

    return message.removeprefix("Value error, ")


class Children:
    """Stand-in child workflows: record each call, and answer as told."""

    def __init__(
        self,
        *answers: JsonValue | Exception,
        hang: bool = False,
    ) -> None:
        self.calls: list[ChildWorkflowCall] = []
        self.cancelled = False
        self._answers = list(answers) or [RESULT]
        self._hang = hang

    async def invoke(
        self,
        call: ChildWorkflowCall,
    ) -> JsonValue:
        """Record the call, then answer it."""

        self.calls.append(call)

        if self._hang:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled = True
                raise

        answer = self._answers.pop(0) if len(self._answers) > 1 else self._answers[0]

        if isinstance(answer, Exception):
            raise answer

        return answer

    def invocation_id(
        self,
        idempotency_key: str,
    ) -> UUID | None:
        """Return the invocation every key recorded."""

        return INVOCATION_ID


def call(
    workflow_id: object = CHILD_ID,
    child_input: JsonValue = "two words",
) -> dict[str, JsonValue]:
    """Return a `run` call's inputs."""

    return {"call": {"workflow_id": str(workflow_id), "input": child_input}}


def execute(
    children: ChildWorkflows,
    inputs: dict[str, JsonValue] | None = None,
    *,
    step: StepLineage | None = None,
    **fields: object,
) -> dict[str, JsonValue]:
    """Execute a workflow implementation with these children, in a step when one is given."""

    executor = WorkflowToolExecutor(children, wait_seconds=0.0)
    given = call() if inputs is None else inputs

    async def run() -> dict[str, JsonValue]:
        if step is None:
            return await executor.execute(implementation(**fields), given)

        with running_step(step):
            return await executor.execute(implementation(**fields), given)

    return asyncio.run(run())


def test_workflow_is_a_supported_runtime_with_its_own_executor() -> None:
    assert supported_tool_runtimes() == (
        "context",
        "mcp",
        "process",
        "python",
        "wiki",
        "workflow",
    )
    assert isinstance(default_tool_executors()[WORKFLOW_TOOL_RUNTIME], WorkflowToolExecutor)


def test_a_workflow_implementation_runs_an_operation_and_no_source() -> None:
    found = implementation(timeout_seconds=60.0)

    assert WORKFLOW_OPERATIONS == ("run", "loop", "map")
    assert found.entrypoint == "run"
    assert found.source is None
    assert found.model_dump(mode="json") == {
        "id": str(found.id),
        "tool_id": str(TOOL_ID),
        "tool_version": "1.0.0",
        "version": "1.0.0",
        "runtime": "workflow",
        "entrypoint": "run",
        "timeout_seconds": 60.0,
    }


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        (
            {"source": "def run():\n    return {}\n"},
            "A workflow tool implementation runs the engine's operation its entrypoint names, "
            "so it declares no source.",
        ),
        (
            {"entrypoint": "fork"},
            "Workflow tool implementation entrypoint 'fork' names no operation; operations: run, "
            "loop, map.",
        ),
        (
            {"command": ["python"]},
            "Only process tool implementations may declare a command.",
        ),
        (
            {"environment": ["OPENROUTER_API_KEY"]},
            "Only process tool implementations, and MCP ones whose server they start, "
            "may grant environment variables.",
        ),
        (
            {"content_inputs": ["document"]},
            "Only process tool implementations may take content inputs.",
        ),
    ],
    ids=["source", "unknown-operation", "command", "grants", "content-inputs"],
)
def test_a_workflow_implementation_declares_only_its_operation_and_timeout(
    fields: dict[str, object],
    message: str,
) -> None:
    assert refusal(**fields) == message


def test_a_child_started_outside_a_step_is_a_root_with_no_key() -> None:
    children = Children()

    assert execute(children) == RESULT
    assert children.calls == [
        ChildWorkflowCall(workflow_id=CHILD_ID, input="two words", idempotency_key=None)
    ]


def test_a_child_records_its_steps_lineage_and_runs_under_its_attempts_key() -> None:
    children = Children()

    assert execute(children, step=STEP) == RESULT
    assert child_idempotency_key(STEP) == (
        f"azathoth:{STEP.step.run_id}:{STEP.step.step_id}:{STEP.step.attempt}"
    )
    assert children.calls == [
        ChildWorkflowCall(
            workflow_id=CHILD_ID,
            input="two words",
            idempotency_key=child_idempotency_key(STEP),
            lineage=child_lineage(STEP, workflow_id=CHILD_ID),
        )
    ]


def test_a_child_beyond_the_depth_limit_is_refused_before_it_is_invoked() -> None:
    children = Children()
    deepest = STEP.model_copy(update={"depth": MAX_WORKFLOW_DEPTH})

    with pytest.raises(ChildWorkflowError) as raised:
        execute(children, step=deepest)

    assert str(raised.value) == (
        f"Workflow {CHILD_ID} would run at depth 9, beyond the limit of 8 nested workflows."
    )
    assert children.calls == []


def test_a_child_at_the_depth_limit_runs() -> None:
    children = Children()

    execute(children, step=STEP.model_copy(update={"depth": MAX_WORKFLOW_DEPTH - 1}))

    assert children.calls[0].lineage is not None
    assert children.calls[0].lineage.depth == MAX_WORKFLOW_DEPTH


def test_a_child_another_process_still_runs_is_waited_for() -> None:
    running = ChildWorkflowRunningError(CHILD_ID, invocation_id=INVOCATION_ID, reason="Busy.")
    children = Children(running, running, RESULT)

    assert execute(children, step=STEP) == RESULT
    assert len(children.calls) == 3
    assert len({call.idempotency_key for call in children.calls}) == 1


def test_a_child_that_outlives_the_timeout_is_cancelled_and_named() -> None:
    children = Children(hang=True)

    with pytest.raises(ChildWorkflowError) as raised:
        execute(children, step=STEP, timeout_seconds=0.05)

    assert str(raised.value) == (
        f"Child workflow {CHILD_ID} invocation {INVOCATION_ID} timed out after 0.05 seconds."
    )
    assert children.cancelled


def test_a_child_started_outside_a_step_that_times_out_names_no_invocation() -> None:
    with pytest.raises(ChildWorkflowError) as raised:
        execute(Children(hang=True), timeout_seconds=0.05)

    assert str(raised.value) == f"Child workflow {CHILD_ID} timed out after 0.05 seconds."


def test_a_child_waited_for_past_the_timeout_times_out() -> None:
    running = ChildWorkflowRunningError(CHILD_ID, invocation_id=INVOCATION_ID, reason="Busy.")

    with pytest.raises(ChildWorkflowError, match="timed out after 0.05 seconds"):
        execute(Children(running), step=STEP, timeout_seconds=0.05)


def test_a_failed_child_fails_the_tool_with_its_own_message() -> None:
    failed = ChildWorkflowFailedError(CHILD_ID, invocation_id=INVOCATION_ID, reason="Broke.")

    with pytest.raises(ChildWorkflowError) as raised:
        execute(Children(failed), step=STEP)

    assert raised.value is failed
    assert str(failed) == f"Child workflow {CHILD_ID} invocation {INVOCATION_ID} failed: Broke."
    assert isinstance(raised.value, ToolExecutionError)


@pytest.mark.parametrize("result", [7, "seven", [7], None])
def test_a_child_whose_result_is_not_an_object_is_invalid_output(
    result: JsonValue,
) -> None:
    with pytest.raises(ToolExecutionError, match="produced invalid output"):
        execute(Children(result))


@pytest.mark.parametrize(
    "inputs",
    [{}, {"call": "x"}, {"call": {"workflow_id": str(CHILD_ID)}}],
    ids=["no-call", "not-an-object", "no-input"],
)
def test_a_malformed_call_is_refused(
    inputs: dict[str, JsonValue],
) -> None:
    children = Children()

    with pytest.raises(ToolExecutionError, match="without a call naming a workflow_id"):
        execute(children, inputs)

    assert children.calls == []


def test_a_workflow_id_that_is_not_one_is_refused() -> None:
    with pytest.raises(ChildWorkflowError) as raised:
        execute(Children(), call("not-a-uuid"))

    assert str(raised.value) == "Child workflow 'not-a-uuid' is not a workflow ID."


def timed(
    seconds: JsonValue,
) -> dict[str, JsonValue]:
    """Return a `run` call's inputs that give the child this long, as `run_workflow` 1.1.0 does."""

    return {**call(), "child_timeout_seconds": seconds}


def test_a_child_is_given_the_time_the_call_says() -> None:
    children = Children(hang=True)

    with pytest.raises(ChildWorkflowError) as raised:
        execute(children, timed(0.05), step=STEP, timeout_seconds=86400.0)

    assert str(raised.value) == (
        f"Child workflow {CHILD_ID} invocation {INVOCATION_ID} timed out after 0.05 seconds."
    )
    assert children.cancelled


def test_a_child_given_time_enough_returns_its_result() -> None:
    assert execute(Children(), timed(30), step=STEP, timeout_seconds=86400.0) == RESULT


def test_a_child_the_call_gives_no_time_is_given_55_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    given: list[float | None] = []
    invoke = WorkflowToolExecutor._invoke

    async def recording(
        self: WorkflowToolExecutor,
        workflow_id: UUID,
        child_input: JsonValue,
        *,
        timeout_seconds: float | None,
        index: int | None = None,
    ) -> JsonValue:
        given.append(timeout_seconds)

        return await invoke(
            self, workflow_id, child_input, timeout_seconds=timeout_seconds, index=index
        )

    monkeypatch.setattr(WorkflowToolExecutor, "_invoke", recording)

    execute(Children(), timeout_seconds=86400.0)
    execute(Children(), timeout_seconds=60.0)
    execute(Children(), timeout_seconds=30.0)

    assert given == [55.0, 55.0, 30.0]


@pytest.mark.parametrize("seconds", [0, -1, True, "ten", None])
def test_a_child_timeout_that_is_not_seconds_above_zero_is_refused_before_any_child_runs(
    seconds: JsonValue,
) -> None:
    children = Children()

    with pytest.raises(ToolExecutionError) as raised:
        execute(children, timed(seconds), timeout_seconds=86400.0)

    assert str(raised.value) == "child_timeout_seconds must be a positive number."
    assert children.calls == []


def test_a_child_timeout_beyond_the_timeout_less_the_margin_is_refused() -> None:
    children = Children()

    with pytest.raises(ToolExecutionError) as raised:
        execute(children, timed(100), timeout_seconds=60.0)

    assert str(raised.value) == (
        "child_timeout_seconds of 100 exceeds the tool's timeout of 60 seconds "
        "less a 5-second margin."
    )
    assert children.calls == []


def test_children_made_current_are_used_before_the_environments() -> None:
    current = Children()
    asked: list[str] = []

    def default() -> ChildWorkflows:
        asked.append("default")

        return Children()

    executor = WorkflowToolExecutor(default=default)

    async def run() -> dict[str, JsonValue]:
        with providing_child_workflows(current):
            return await executor.execute(implementation(), call())

    assert asyncio.run(run()) == RESULT
    assert len(current.calls) == 1
    assert asked == []

    asyncio.run(executor.execute(implementation(), call()))

    assert asked == ["default"]


def test_another_runtime_is_not_the_workflow_executors() -> None:
    process = ToolImplementation(
        tool_id=TOOL_ID,
        tool_version="1.0.0",
        runtime="process",
        source="print('{}')",
        command=("python",),
    )

    with pytest.raises(UnsupportedToolRuntimeError):
        asyncio.run(WorkflowToolExecutor(Children()).execute(process, call()))


# Loops


class Countdown:
    """A stand-in countdown child: each call takes one off the state until it reaches zero."""

    def __init__(
        self,
        *,
        result: Callable[[int], JsonValue] | None = None,
        fail: Exception | None = None,
    ) -> None:
        self.calls: list[ChildWorkflowCall] = []
        self._result = result
        self._fail = fail

    async def invoke(
        self,
        call: ChildWorkflowCall,
    ) -> JsonValue:
        """Count down once, as the child's declared result."""

        self.calls.append(call)

        if self._fail is not None:
            raise self._fail

        assert isinstance(call.input, dict)

        state = call.input["state"]

        assert isinstance(state, dict)

        remaining = state["remaining"]

        assert isinstance(remaining, int)

        if self._result is not None:
            return {"result": self._result(remaining)}

        return {
            "result": {
                "state": {"remaining": remaining - 1},
                "done": remaining == 1,
                "item": remaining,
            }
        }

    def invocation_id(
        self,
        idempotency_key: str,
    ) -> UUID | None:
        """Return the invocation every key recorded."""

        return INVOCATION_ID


def loop(
    children: ChildWorkflows,
    *,
    step: StepLineage | None = STEP,
    state: JsonValue = None,
    **settings: JsonValue,
) -> dict[str, JsonValue]:
    """Run the loop operation over a child, with settings beside its required ones."""

    inputs: dict[str, JsonValue] = {
        "settings": {"workflow_id": str(CHILD_ID), "max_iterations": 10, **settings},
    }

    if state is not None:
        inputs["state"] = state

    timeout = settings.pop("tool_timeout", None)

    if timeout is not None:
        assert isinstance(inputs["settings"], dict)
        inputs["settings"].pop("tool_timeout")

    return execute(
        children,
        inputs,
        step=step,
        entrypoint="loop",
        timeout_seconds=86400.0 if timeout is None else timeout,
    )


def loop_refusal(
    children: ChildWorkflows | None = None,
    **settings: Any,
) -> str:
    """Return why a loop with these settings fails."""

    with pytest.raises(ToolExecutionError) as raised:
        loop(children or Countdown(), state={"remaining": 3}, **settings)

    return str(raised.value)


def test_a_loop_runs_its_child_until_it_is_done() -> None:
    children = Countdown()

    assert loop(children, state={"remaining": 3}) == {
        "items": [3, 2, 1],
        "state": {"remaining": 0},
        "iterations": 3,
        "completed": True,
    }
    assert [call.input for call in children.calls] == [
        {"state": {"remaining": 3}, "iteration": 1},
        {"state": {"remaining": 2}, "iteration": 2},
        {"state": {"remaining": 1}, "iteration": 3},
    ]


def test_each_iteration_runs_under_a_key_of_its_own_and_the_steps_lineage() -> None:
    children = Countdown()

    loop(children, state={"remaining": 2})

    assert [call.idempotency_key for call in children.calls] == [
        child_idempotency_key(STEP, 1),
        child_idempotency_key(STEP, 2),
    ]
    assert child_idempotency_key(STEP, 2) == f"{child_idempotency_key(STEP)}:2"
    assert {call.lineage for call in children.calls} == {child_lineage(STEP, workflow_id=CHILD_ID)}


def test_a_loop_outside_a_step_runs_its_children_without_keys() -> None:
    children = Countdown()

    loop(children, step=None, state={"remaining": 2})

    assert [call.idempotency_key for call in children.calls] == [None, None]


def test_a_loop_stops_at_its_iteration_limit() -> None:
    assert loop(Countdown(), state={"remaining": 3}, max_iterations=2) == {
        "items": [3, 2],
        "state": {"remaining": 1},
        "iterations": 2,
        "completed": False,
    }


def test_a_loop_starts_from_its_settings_state_when_the_caller_gives_none() -> None:
    settings: dict[str, JsonValue] = {
        "workflow_id": str(CHILD_ID),
        "max_iterations": 10,
        "state": {"remaining": 2},
    }

    def items(
        inputs: dict[str, JsonValue],
    ) -> JsonValue:
        return execute(Countdown(), inputs, entrypoint="loop", timeout_seconds=86400.0)["items"]

    assert items({"settings": settings}) == [2, 1]
    assert items({"settings": settings, "state": {"remaining": 1}}) == [1]


def test_a_child_that_ignores_the_loop_protocol_is_refused() -> None:
    assert loop_refusal(Countdown(result=lambda remaining: 7)) == (
        f"Iteration 1: child workflow {CHILD_ID} must return an object with a boolean 'done', "
        "got 7."
    )


def test_a_failing_iteration_is_named_with_its_invocation() -> None:
    failed = ChildWorkflowFailedError(
        CHILD_ID,
        invocation_id=INVOCATION_ID,
        reason="The requested workflow is not deployed to production.",
    )

    assert loop_refusal(Countdown(fail=failed)) == (
        f"Iteration 1: child workflow {CHILD_ID} invocation {INVOCATION_ID} failed: "
        "The requested workflow is not deployed to production."
    )


def test_a_loop_child_beyond_the_depth_limit_is_refused_by_the_engine() -> None:
    children = Countdown()

    with pytest.raises(ToolExecutionError) as raised:
        loop(
            children,
            step=STEP.model_copy(update={"depth": MAX_WORKFLOW_DEPTH}),
            state={"remaining": 3},
        )

    assert str(raised.value) == (
        f"Iteration 1: Workflow {CHILD_ID} would run at depth 9, "
        "beyond the limit of 8 nested workflows."
    )
    assert children.calls == []


def test_an_iteration_that_outlives_its_timeout_is_cancelled() -> None:
    children = Children(hang=True)

    with pytest.raises(ToolExecutionError) as raised:
        loop(children, state={"remaining": 3}, child_timeout_seconds=0.05)

    assert str(raised.value) == f"Iteration 1: child workflow {CHILD_ID} timed out after 0 seconds."
    assert children.cancelled


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"workflow_id": ""}, "Loop settings must name the child workflow_id."),
        ({"workflow_id": "not-a-uuid"}, "Loop settings must name the child workflow_id."),
        ({"max_iterations": 0}, "Loop settings must set max_iterations to a positive integer."),
        ({"max_iterations": True}, "Loop settings must set max_iterations to a positive integer."),
        ({"budget_seconds": 0}, "Loop settings must set budget_seconds to a positive number."),
        ({"budget_seconds": -5}, "Loop settings must set budget_seconds to a positive number."),
        ({"budget_seconds": True}, "Loop settings must set budget_seconds to a positive number."),
        ({"budget_seconds": "600"}, "Loop settings must set budget_seconds to a positive number."),
        (
            {"child_timeout_seconds": 0},
            "Loop settings must set child_timeout_seconds to a positive number.",
        ),
        (
            {"budget_seconds": 86341},
            "Loop budget of 86341 seconds exceeds the tool's timeout of 86400 seconds less a "
            "60-second margin.",
        ),
        (
            {"budget_seconds": 61, "tool_timeout": 120.0},
            "Loop budget of 61 seconds exceeds the tool's timeout of 120 seconds less a "
            "60-second margin.",
        ),
    ],
    ids=[
        "no-child",
        "child-not-an-id",
        "zero-iterations",
        "boolean-iterations",
        "zero-budget",
        "negative-budget",
        "boolean-budget",
        "string-budget",
        "zero-child-timeout",
        "budget-beyond-timeout",
        "budget-beyond-shorter-timeout",
    ],
)
def test_loop_settings_are_checked_before_any_child_runs(
    settings: dict[str, JsonValue],
    message: str,
) -> None:
    children = Countdown()

    assert loop_refusal(children, **settings) == message
    assert children.calls == []


def test_a_loop_runs_within_an_explicit_budget_and_a_shorter_timeout() -> None:
    assert loop(Countdown(), state={"remaining": 3}, budget_seconds=600)["completed"] is True
    assert loop(Countdown(), state={"remaining": 3}, tool_timeout=120.0)["completed"] is True


def test_a_loop_waits_for_an_iteration_another_process_still_runs() -> None:
    running = ChildWorkflowRunningError(CHILD_ID, invocation_id=INVOCATION_ID, reason="Busy.")
    children = Children(running, {"result": {"state": None, "done": True, "item": "x"}})

    assert loop(children, state={"remaining": 1})["items"] == ["x"]
    assert len(children.calls) == 2


# Choosing an implementation


def tool_with(
    *runtimes: str,
) -> tuple[ToolDefinition, ToolImplementationResolver]:
    """Return a tool, and a resolver of its implementations on these runtimes, in this order."""

    definition = ToolDefinition(
        id=TOOL_ID,
        name="run_child",
        description="Run a child.",
        version="1.0.0",
        input_schema=ToolInputSchema(json_schema={"type": "object"}),
        output_schema=ToolOutputSchema(json_schema={"type": "object"}),
    )
    sources: dict[str, dict[str, object]] = {
        "process": {"source": "print('{}')", "command": ["python"]},
        "python": {"source": "def run():\n    return {}\n"},
        "workflow": {},
    }
    implementations = tuple(
        ToolImplementation.model_validate(
            {"tool_id": TOOL_ID, "tool_version": "1.0.0", "runtime": runtime, **sources[runtime]}
        )
        for runtime in runtimes
    )

    return definition, ToolImplementationResolver(
        ToolImplementationCatalog(implementations=implementations)
    )


def runtimes_for(
    runtime: str | None,
    *available: str,
) -> list[str]:
    """Return the runtimes of the implementations a requirement naming a runtime, or none, gets."""

    definition, resolver = tool_with(*available)
    requirement = ToolRequirement(name="run_child", version="1.0.0", runtime=runtime)

    return [
        implementation.runtime
        for implementation in resolver.resolve_for_requirement(definition, requirement)
    ]


def test_a_step_naming_no_runtime_runs_its_child_in_process_first() -> None:
    assert runtimes_for(None, "process", "workflow") == ["workflow", "process"]
    assert runtimes_for(None, "workflow", "process") == ["workflow", "process"]


def test_a_step_naming_a_runtime_gets_only_that_runtime() -> None:
    assert runtimes_for("process", "process", "workflow") == ["process"]
    assert runtimes_for("workflow", "process", "workflow") == ["workflow"]


def test_other_tools_keep_their_implementations_in_order() -> None:
    assert runtimes_for(None, "python", "process") == ["python", "process"]
    assert runtimes_for(None, "process", "python") == ["process", "python"]


# Maps


class Mapping:
    """A stand-in mapped child: echo each item, after waiting as long as the item says.

    It counts how many children run at once, and fails an item that asks it to.
    """

    def __init__(self) -> None:
        self.calls: list[ChildWorkflowCall] = []
        self.running = 0
        self.most = 0
        self.cancelled = 0

    async def invoke(
        self,
        call: ChildWorkflowCall,
    ) -> JsonValue:
        """Echo the item as the child's emitted result."""

        self.calls.append(call)
        self.running += 1
        self.most = max(self.most, self.running)

        assert isinstance(call.input, dict)

        item = call.input["item"]

        assert isinstance(item, dict)

        try:
            wait = item.get("sleep", 0.0)

            assert isinstance(wait, float | int)

            await asyncio.sleep(wait)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.running -= 1

        if item.get("fail"):
            raise ChildWorkflowFailedError(
                CHILD_ID, invocation_id=INVOCATION_ID, reason=f"Item {call.input['index']} broke."
            )

        return {"result": {"value": item.get("value"), "index": call.input["index"]}}

    def invocation_id(
        self,
        idempotency_key: str,
    ) -> UUID | None:
        """Return the invocation every key recorded."""

        return INVOCATION_ID


def mapped(
    children: ChildWorkflows,
    items: list[JsonValue],
    *,
    step: StepLineage | None = STEP,
    **settings: JsonValue,
) -> dict[str, JsonValue]:
    """Run the map operation over the items, with settings beside its required ones."""

    return execute(
        children,
        {
            "settings": {"workflow_id": str(CHILD_ID), "max_items": 200, **settings},
            "items": items,
        },
        step=step,
        entrypoint="map",
        timeout_seconds=86400.0,
    )


def map_refusal(
    items: list[JsonValue],
    children: ChildWorkflows | None = None,
    **settings: Any,
) -> str:
    """Return why a map over the items fails."""

    with pytest.raises(ToolExecutionError) as raised:
        mapped(children or Mapping(), items, **settings)

    return str(raised.value)


def echoes(
    *values: JsonValue,
) -> list[JsonValue]:
    """Return what the stand-in child emits for each value, in order."""

    return [{"result": {"value": value, "index": index}} for index, value in enumerate(values)]


def test_a_map_returns_every_childs_result_in_item_order() -> None:
    items: list[JsonValue] = [
        {"value": "slowest", "sleep": 0.06},
        {"value": "fastest"},
        {"value": "middle", "sleep": 0.03},
    ]

    assert mapped(Mapping(), items) == {
        "results": echoes("slowest", "fastest", "middle"),
        "count": 3,
    }


def test_each_item_runs_under_a_key_of_its_own_and_the_steps_lineage() -> None:
    children = Mapping()

    mapped(children, [{"value": "a"}, {"value": "b"}])

    assert sorted(str(call.idempotency_key) for call in children.calls) == [
        child_idempotency_key(STEP, 0),
        child_idempotency_key(STEP, 1),
    ]
    assert {call.lineage for call in children.calls} == {child_lineage(STEP, workflow_id=CHILD_ID)}
    assert sorted(json.dumps(call.input) for call in children.calls) == [
        json.dumps({"item": {"value": "a"}, "index": 0}),
        json.dumps({"item": {"value": "b"}, "index": 1}),
    ]


def test_a_map_outside_a_step_runs_its_children_without_keys() -> None:
    children = Mapping()

    mapped(children, [{"value": "a"}], step=None)

    assert [call.idempotency_key for call in children.calls] == [None]


def test_an_empty_map_invokes_nothing() -> None:
    children = Mapping()

    assert mapped(children, []) == {"results": [], "count": 0}
    assert children.calls == []


@pytest.mark.parametrize("concurrency", [1, 3, 16])
def test_no_more_than_max_concurrency_children_run_at_once(
    concurrency: int,
) -> None:
    children = Mapping()

    mapped(
        children,
        [{"value": index, "sleep": 0.01} for index in range(24)],
        max_concurrency=concurrency,
    )

    assert children.most == concurrency


def test_four_children_run_at_once_unless_the_settings_say_otherwise() -> None:
    children = Mapping()

    mapped(children, [{"value": index, "sleep": 0.01} for index in range(8)])

    assert children.most == 4


def test_a_hundred_items_all_run_and_come_back_in_order() -> None:
    children = Mapping()
    output = mapped(children, [{"value": index} for index in range(100)], max_concurrency=16)

    assert output == {"results": echoes(*range(100)), "count": 100}
    assert len(children.calls) == 100


def test_every_item_runs_and_the_first_failure_is_named_with_how_many_failed() -> None:
    children = Mapping()
    items: list[JsonValue] = [{"value": index, "fail": index in (1, 3)} for index in range(5)]

    assert map_refusal(items, children) == (
        f"Item 1 of 5: child workflow {CHILD_ID} invocation {INVOCATION_ID} failed: "
        "Item 1 broke. (2 of 5 items failed)."
    )
    assert len(children.calls) == 5


def test_an_item_that_outlives_its_timeout_is_cancelled_and_fails_alone() -> None:
    children = Mapping()

    assert map_refusal(
        [{"value": 0, "sleep": 5}, {"value": 1}],
        children,
        child_timeout_seconds=0.05,
    ) == (
        f"Item 0 of 2: child workflow {CHILD_ID} timed out after 0.05 seconds. "
        "(1 of 2 items failed)."
    )
    assert children.cancelled == 1
    assert len(children.calls) == 2


def test_a_map_that_runs_out_of_budget_cancels_the_children_still_running() -> None:
    children = Mapping()

    assert (
        map_refusal(
            [{"value": 0}, {"value": 1, "sleep": 5}, {"value": 2, "sleep": 5}],
            children,
            budget_seconds=0.1,
        )
        == f"Map over child workflow {CHILD_ID} ran out of time after 1 of 3 items finished."
    )
    assert children.cancelled == 2
    assert children.running == 0


def test_a_map_child_beyond_the_depth_limit_fails_its_items() -> None:
    children = Mapping()

    with pytest.raises(ToolExecutionError) as raised:
        mapped(
            children,
            [{"value": 0}, {"value": 1}],
            step=STEP.model_copy(update={"depth": MAX_WORKFLOW_DEPTH}),
        )

    assert str(raised.value) == (
        f"Item 0 of 2: Workflow {CHILD_ID} would run at depth 9, beyond the limit of 8 nested "
        "workflows. (2 of 2 items failed)."
    )
    assert children.calls == []


@pytest.mark.parametrize(
    ("settings", "items", "message"),
    [
        ({"workflow_id": ""}, [], "Map settings must name the child workflow_id."),
        ({"workflow_id": "x"}, [], "Map settings must name the child workflow_id."),
        ({"max_items": 0}, [], "Map settings must set max_items to a positive integer."),
        ({"max_items": True}, [], "Map settings must set max_items to a positive integer."),
        (
            {"max_concurrency": 0},
            [],
            "Map settings must set max_concurrency to an integer from 1 to 16.",
        ),
        (
            {"max_concurrency": 17},
            [],
            "Map settings must set max_concurrency to an integer from 1 to 16.",
        ),
        (
            {"child_timeout_seconds": 0},
            [],
            "Map settings must set child_timeout_seconds to a positive number.",
        ),
        ({"budget_seconds": 0}, [], "Map settings must set budget_seconds to a positive number."),
        (
            {"budget_seconds": 86400},
            [],
            "Map budget of 86400 seconds exceeds the tool's timeout of 86400 seconds less a "
            "60-second margin.",
        ),
        (
            {"max_items": 2},
            [{"value": 0}, {"value": 1}, {"value": 2}],
            "Map of 3 items exceeds its max_items of 2.",
        ),
    ],
    ids=[
        "no-child",
        "child-not-an-id",
        "zero-items",
        "boolean-items",
        "no-concurrency",
        "too-concurrent",
        "no-timeout",
        "no-budget",
        "budget-beyond-timeout",
        "too-many-items",
    ],
)
def test_map_settings_are_checked_before_any_child_runs(
    settings: dict[str, JsonValue],
    items: list[JsonValue],
    message: str,
) -> None:
    children = Mapping()

    assert map_refusal(items, children, **settings) == message
    assert children.calls == []


def test_map_items_must_be_a_list() -> None:
    children = Mapping()

    with pytest.raises(ToolExecutionError) as raised:
        execute(
            children,
            {"settings": {"workflow_id": str(CHILD_ID), "max_items": 2}, "items": "a"},
            entrypoint="map",
            timeout_seconds=86400.0,
        )

    assert str(raised.value) == "Map items must be a list."
