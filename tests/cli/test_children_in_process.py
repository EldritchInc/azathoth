"""Tests that a child workflow runs in its parent's process (ADR 0159).

The child is a real deployed workflow in a real database, invoked by a tool
step on the `workflow` runtime, exactly as `azathoth workflow invoke` would
have invoked it in a process of its own.
"""

import asyncio
import json
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.cli import bootstrap as cli_bootstrap
from azathoth.cli import main
from azathoth.cli.children import environment_child_workflows
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.context import (
    LineageRun,
    LineageStep,
    StepLineage,
    child_lineage,
    lineage_of,
    run_caller,
    running_step,
)
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import LanguageModelRegistry, ModelCatalog
from azathoth.standard import standard_tool_documents
from azathoth.tools import (
    LINEAGE_ENVIRONMENT_VARIABLE,
    PROCESS_TOOL_RUNTIME,
    WORKFLOW_TOOL_RUNTIME,
    ChildWorkflowError,
    ToolImplementation,
    WorkflowToolExecutor,
    child_idempotency_key,
    decode_tool_document,
)
from tests.examples.test_redundant_word_count_examples import PYTHON_TOOL_DOCUMENT
from tests.examples.test_run_workflow_examples import lineage_at_depth
from tests.examples.test_word_count_benchmark_examples import (
    DASHED_TEXT,
    configure_walkthrough,
    run_cli,
)

RUN_CHILD_TOOL_ID = UUID("c1590000-0000-4000-8000-000000000101")

RUN_CHILD_IMPLEMENTATION_ID = UUID("c1590000-0000-4000-8000-000000000111")

SLOW_TOOL_ID = UUID("c1590000-0000-4000-8000-000000000102")

CHILD_ID = UUID("c1590000-0000-4000-8000-000000000201")

SLOW_CHILD_ID = UUID("c1590000-0000-4000-8000-000000000202")

PARENT_ID = UUID("c1590000-0000-4000-8000-000000000203")

PARENT_STEP_ID = UUID("c1590000-0000-4000-8000-000000000231")

ROOT = LineageRun(
    workflow_id=UUID("c1590000-0000-4000-8000-000000000301"),
    run_id=UUID("c1590000-0000-4000-8000-000000000302"),
)


def step_of(
    root: LineageRun = ROOT,
    *,
    attempt: int = 1,
) -> StepLineage:
    """Return the lineage of one attempt of a step of a root run."""

    return StepLineage(
        step=LineageStep(
            workflow_id=root.workflow_id,
            run_id=root.run_id,
            step_id=UUID("c1590000-0000-4000-8000-000000000303"),
            attempt=attempt,
        ),
        depth=0,
        root=root,
    )


RETRY = {
    "max_attempts": 1,
    "initial_delay_seconds": 0.0,
    "backoff_multiplier": 1.0,
    "maximum_delay_seconds": None,
}


def tool_step(
    step_id: str,
    name: str,
    runtime: str,
    *,
    input_name: str,
    output: str,
    path: str,
) -> dict[str, Any]:
    """Return one tool step bound to the workflow's input."""

    return {
        "id": step_id,
        "specification": {"requirement": {"name": name, "version": "1.0.0", "runtime": runtime}},
        "depends_on": [],
        "inputs": [
            {
                "name": input_name,
                "source": {"event_type": "workflow.input.received", "field_name": "input"},
            }
        ],
        "outputs": [{"name": output, "path": [path]}],
        "conditions": [],
        "retry_policy": RETRY,
        "failure_policy": "fail_workflow",
    }


def workflow(
    identifier: UUID,
    step: dict[str, Any],
    result: str,
) -> dict[str, Any]:
    """Return a one-step workflow document."""

    return {
        "metadata": {
            "id": str(identifier),
            "name": f"workflow {identifier}",
            "description": "A workflow of one step.",
            "version": "1.0.0",
        },
        "steps": [step],
        "result": {"name": result},
    }


