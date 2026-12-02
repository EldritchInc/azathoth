"""Replaying a model's recorded answers while a run executes (ADR 0153).

A runner given a `RunReplay` may give a step that replays one of the
answers its model was given before, read from the evidence of the run that
holds it, instead of asking the model again. With n answers found, at most
the step's slots, it replays one with probability n/(slots+1), each as
likely as the others, and otherwise asks its model.

Whose answers a run may be given depends on whose run it is. A production
run is given only production's answers, so what production does never
depends on a workflow someone configured and tried. A configured run is
given either. Each records its own answers as its own, once it succeeds.
"""

import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from azathoth.context import Context
from azathoth.prompting import ReplayScope, ReplaySettings
from azathoth.sensitivity import Sensitivity
from azathoth.strategies import (
    ReplayableStrategy,
    ReplayOrigin,
    Strategy,
    StrategyMetadata,
    StrategyOutcome,
)
from azathoth.workflows.execution import WorkflowRun, WorkflowStepStatus
from azathoth.workflows.replay_answer_repository import ReplayAnswerRepository
from azathoth.workflows.replay_answers import RecordedAnswer, ReplaySource, recorded_answers
from azathoth.workflows.run_repository import WorkflowRunRepository

Draw = Callable[[int], int]
"""Return a number from 0 to one less than the number given, each as likely."""

SOURCES_READ: Mapping[ReplaySource, frozenset[ReplaySource]] = {
    ReplaySource.PRODUCTION: frozenset({ReplaySource.PRODUCTION}),
    ReplaySource.CONFIGURED: frozenset(ReplaySource),
}
"""Whose answers each kind of run may be given."""


@dataclass(frozen=True)
class RunReplay:
    """Where a runner finds the answers it replays, and records its own.

    `answers` is the index of recorded answers, and `runs` the evidence
    they point at. `source` says whose runs this runner executes, which
    decides whose answers they may be given and what their own are
    recorded as. `draw` chooses, and is random unless a test fixes it.
    """

    answers: ReplayAnswerRepository
    runs: WorkflowRunRepository
    source: ReplaySource
    draw: Draw = secrets.randbelow

    @classmethod
    def production(
        cls,
        *,
        answers: ReplayAnswerRepository,
        runs: WorkflowRunRepository,
    ) -> "RunReplay":
        """Return the replay of production runs: given production's answers alone."""

        return cls(answers=answers, runs=runs, source=ReplaySource.PRODUCTION)

    @classmethod
    def configured(
        cls,
        *,
        answers: ReplayAnswerRepository,
        runs: WorkflowRunRepository,
    ) -> "RunReplay":
        """Return the replay of configured runs: given production's answers and their own."""

        return cls(answers=answers, runs=runs, source=ReplaySource.CONFIGURED)

    @property
    def sources(
        self,
    ) -> frozenset[ReplaySource]:
        """Return whose answers this runner's runs may be given."""

        return SOURCES_READ[self.source]

    def replayed(
        self,
        *,
        strategy: Strategy,
        context: Context,
        settings: ReplaySettings | None,
        step_digest: str | None,
        sensitivity: Sensitivity,
    ) -> StrategyOutcome | None:
        """Return a recorded answer to give the step instead of asking its model, or None.

        None means the step asks its model: it does not replay, or asks no
        model, or what it would ask cannot be rendered, or too few answers
        were found and the draw chose to run fresh, or the chosen answer's
        evidence is gone. Only answers as sensitive as the run, or less,
        are found; in scope `step`, only those its own definition recorded.
        """

        if settings is None or settings.slots == 0 or step_digest is None:
            return None

        if not isinstance(strategy, ReplayableStrategy):
            return None

        #
        # What cannot be rendered is not replayed: the step runs, and
        # fails as it would have.
        #
        try:
            key = strategy.replay_key(context)
        except Exception:
            return None

        if key is None:
            return None

        found = self.answers.answers(
            key,
            sources=self.sources,
            sensitivity=sensitivity,
            most=settings.slots,
            step_digest=step_digest if settings.scope is ReplayScope.STEP else None,
        )

        if not found:
            return None

        chosen = self.draw(settings.slots + 1)

        if chosen >= len(found):
            return None

        return self._evidence(found[chosen])

    def record(
        self,
        run: WorkflowRun,
        digests: Mapping[UUID, str],
    ) -> int:
        """Record a finished run's answers as this runner's; return how many were new.

        A run that failed records nothing.
        """

        return self.answers.record(recorded_answers(run, digests, self.source))

    def _evidence(
        self,
        answer: RecordedAnswer,
    ) -> StrategyOutcome | None:
        """Return the outcome the recorded answer's step had, as given again.

        It costs nothing and takes no tokens, and names where it came from.
        None when the run is no longer kept, or its step no longer holds an
        answer under the key.
        """

        run = self.runs.get(answer.run_id)

        if run is None:
            return None

        step = next((each for each in run.steps if each.step_id == answer.step_id), None)

        if step is None or step.status is not WorkflowStepStatus.EXECUTED:
            return None

        execution = step.execution
        metrics = execution.metrics if execution is not None else None

        if execution is None or metrics is None or metrics.replay_key != answer.key:
            return None

        return StrategyOutcome(
            output=execution.output,
            resources=execution.resources,
            metrics=metrics.model_copy(
                update={
                    "prompt_tokens": None,
                    "completion_tokens": None,
                    "total_tokens": None,
                    "latency_ms": None,
                    "estimated_cost_usd": 0.0,
                    "cost_basis": None,
                    "replayed_from": ReplayOrigin(run_id=answer.run_id, step_id=answer.step_id),
                }
            ),
        )


@dataclass(frozen=True)
class ReplayedStrategy:
    """A step's strategy giving a recorded answer instead of asking its model."""

    strategy: Strategy
    outcome: StrategyOutcome

    @property
    def metadata(
        self,
    ) -> StrategyMetadata:
        """Return the metadata of the strategy whose answer is given."""

        return self.strategy.metadata

    async def run(
        self,
        _context: Context,
    ) -> StrategyOutcome:
        """Return the recorded answer."""

        return self.outcome


__all__ = [
    "SOURCES_READ",
    "Draw",
    "ReplayedStrategy",
    "RunReplay",
]
