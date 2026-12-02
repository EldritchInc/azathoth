"""The answers a model gave, recorded by the key they are replayed under (ADR 0153).

A recorded answer is not the answer itself: it says where the answer is,
the run and step whose evidence holds it, so an answer is never kept twice,
and a run's answers go where its evidence goes. It also says what a run
replaying it may be: whose runs recorded it, production's or a configured
workflow's, and how sensitive the run that recorded it was.
"""

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from azathoth.context import context_sensitivity
from azathoth.revisions.digest import CONTENT_DIGEST_PATTERN
from azathoth.sensitivity import Sensitivity
from azathoth.workflows.execution import WorkflowRun, WorkflowStepStatus
from azathoth.workflows.models import WorkflowSpecification


class ReplaySource(StrEnum):
    """Whose runs recorded an answer: production's, or a configured workflow's."""

    PRODUCTION = "production"
    CONFIGURED = "configured"


class RecordedAnswer(BaseModel):
    """Where one answer a model gave is, under the key it is replayed by.

    `key` is the call's replay key; `step_digest` the definition of the step
    that asked, which scope `step` finds answers by. The answer is the
    output of step `step_id` of run `run_id`, recorded when it completed.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str = Field(pattern=CONTENT_DIGEST_PATTERN)
    step_digest: str = Field(pattern=CONTENT_DIGEST_PATTERN)
    run_id: UUID
    step_id: UUID
    recorded_at: datetime
    source: ReplaySource
    sensitivity: Sensitivity


def recorded_answers(
    run: WorkflowRun,
    specification: WorkflowSpecification,
    source: ReplaySource,
) -> tuple[RecordedAnswer, ...]:
    """Return the answers a run's steps were given, each by its replay key.

    A step is recorded when it ran and its model's answer named a key: a
    prompt or decision step bound to a model. A skipped or failed step, a
    tool step, and a step of a run kept before replay keys are not. Each is
    labelled as its run is.
    """

    digests: Mapping[UUID, str] = {step.id: step.definition_digest for step in specification.steps}
    sensitivity = context_sensitivity(run.initial_context)
    answers: list[RecordedAnswer] = []

    for step in run.steps:
        execution = step.execution
        metrics = execution.metrics if execution is not None else None
        digest = digests.get(step.step_id)

        if (
            step.status is not WorkflowStepStatus.EXECUTED
            or execution is None
            or metrics is None
            or metrics.replay_key is None
            or digest is None
        ):
            continue

        answers.append(
            RecordedAnswer(
                key=metrics.replay_key,
                step_digest=digest,
                run_id=run.id,
                step_id=step.step_id,
                recorded_at=execution.completed_at,
                source=source,
                sensitivity=sensitivity,
            )
        )

    return tuple(answers)


__all__ = [
    "RecordedAnswer",
    "ReplaySource",
    "recorded_answers",
]