def tool(
    identifier: UUID,
    name: str,
    implementation: dict[str, Any],
) -> dict[str, Any]:
    """Return a tool document with one implementation."""

    return {
        "definition": {
            "id": str(identifier),
            "name": name,
            "description": f"The {name} tool.",
            "version": "1.0.0",
            "input_schema": {"json_schema": {"type": "object"}},
            "output_schema": {"json_schema": {"type": "object"}},
        },
        "implementations": [
            {"tool_id": str(identifier), "tool_version": "1.0.0", **implementation}
        ],
        "test_cases": [],
    }


RUN_CHILD_TOOL = tool(
    RUN_CHILD_TOOL_ID,
    "run_child",
    {
        "id": str(RUN_CHILD_IMPLEMENTATION_ID),
        "version": "1.0.0",
        "runtime": WORKFLOW_TOOL_RUNTIME,
        "entrypoint": "run",
        "timeout_seconds": 60.0,
    },
)

SLOW_TOOL = tool(
    SLOW_TOOL_ID,
    "slow",
    {
        "id": "c1590000-0000-4000-8000-000000000112",
        "runtime": "process",
        "source": "import time\ntime.sleep(30)\nprint('{}')\n",
        "command": ["python"],
    },
)

CHILD = workflow(
    CHILD_ID,
    tool_step(
        "c1590000-0000-4000-8000-000000000211",
        "word_count",
        "python",
        input_name="text",
        output="count",
        path="count",
    ),
    "count",
)

SLOW_CHILD = workflow(
    SLOW_CHILD_ID,
    tool_step(
        "c1590000-0000-4000-8000-000000000212",
        "slow",
        "process",
        input_name="text",
        output="done",
        path="done",
    ),
    "done",
)

PARENT = workflow(
    PARENT_ID,
    tool_step(
        str(PARENT_STEP_ID),
        "run_child",
        WORKFLOW_TOOL_RUNTIME,
        input_name="call",
        output="count",
        path="result",
    ),
    "count",
)


def write(
    directory: Path,
    name: str,
    document: dict[str, Any],
) -> str:
    """Write a document to a file of its own, returning its path."""

    path = directory / name
    path.write_text(json.dumps(document), encoding="utf-8")

    return str(path)


@pytest.fixture
def database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> Path:
    """Import the child, the parent and their tools into an isolated database."""

    found = configure_walkthrough(monkeypatch, tmp_path)

    monkeypatch.delenv(LINEAGE_ENVIRONMENT_VARIABLE, raising=False)

    run_cli(capsys, "tool", "import", str(PYTHON_TOOL_DOCUMENT))
    run_cli(capsys, "tool", "import", write(tmp_path, "run-child.json", RUN_CHILD_TOOL))
    run_cli(capsys, "tool", "import", write(tmp_path, "slow.json", SLOW_TOOL))
    run_cli(capsys, "workflow", "import", write(tmp_path, "child.json", CHILD))
    run_cli(capsys, "workflow", "import", write(tmp_path, "slow-child.json", SLOW_CHILD))
    run_cli(capsys, "workflow", "import", write(tmp_path, "parent.json", PARENT))

    return found


def run_parent(
    capsys: pytest.CaptureFixture[str],
    child_input: JsonValue = DASHED_TEXT,
    workflow_id: UUID = CHILD_ID,
) -> tuple[int, str, str]:
    """Run the parent for its result, returning status, stdout and stderr."""

    status = main(
        (
            "workflow",
            "run",
            str(PARENT_ID),
            "--input",
            json.dumps({"workflow_id": str(workflow_id), "input": child_input}),
            "--output",
            "result",
        )
    )
    captured = capsys.readouterr()

    return status, str(captured.out), str(captured.err)


def no_process(
    *arguments: object,
    **keywords: object,
) -> object:
    """Fail any attempt to start a process."""

    raise AssertionError("A child workflow in process started a process.")


def run_child_implementation() -> ToolImplementation:
    """Return the `workflow` implementation the parent's tool step runs."""

    return decode_tool_document(json.dumps(RUN_CHILD_TOOL)).implementations[0]


