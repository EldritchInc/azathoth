"""How a workflow's steps were answered: asked of their models, or replayed (ADR 0153).

The report reads kept runs. A step that asked a model names its answer's
replay key; one replayed names where its answer came from, whose cost is
what replaying it saved. Answers are compared by the digest of their JSON
under their key, so the report says how often a model agreed with itself
without ever holding an answer. A step running a replayable tool is counted
the same way (ADR 0177): its tool costs nothing, so what replaying it saved
is the time its source took.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from uuid import UUID

from azathoth.api.models import ReplayedStep, ReplayReport, RunSource
from azathoth.execution import ExecutionResult
from azathoth.revisions.digest import json_digest
from azathoth.strategies import StrategyExecutionMetrics
from azathoth.workflows import (
    ToolStepSpecification,
    WorkflowRun,
    WorkflowSpecification,
    WorkflowStepSpecification,
    WorkflowStepStatus,
)

READ_SOURCES: frozenset[RunSource] = frozenset({"configured", "production"})
"""The runs a report reads: those that replay, not benchmarks' or experiments'."""


@dataclass
class _Tally:
    """What one step's answers came to, as they are read."""

    asked: int = 0
    replayed: int = 0
    spent_usd: float = 0.0
    unpriced_asked: int = 0
    saved_usd: float = 0.0
    unpriced_replayed: int = 0
    saved_seconds: float = 0.0
    tool: bool = False
    answers: defaultdict[str, Counter[str]] = field(
        default_factory=lambda: defaultdict(Counter),
    )


def replay_report(
    workflow_id: UUID,
    runs: Iterable[WorkflowRun],
    *,
    sources: Mapping[UUID, RunSource],
    specification: WorkflowSpecification | None,
    kept: Callable[[UUID], WorkflowRun | None],
) -> ReplayReport:
    """Return how a workflow's steps that ask a model or run a tool were answered across its runs.

    `sources` says what made each run, `configured` when it names none;
    only configured and production runs are read. `specification` is the
    workflow's latest, which orders the steps and says how each replays.
    `kept` returns a kept run by ID, to read what a replayed answer's
    source cost.
    """

    read = [run for run in runs if sources.get(run.id, "configured") in READ_SOURCES]
    tallies: dict[UUID, _Tally] = {}
    sources_kept: dict[UUID, WorkflowRun | None] = {}

    def source_of(metrics: StrategyExecutionMetrics) -> ExecutionResult | None:
        origin = metrics.replayed_from

        if origin is None:
            return None

        if origin.run_id not in sources_kept:
            sources_kept[origin.run_id] = kept(origin.run_id)

        run = sources_kept[origin.run_id]
        step = (
            None
            if run is None
            else next((each for each in run.steps if each.step_id == origin.step_id), None)
        )

        return None if step is None else step.execution

    for run in sorted(read, key=lambda each: each.started_at):
        for step in run.steps:
            execution = step.execution
            metrics = None if execution is None else execution.metrics

            if (
                step.status is not WorkflowStepStatus.EXECUTED
                or execution is None
                or metrics is None
                or metrics.replay_key is None
            ):
                continue

            tally = tallies.setdefault(step.step_id, _Tally())
            tally.tool = tally.tool or (metrics.model is None and metrics.provider is None)

            if metrics.replayed_from is not None:
                tally.replayed += 1
                source = source_of(metrics)
                saved = (
                    None
                    if source is None or source.metrics is None
                    else source.metrics.estimated_cost_usd
                )

                if saved is None:
                    tally.unpriced_replayed += 1
                else:
                    tally.saved_usd += saved

                if source is not None:
                    tally.saved_seconds += max(
                        (source.completed_at - source.started_at).total_seconds(), 0.0
                    )

                continue

            tally.asked += 1
            tally.answers[metrics.replay_key][json_digest(execution.output)] += 1

            if metrics.estimated_cost_usd is None:
                tally.unpriced_asked += 1
            else:
                tally.spent_usd += metrics.estimated_cost_usd

    declared = {} if specification is None else {step.id: step for step in specification.steps}
    order = [step_id for step_id in declared if step_id in tallies]
    order += [step_id for step_id in tallies if step_id not in declared]
    steps = tuple(_step(step_id, tallies[step_id], declared.get(step_id)) for step_id in order)

    return ReplayReport(
        workflow_id=workflow_id,
        configured_runs=sum(1 for run in read if sources.get(run.id, "configured") == "configured"),
        production_runs=sum(1 for run in read if sources.get(run.id) == "production"),
        steps=steps,
        spent_usd=sum(step.spent_usd for step in steps),
        saved_usd=sum(step.saved_usd for step in steps),
        saved_seconds=sum(step.saved_seconds for step in steps),
    )


def _step(
    step_id: UUID,
    tally: _Tally,
    declared: WorkflowStepSpecification | None,
) -> ReplayedStep:
    """Return one step's line of the report."""

    replay = None if declared is None else declared.replay
    groups = [counts for counts in tally.answers.values() if counts.total() > 1]
    tool = (
        isinstance(declared.specification, ToolStepSpecification)
        if declared is not None
        else tally.tool
    )

    return ReplayedStep(
        step_id=step_id,
        kind="tool" if tool else "model",
        replay_slots=None if replay is None else replay.slots,
        replay_scope=None if replay is None else replay.scope.value,
        asked=tally.asked,
        replayed=tally.replayed,
        spent_usd=tally.spent_usd,
        unpriced_asked=tally.unpriced_asked,
        saved_usd=tally.saved_usd,
        unpriced_replayed=tally.unpriced_replayed,
        compared=sum(counts.total() for counts in groups),
        agreeing=sum(max(counts.values()) for counts in groups),
        saved_seconds=tally.saved_seconds,
    )


__all__ = [
    "READ_SOURCES",
    "replay_report",
]
