"""Tests for the workflow runtime: child workflows invoked in their parent's process (ADR 0159)."""

import asyncio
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
    ChildWorkflowRunningError,
    ChildWorkflows,
    ToolExecutionError,
    ToolImplementation,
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
    assert supported_tool_runtimes() == ("mcp", "process", "python", "workflow")
    assert isinstance(default_tool_executors()[WORKFLOW_TOOL_RUNTIME], WorkflowToolExecutor)


def test_a_workflow_implementation_runs_an_operation_and_no_source() -> None:
    found = implementation(timeout_seconds=60.0)

    assert WORKFLOW_OPERATIONS == ("run",)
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
            "Workflow tool implementation entrypoint 'fork' names no operation; operations: run.",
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
    running = ChildWorkflowRunningError("still running", invocation_id=INVOCATION_ID)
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
    running = ChildWorkflowRunningError("still running", invocation_id=INVOCATION_ID)

    with pytest.raises(ChildWorkflowError, match="timed out after 0.05 seconds"):
        execute(Children(running), step=STEP, timeout_seconds=0.05)


def test_a_failed_child_fails_the_tool_with_its_own_message() -> None:
    failed = ChildWorkflowError(f"Child workflow {CHILD_ID} invocation {INVOCATION_ID} failed: x")

    with pytest.raises(ChildWorkflowError) as raised:
        execute(Children(failed), step=STEP)

    assert raised.value is failed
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