def invoke(
    step: StepLineage | None,
    workflow_id: UUID = CHILD_ID,
    *,
    timeout_seconds: float | None = 60.0,
) -> dict[str, JsonValue]:
    """Invoke a child as a step's `run_child` tool does, in this process."""

    implementation = run_child_implementation().model_copy(
        update={"timeout_seconds": timeout_seconds}
    )
    inputs: dict[str, JsonValue] = {"call": {"workflow_id": str(workflow_id), "input": DASHED_TEXT}}

    async def run() -> dict[str, JsonValue]:
        executor = WorkflowToolExecutor()

        if step is None:
            return await executor.execute(implementation, inputs)

        with running_step(step):
            return await executor.execute(implementation, inputs)

    return asyncio.run(run())


def test_a_child_runs_in_its_parents_process_as_workflow_invoke_would_run_it(
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(CHILD_ID))

    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_process)
    monkeypatch.setattr(subprocess, "Popen", no_process)

    assert run_parent(capsys) == (0, "7\n", "")

    stores = open_repositories(database)
    (parent,) = stores.runs.runs_for_workflow(PARENT_ID)
    (invocation,) = stores.invocations.invocations_for_workflow(CHILD_ID)
    step = StepLineage(
        step=LineageStep(
            workflow_id=PARENT_ID,
            run_id=parent.id,
            step_id=PARENT_STEP_ID,
            attempt=1,
        ),
        depth=0,
        root=LineageRun(workflow_id=PARENT_ID, run_id=parent.id),
        caller=run_caller(parent.initial_context),
    )

    assert step.caller is not None
    assert run_caller(invocation.initial_context) is None
    assert lineage_of(invocation.initial_context) == child_lineage(step, workflow_id=CHILD_ID)
    assert invocation.idempotency is not None
    assert invocation.idempotency.key == child_idempotency_key(step)
    assert stores.invocations.result(invocation.id) is not None

    (child,) = stores.run_children.children_of(parent.id)

    assert (child.child_workflow_id, child.child_invocation_id) == (CHILD_ID, invocation.id)
    assert (child.parent_step_id, child.parent_attempt, child.depth) == (PARENT_STEP_ID, 1, 1)


def test_a_child_reaches_the_providers_its_parent_does_with_nothing_granted(
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(CHILD_ID))

    seen: list[Mapping[str, str]] = []

    def language_models(
        *,
        configuration: CliRuntimeConfiguration,
        models: ModelCatalog,
    ) -> LanguageModelRegistry:
        seen.append(configuration.provider_environment())

        return LanguageModelRegistry()

    monkeypatch.setattr(cli_bootstrap, "_load_language_models", language_models)
    monkeypatch.setenv("MISTRAL_API_KEY", "parent-mistral-key")

    assert run_child_implementation().environment == ()
    assert run_parent(capsys) == (0, "7\n", "")
    assert len(seen) == 2
    assert all(environment.get("MISTRAL_API_KEY") == "parent-mistral-key" for environment in seen)


def test_a_repeated_key_replays_the_child_it_already_ran(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(CHILD_ID))

    first = invoke(step_of())
    again = invoke(step_of())

    stores = open_repositories(database)

    assert first == again == {"result": 7}
    assert len(stores.invocations.invocations_for_workflow(CHILD_ID)) == 1
    assert len(stores.runs.runs_for_workflow(CHILD_ID)) == 1


def test_another_attempt_of_the_step_runs_a_child_of_its_own(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(CHILD_ID))

    invoke(step_of(attempt=1))
    invoke(step_of(attempt=2))

    assert len(open_repositories(database).invocations.invocations_for_workflow(CHILD_ID)) == 2


def test_a_child_started_outside_a_step_is_invoked_without_a_key(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(CHILD_ID))

    assert invoke(None) == {"result": 7}

    (invocation,) = open_repositories(database).invocations.invocations_for_workflow(CHILD_ID)

    assert invocation.idempotency is None
    assert lineage_of(invocation.initial_context) is None


