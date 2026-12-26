"""Tests that a replay report counts a step running a replayable tool (ADR 0177).

A tool step's outputs are counted as a model step's answers are: run or
replayed, and how often the tool agreed with itself. A tool costs nothing,
so a replayed output saves the time its source took.
"""

from uuid import UUID

from azathoth.api.models import ReplayReport
from azathoth.api.replays import replay_report
from azathoth.api.running import replay_totals
from azathoth.workflows import WorkflowRun
from tests.workflows.test_replaying import Replays
from tests.workflows.test_tool_replaying import (
    TOOL_STEP_ID,
    WORKFLOW_ID,
    Counting,
    candidate,
    run_of,
)


def reported(
    replays: Replays,
    runs: list[WorkflowRun],
) -> ReplayReport:
    """Return the report of the runs, all configured, reading sources from the replays."""

    return replay_report(
        WORKFLOW_ID,
        runs,
        sources={},
        specification=None,
        kept=replays.runs.get,
    )


def duration(
    run: WorkflowRun,
    step_id: UUID = TOOL_STEP_ID,
) -> float:
    """Return how long a run's step took."""

    step = next(step for step in run.steps if step.step_id == step_id)

    assert step.execution is not None

    return (step.execution.completed_at - step.execution.started_at).total_seconds()


def test_a_tool_steps_runs_and_replays_are_counted_and_its_saved_time_is_its_sources() -> None:
    replays = Replays()
    executor = Counting()
    first = run_of(replays, candidate(executor))
    runs = [first, run_of(replays, candidate(executor)), run_of(replays, candidate(executor))]

    report = reported(replays, runs)
    (counted,) = report.steps

    assert counted.step_id == TOOL_STEP_ID
    assert counted.kind == "tool"
    assert (counted.asked, counted.replayed) == (1, 2)
    assert (counted.spent_usd, counted.saved_usd, counted.unpriced_replayed) == (0.0, 0.0, 0)
    assert counted.saved_seconds == 2 * max(duration(first), 0.0)
    assert report.saved_seconds == counted.saved_seconds


def test_a_tool_that_gave_the_same_inputs_the_same_output_agrees_with_itself() -> None:
    replays = Replays()
    executor = Counting()
    runs = [
        run_of(replays, candidate(executor, replay=None)),
        run_of(replays, candidate(executor, replay=None)),
    ]

    (counted,) = reported(replays, runs).steps

    assert (counted.asked, counted.replayed) == (2, 0)
    assert (counted.compared, counted.agreeing) == (2, 2)


def test_a_workflows_totals_count_its_tool_steps_apart() -> None:
    replays = Replays()
    executor = Counting()
    runs = [run_of(replays, candidate(executor)), run_of(replays, candidate(executor))]

    totals = replay_totals(reported(replays, runs), name="counts")

    assert (totals.steps, totals.tool_steps) == (0, 1)
    assert (totals.asked, totals.replayed) == (1, 1)
    assert totals.saved_seconds >= 0.0
