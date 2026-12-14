"""Tests for human-readable CLI execution rendering."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from azathoth.cli import render_workflow_run
from azathoth.cli.rendering.costs import (
    CHILD_RUNS_NOTE,
    UNKNOWN_BASIS_NOTE,
    render_cost_line,
    render_step_cost_lines,
)
from azathoth.context import Context
from azathoth.costs import CostBasis
from azathoth.execution import ExecutionResult
from azathoth.strategies import StrategyExecutionMetrics
from azathoth.workflows import (
    WorkflowMetadata,
    WorkflowRun,
    WorkflowStepAttempt,
    WorkflowStepFailure,
    WorkflowStepRun,
    WorkflowStepStatus,
)

WORKFLOW_ID = UUID("11111111-1111-1111-1111-111111111111")

RUN_ID = UUID("22222222-2222-2222-2222-222222222222")

STEP_ID = UUID("33333333-3333-3333-3333-333333333333")

STRATEGY_ID = UUID("44444444-4444-4444-4444-444444444444")

STARTED_AT = datetime(
    2026,
    8,
    23,
    12,
    0,
    0,
    tzinfo=UTC,
)

COMPLETED_AT = datetime(
    2026,
    8,
    23,
    12,
    0,
    1,
    tzinfo=UTC,
)


def workflow_metadata() -> WorkflowMetadata:
    """Create deterministic workflow metadata."""

    return WorkflowMetadata(
        id=WORKFLOW_ID,
        name="rendered workflow",
        description=("Exercise human-readable workflow run rendering."),
        version="1.0.0",
    )


def successful_execution() -> ExecutionResult:
    """Create one successful execution result with complete metrics."""

    context = Context()

    return ExecutionResult(
        strategy_id=STRATEGY_ID,
        strategy_name="rendered strategy",
        strategy_version="1.0.0",
        output={
            "result": "success",
        },
        metrics=StrategyExecutionMetrics(
            provider="openrouter",
            model="example/model",
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
            latency_ms=250,
            estimated_cost_usd=0.001234,
        ),
        initial_context=context,
        final_context=context,
        started_at=STARTED_AT,
        completed_at=COMPLETED_AT,
    )


def successful_run() -> WorkflowRun:
    """Create one deterministic successful workflow run."""

    execution = successful_execution()

    attempt = WorkflowStepAttempt(
        attempt_number=1,
        started_at=STARTED_AT,
        completed_at=COMPLETED_AT,
        execution=execution,
    )

    return WorkflowRun(
        id=RUN_ID,
        workflow=workflow_metadata(),
        steps=(
            WorkflowStepRun(
                step_id=STEP_ID,
                layer_index=0,
                status=WorkflowStepStatus.EXECUTED,
                execution=execution,
                attempts=(attempt,),
            ),
        ),
        initial_context=Context(),
        final_context=Context(),
        started_at=STARTED_AT,
        completed_at=COMPLETED_AT,
    )


def failed_run() -> WorkflowRun:
    """Create one deterministic failed workflow run."""

    attempt = WorkflowStepAttempt(
        attempt_number=1,
        started_at=STARTED_AT,
        completed_at=COMPLETED_AT,
        failure=WorkflowStepFailure(
            exception_type="RuntimeError",
            message="The eldritch machine rejected reality.",
        ),
    )

    return WorkflowRun(
        id=RUN_ID,
        workflow=workflow_metadata(),
        steps=(
            WorkflowStepRun(
                step_id=STEP_ID,
                layer_index=0,
                status=WorkflowStepStatus.FAILED,
                attempts=(attempt,),
            ),
        ),
        initial_context=Context(),
        final_context=Context(),
        started_at=STARTED_AT,
        completed_at=COMPLETED_AT,
    )


def test_workflow_run_rendering_includes_identity_and_status() -> None:
    rendered = render_workflow_run(successful_run())

    assert "Workflow: rendered workflow\n" in rendered
    assert f"Workflow ID: {WORKFLOW_ID}\n" in rendered
    assert f"Run ID: {RUN_ID}\n" in rendered
    assert "Status: succeeded\n" in rendered
    assert "Duration: 1.000s\n" in rendered


def test_workflow_run_rendering_includes_statistics() -> None:
    rendered = render_workflow_run(successful_run())

    assert "Steps: 1\n" in rendered
    assert "Executed: 1\n" in rendered
    assert "Failed: 0\n" in rendered
    assert "Skipped: 0\n" in rendered
    assert "Retries: 0\n" in rendered


def test_workflow_run_rendering_includes_step_execution() -> None:
    rendered = render_workflow_run(successful_run())

    assert "Step 1\n" in rendered
    assert f"ID: {STEP_ID}\n" in rendered
    assert "Status: executed\n" in rendered
    assert "Attempts: 1\n" in rendered
    assert "Strategy: rendered strategy\n" in rendered


def test_workflow_run_rendering_includes_execution_metrics() -> None:
    rendered = render_workflow_run(successful_run())

    assert "Provider: openrouter\n" in rendered
    assert "Model: example/model\n" in rendered
    assert "Prompt Tokens: 10\n" in rendered
    assert "Completion Tokens: 5\n" in rendered
    assert "Total Tokens: 15\n" in rendered
    assert "Latency: 250 ms\n" in rendered
    assert "Billed Cost: $0.001234\n" in rendered
    assert "Estimated Cost:" not in rendered


def test_workflow_run_rendering_uses_json_for_structured_output() -> None:
    rendered = render_workflow_run(successful_run())

    assert 'Output:\n{\n  "result": "success"\n}' in rendered


def test_workflow_run_rendering_omits_absent_metrics() -> None:
    context = Context()

    execution = ExecutionResult(
        strategy_id=STRATEGY_ID,
        strategy_name="no metrics",
        strategy_version="1.0.0",
        output="success",
        initial_context=context,
        final_context=context,
        started_at=STARTED_AT,
        completed_at=COMPLETED_AT,
    )

    attempt = WorkflowStepAttempt(
        attempt_number=1,
        started_at=STARTED_AT,
        completed_at=COMPLETED_AT,
        execution=execution,
    )

    run = WorkflowRun(
        id=RUN_ID,
        workflow=workflow_metadata(),
        steps=(
            WorkflowStepRun(
                step_id=STEP_ID,
                layer_index=0,
                execution=execution,
                attempts=(attempt,),
            ),
        ),
        initial_context=context,
        final_context=context,
        started_at=STARTED_AT,
        completed_at=COMPLETED_AT,
    )

    rendered = render_workflow_run(run)

    assert "Strategy: no metrics\n" in rendered
    assert "Provider:" not in rendered
    assert "Model:" not in rendered
    assert "Total Tokens:" not in rendered
    assert "Cost:" not in rendered

    assert 'Output:\n"success"' in rendered


def test_workflow_run_rendering_includes_failed_step_evidence() -> None:
    rendered = render_workflow_run(failed_run())

    assert "Status: failed\n" in rendered
    assert "Failed: 1\n" in rendered

    assert f"ID: {STEP_ID}\n" in rendered
    assert "Status: failed\n" in rendered
    assert "Attempts: 1\n" in rendered

    assert "Error: RuntimeError: The eldritch machine rejected reality." in rendered


def with_cost(
    run: WorkflowRun,
    provider: str | None,
    cost_usd: float | None,
    basis: CostBasis | None,
) -> WorkflowRun:
    """Return a run whose one step cost this much, known this way."""

    (step,) = run.steps

    assert step.execution is not None
    assert step.execution.metrics is not None

    metrics = step.execution.metrics.model_copy(
        update={"provider": provider, "estimated_cost_usd": cost_usd, "cost_basis": basis}
    )
    execution = step.execution.model_copy(update={"metrics": metrics})
    attempts = tuple(
        attempt.model_copy(update={"execution": execution}) for attempt in step.attempts
    )

    return run.model_copy(
        update={"steps": (step.model_copy(update={"execution": execution, "attempts": attempts}),)}
    )


@pytest.mark.parametrize(
    ("provider", "basis", "line"),
    [
        ("openrouter", "billed", "Billed Cost: $0.163116\n"),
        ("bedrock", "estimated", "Estimated Cost: $0.163116\n"),
        ("openrouter", "estimated", "Estimated Cost: $0.163116\n"),
        ("anthropic", None, "Estimated Cost: $0.163116\n"),
        ("openrouter", None, "Billed Cost: $0.163116\n"),
        (None, None, f"Cost: $0.163116 {UNKNOWN_BASIS_NOTE}\n"),
    ],
    ids=[
        "billed",
        "estimated",
        "estimated-by-a-provider-that-bills",
        "recorded-before-1.5-and-priced",
        "recorded-before-1.5-and-billed",
        "basis-unknown",
    ],
)
def test_a_steps_cost_is_named_by_how_it_is_known(
    provider: str | None,
    basis: CostBasis | None,
    line: str,
) -> None:
    rendered = render_workflow_run(with_cost(successful_run(), provider, 0.163116, basis))

    assert line in rendered
    assert rendered.count("Cost: $") == 1


def test_a_step_with_no_cost_names_none() -> None:
    rendered = render_workflow_run(with_cost(successful_run(), "openrouter", None, None))

    assert "Cost:" not in rendered


def test_a_cost_line_never_calls_one_basis_the_other() -> None:
    assert render_cost_line(0.5, "billed") == "Billed Cost: $0.500000"
    assert render_cost_line(0.5, "estimated") == "Estimated Cost: $0.500000"
    assert render_cost_line(0.5, None) == f"Cost: $0.500000 {UNKNOWN_BASIS_NOTE}"


def with_metrics(
    run: WorkflowRun,
    metrics: StrategyExecutionMetrics,
) -> WorkflowRun:
    """Return a run whose one step measured exactly these metrics."""

    (step,) = run.steps

    assert step.execution is not None

    execution = step.execution.model_copy(update={"metrics": metrics})
    attempts = tuple(
        attempt.model_copy(update={"execution": execution}) for attempt in step.attempts
    )

    return run.model_copy(
        update={"steps": (step.model_copy(update={"execution": execution, "attempts": attempts}),)}
    )


def tool_step(
    run: WorkflowRun,
) -> WorkflowRun:
    """Return a run whose one step is a tool's, measured as a tool strategy measures it."""

    return with_metrics(run, StrategyExecutionMetrics(estimated_cost_usd=0.0))