def test_the_children_of_one_root_ask_the_providers_once(
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(CHILD_ID))

    asked: list[str] = []

    def current_models(
        configuration: CliRuntimeConfiguration,
    ) -> ModelCatalog:
        asked.append("models")

        return ModelCatalog()

    monkeypatch.setattr(cli_bootstrap, "_load_current_models", current_models)

    invoke(step_of(attempt=1))
    invoke(step_of(attempt=2))

    assert asked == ["models"]

    other = LineageRun(
        workflow_id=ROOT.workflow_id,
        run_id=UUID("c1590000-0000-4000-8000-000000000399"),
    )
    invoke(step_of(other))

    assert asked == ["models", "models"]

    invoke(None)

    assert asked == ["models", "models", "models"]


def test_a_child_past_its_timeout_is_cancelled_and_named(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(SLOW_CHILD_ID))

    with pytest.raises(ChildWorkflowError) as raised:
        invoke(step_of(), SLOW_CHILD_ID, timeout_seconds=3.0)

    stores = open_repositories(database)
    recorded = stores.invocations.invocations_for_workflow(SLOW_CHILD_ID)
    named = environment_child_workflows().invocation_id(child_idempotency_key(step_of()))

    #
    # A child records its invocation once its runtime is composed. On a
    # slow machine the timeout can pass first, and then there is none to
    # name.
    #
    if not recorded:
        assert str(raised.value) == (f"Child workflow {SLOW_CHILD_ID} timed out after 3 seconds.")
        assert named is None

        return

    (invocation,) = recorded

    assert str(raised.value) == (
        f"Child workflow {SLOW_CHILD_ID} invocation {invocation.id} timed out after 3 seconds."
    )
    assert stores.invocations.result(invocation.id) is None
    assert named == invocation.id


def test_an_undeployed_child_fails_the_parent_naming_its_invocation(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, output, errors = run_parent(capsys)

    (invocation,) = open_repositories(database).invocations.invocations_for_workflow(CHILD_ID)

    assert (status, output) == (1, "")
    assert (
        f"Child workflow {CHILD_ID} invocation {invocation.id} failed: "
        "The requested workflow is not deployed to production."
    ) in errors


def test_a_child_beyond_the_depth_limit_is_refused_by_the_engine(
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(CHILD_ID))

    #
    # The parent runs at depth 8, so its child would run at depth 9.
    #
    monkeypatch.setenv(LINEAGE_ENVIRONMENT_VARIABLE, lineage_at_depth(7))

    status, output, errors = run_parent(capsys)

    assert (status, output) == (1, "")
    assert (
        f"Workflow {CHILD_ID} would run at depth 9, beyond the limit of 8 nested workflows."
    ) in errors
    assert open_repositories(database).invocations.invocations_for_workflow(CHILD_ID) == ()


def test_a_grandchild_runs_in_the_same_process_one_level_deeper(
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(CHILD_ID))
    run_cli(capsys, "workflow", "promote", str(PARENT_ID))

    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_process)
    monkeypatch.setattr(subprocess, "Popen", no_process)

    status, output, errors = run_parent(
        capsys,
        {"workflow_id": str(CHILD_ID), "input": DASHED_TEXT},
        workflow_id=PARENT_ID,
    )

    assert (status, output, errors) == (0, "7\n", "")

    (grandchild,) = open_repositories(database).invocations.invocations_for_workflow(CHILD_ID)
    lineage = lineage_of(grandchild.initial_context)

    assert lineage is not None
    assert lineage.depth == 2


# The standard composition tools


def standard_parent(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    runtime: str | None,
) -> None:
    """Import a parent whose step runs the standard `run_workflow`, naming a runtime or none."""

    step = tool_step(
        str(PARENT_STEP_ID),
        "run_workflow",
        PROCESS_TOOL_RUNTIME,
        input_name="call",
        output="count",
        path="result",
    )
    step["specification"]["requirement"]["runtime"] = runtime

    run_cli(capsys, "tool", "install-standard")
    run_cli(
        capsys,
        "workflow",
        "import",
        write(tmp_path, "standard-parent.json", workflow(PARENT_ID, step, "count")),
    )


def test_a_step_naming_no_runtime_runs_the_standard_tools_child_in_process(
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(CHILD_ID))
    standard_parent(tmp_path, capsys, None)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_process)
    monkeypatch.setattr(subprocess, "Popen", no_process)

    assert run_parent(capsys) == (0, "7\n", "")

    (parent,) = open_repositories(database).runs.runs_for_workflow(PARENT_ID)
    (tool,) = parent.steps[0].execution.resources if parent.steps[0].execution else ()

    assert tool.attributes["runtime"] == WORKFLOW_TOOL_RUNTIME


def test_a_step_naming_the_process_runtime_runs_its_child_in_a_process(
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(CHILD_ID))
    standard_parent(tmp_path, capsys, PROCESS_TOOL_RUNTIME)

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    started: list[object] = []
    start = asyncio.create_subprocess_exec

    async def counted(
        *arguments: Any,
        **keywords: Any,
    ) -> asyncio.subprocess.Process:
        started.append(arguments[0])

        return await start(*arguments, **keywords)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", counted)

    assert run_parent(capsys) == (0, "7\n", "")
    assert len(started) == 1


ITEM_COUNT_TOOL_ID = UUID("c1590000-0000-4000-8000-000000000103")

ITEM_CHILD_ID = UUID("c1590000-0000-4000-8000-000000000204")

MAPPER_ID = UUID("c1590000-0000-4000-8000-000000000205")

MAP_STEP_ID = UUID("c1590000-0000-4000-8000-000000000251")

ITEM_COUNT_TOOL = tool(
    ITEM_COUNT_TOOL_ID,
    "count_item_words",
    {
        "id": "c1590000-0000-4000-8000-000000000113",
        "runtime": "python",
        "source": (
            "def run(request):\n"
            "    return {'count': len(request['item'].split()), 'index': request['index']}\n"
        ),
    },
)

ITEM_CHILD = workflow(
    ITEM_CHILD_ID,
    tool_step(
        "c1590000-0000-4000-8000-000000000214",
        "count_item_words",
        "python",
        input_name="request",
        output="count",
        path="count",
    ),
    "count",
)


def mapper() -> dict[str, Any]:
    """Return a workflow whose one step maps the item child over its input, naming no runtime."""

    step = tool_step(
        str(MAP_STEP_ID),
        "map_workflow",
        PROCESS_TOOL_RUNTIME,
        input_name="items",
        output="results",
        path="results",
    )
    step["specification"]["requirement"]["runtime"] = None
    step["inputs"].insert(
        0,
        {
            "name": "settings",
            "source": {
                "value": {
                    "workflow_id": str(ITEM_CHILD_ID),
                    "max_items": 100,
                    "max_concurrency": 16,
                }
            },
        },
    )

    return workflow(MAPPER_ID, step, "results")


def test_a_map_over_a_hundred_items_starts_no_process(
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "tool", "install-standard")
    run_cli(capsys, "tool", "import", write(tmp_path, "count-item.json", ITEM_COUNT_TOOL))
    run_cli(capsys, "workflow", "import", write(tmp_path, "item-child.json", ITEM_CHILD))
    run_cli(capsys, "workflow", "import", write(tmp_path, "mapper.json", mapper()))
    run_cli(capsys, "workflow", "promote", str(ITEM_CHILD_ID))

    monkeypatch.setattr(asyncio, "create_subprocess_exec", no_process)
    monkeypatch.setattr(subprocess, "Popen", no_process)

    items = [" ".join(["word"] * (index % 7 + 1)) for index in range(100)]
    status = main(
        ("workflow", "run", str(MAPPER_ID), "--input", json.dumps(items), "--output", "result")
    )
    captured = capsys.readouterr()

    assert (status, captured.err) == (0, "")
    assert json.loads(captured.out) == [{"result": index % 7 + 1} for index in range(100)]

    stores = open_repositories(database)
    (parent,) = stores.runs.runs_for_workflow(MAPPER_ID)
    keys = {
        invocation.idempotency.key
        for invocation in stores.invocations.invocations_for_workflow(ITEM_CHILD_ID)
        if invocation.idempotency is not None
    }

    assert keys == {f"azathoth:{parent.id}:{MAP_STEP_ID}:1:{index}" for index in range(100)}
    assert len(stores.run_children.children_of(parent.id)) == 100