def child_runs_step(
    run: WorkflowRun,
    cost_usd: float | None,
) -> WorkflowRun:
    """Return a run whose one step is a tool that started child runs costing this much."""

    return with_metrics(run, StrategyExecutionMetrics(estimated_cost_usd=cost_usd))


def test_a_tool_step_names_no_cost() -> None:
    rendered = render_workflow_run(tool_step(successful_run()))

    assert "Cost:" not in rendered
    assert "Cost" not in rendered


def test_a_step_whose_child_runs_cost_something_names_what_they_cost_together() -> None:
    rendered = render_workflow_run(child_runs_step(successful_run(), 0.163116))

    assert f"Child Runs Cost: $0.163116 {CHILD_RUNS_NOTE}\n" in rendered
    assert "Billed Cost:" not in rendered
    assert "Estimated Cost:" not in rendered


def test_a_step_whose_child_runs_cost_is_unknown_names_none() -> None:
    rendered = render_workflow_run(child_runs_step(successful_run(), None))

    assert "Cost" not in rendered


def test_a_model_called_with_no_provider_named_still_says_its_basis_is_unrecorded() -> None:
    rendered = render_workflow_run(with_cost(successful_run(), None, 0.0, None))

    assert f"Cost: $0.000000 {UNKNOWN_BASIS_NOTE}\n" in rendered