# Tracing


def test_a_child_in_process_is_traced_under_the_step_that_started_it(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pytest.importorskip("opentelemetry.sdk")

    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from azathoth.telemetry import use_telemetry
    from azathoth.telemetry.sdk import sdk_telemetry

    run_cli(capsys, "workflow", "promote", str(CHILD_ID))

    exporter = InMemorySpanExporter()
    telemetry = sdk_telemetry({}, processor=SimpleSpanProcessor(exporter))
    previous = use_telemetry(telemetry)

    try:
        run = telemetry.start_span("azathoth.run")
        step = telemetry.start_span("azathoth.step", parent=run)
        token = telemetry.activate(step)

        try:
            invoke(step_of())
        finally:
            telemetry.deactivate(token)

        step.end()
        run.end()
    finally:
        use_telemetry(previous)
        telemetry.shutdown()

    spans = exporter.get_finished_spans()
    (root,) = (span for span in spans if span.parent is None)
    (parent_step,) = (
        span
        for span in spans
        if span.name == "azathoth.step"
        and span.parent is not None
        and span.parent.span_id == root.context.span_id
    )
    (invocation,) = (span for span in spans if span.name == "azathoth.invocation")

    assert root.name == "azathoth.run"
    assert invocation.parent is not None
    assert invocation.parent.span_id == parent_step.context.span_id
    assert {span.context.trace_id for span in spans} == {root.context.trace_id}
    assert any(span.name == "azathoth.run" and span is not root for span in spans), (
        "the child's own run is traced too"
    )


# Documentation

PROJECT_ROOT = Path(__file__).parents[2]

ADR = PROJECT_ROOT / "docs" / "adrs" / "0159-run-child-workflows-in-their-parents-process.md"


def refusal_of(
    **fields: object,
) -> str:
    """Return the refusal of a tool implementation with these fields."""

    try:
        ToolImplementation.model_validate(
            {"tool_id": RUN_CHILD_TOOL_ID, "tool_version": "1.0.0", **fields}
        )
    except ValueError as error:
        message = str(error).splitlines()[1].strip()

        return message.removeprefix("Value error, ").split(" [type=")[0]

    raise AssertionError("The implementation was not refused.")


def test_the_adr_and_the_changelog_quote_the_refusals_that_changed() -> None:
    refusals = (
        refusal_of(runtime="python", source="def run():\n    return {}\n", timeout_seconds=5.0),
        refusal_of(runtime="python"),
    )
    adr = " ".join(ADR.read_text(encoding="utf-8").split())
    changelog = " ".join((PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split())

    assert refusals == (
        "Only process, MCP and workflow tool implementations may declare a timeout.",
        "Tool implementations other than MCP and workflow ones must declare a source.",
    )

    for refusal in refusals:
        assert f'"{refusal}"' in adr, refusal
        assert f'"{refusal}"' in changelog, refusal


def test_the_standard_readme_lists_each_composition_tools_implementations() -> None:
    readme = (PROJECT_ROOT / "src" / "azathoth" / "standard" / "README.md").read_text(
        encoding="utf-8"
    )

    for document in standard_tool_documents():
        if document.definition.name not in ("run_workflow", "loop_workflow", "map_workflow"):
            continue

        for implementation in document.implementations:
            row = (
                rf"^\| `{document.definition.name}` +\| `{implementation.runtime}` +"
                rf"\| {re.escape(implementation.version)} +\|"
            )

            assert re.search(row, readme, re.MULTILINE), (
                document.definition.name,
                implementation.runtime,
            )