@pytest.mark.parametrize(
    ("provider", "model", "cost", "basis", "lines"),
    [
        ("openrouter", "m", 0.5, "billed", ["Billed Cost: $0.500000"]),
        ("bedrock", "m", 0.5, "estimated", ["Estimated Cost: $0.500000"]),
        ("openrouter", "m", 0.0, "billed", ["Billed Cost: $0.000000"]),
        (None, "m", 0.5, None, [f"Cost: $0.500000 {UNKNOWN_BASIS_NOTE}"]),
        ("openrouter", None, 0.5, "billed", ["Billed Cost: $0.500000"]),
        (None, None, 0.0, None, []),
        (None, None, 0.5, None, [f"Child Runs Cost: $0.500000 {CHILD_RUNS_NOTE}"]),
        (None, None, None, None, []),
        ("openrouter", "m", None, None, []),
    ],
    ids=[
        "billed",
        "estimated",
        "a-model-call-billed-nothing",
        "a-model-with-no-provider",
        "a-provider-with-no-model",
        "a-tool",
        "a-tool-that-started-child-runs",
        "a-tool-whose-child-runs-cost-is-unknown",
        "a-model-call-with-no-cost",
    ],
)
def test_a_steps_cost_lines_name_what_azathoth_knows_it_cost(
    provider: str | None,
    model: str | None,
    cost: float | None,
    basis: CostBasis | None,
    lines: list[str],
) -> None:
    assert render_step_cost_lines(provider, model, cost, basis) == lines
