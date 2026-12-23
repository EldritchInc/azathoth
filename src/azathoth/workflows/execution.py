"""Recorded results of executable workflow runs."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import cast
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from azathoth.context import Context
from azathoth.execution import ExecutionResult
from azathoth.workflows.attempt import WorkflowStepAttempt
from azathoth.workflows.evaluation import WorkflowEvaluation
from azathoth.workflows.models import WorkflowMetadata
from azathoth.workflows.reads import RecordedRead
from azathoth.workflows.reliability import WorkflowReliabilityMetrics
from azathoth.workflows.statistics import WorkflowRunStatistics
from azathoth.workflows.value import WorkflowValue


class WorkflowStepStatus(StrEnum):
    """The execution status of one workflow step."""

    EXECUTED = "executed"
    FAILED = "failed"
    SKIPPED = "skipped"


class WorkflowStepRun(BaseModel):
    """The recorded result of one workflow step.

    A step that declares a confidence and succeeds records it, from 0 to 1
    (ADR 0098). Skipped and failed steps record none, and runs recorded
    before step confidence load with none.

    `passed_over` names the models a step that ran preferred to the one it
    ran on, which steps it must differ from took first (ADR 0171). A step
    that passed over none records none.

    `reads` is what each read of memory the step declares read, in order:
    its kind, target, revision and the digest of its text (ADR 0172). A
    step that reads nothing records none.
    """

    model_config = ConfigDict(frozen=True)

    step_id: UUID
    layer_index: int = Field(ge=0)
    status: WorkflowStepStatus = WorkflowStepStatus.EXECUTED
    execution: ExecutionResult | None = None
    attempts: tuple[WorkflowStepAttempt, ...] = ()
    values: tuple[WorkflowValue, ...] = ()
    confidence: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
    )
    passed_over: tuple[str, ...] = ()
    reads: tuple[RecordedRead, ...] = ()

    @model_serializer(mode="wrap")
    def serialize_step_run(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, object]:
        """Serialize the step, omitting what it passed over and read when it did neither."""

        serialized = cast(dict[str, object], handler(self))

        if not serialized.get("passed_over"):
            serialized.pop("passed_over", None)

        if not serialized.get("reads"):
            serialized.pop("reads", None)

        return serialized

    @model_validator(mode="after")
    def validate_execution_status(self) -> "WorkflowStepRun":
        """Ensure execution evidence matches the recorded step status."""

        if self.status is WorkflowStepStatus.EXECUTED:
            if self.execution is None:
                raise ValueError("Executed workflow steps must include an execution result.")

            if not self.attempts:
                raise ValueError(
                    "Executed workflow steps must include at least one execution attempt."
                )

            final_attempt = self.attempts[-1]

            if not final_attempt.succeeded:
                raise ValueError(
                    "Executed workflow steps must end with a successful execution attempt."
                )

            if final_attempt.execution != self.execution:
                raise ValueError(
                    "Executed workflow step result must match the final successful attempt."
                )

        if self.status is WorkflowStepStatus.FAILED:
            if self.execution is not None:
                raise ValueError(
                    "Failed workflow steps cannot include a successful execution result."
                )

            if not self.attempts:
                raise ValueError(
                    "Failed workflow steps must include at least one execution attempt."
                )

            if self.attempts[-1].succeeded:
                raise ValueError("Failed workflow steps must end with a failed execution attempt.")

            if self.values:
                raise ValueError("Failed workflow steps cannot produce workflow values.")

            if self.confidence is not None:
                raise ValueError("Failed workflow steps cannot record a confidence.")

        if self.status is WorkflowStepStatus.SKIPPED:
            if self.execution is not None:
                raise ValueError("Skipped workflow steps cannot include an execution result.")

            if self.attempts:
                raise ValueError("Skipped workflow steps cannot include execution attempts.")

            if self.values:
                raise ValueError("Skipped workflow steps cannot produce workflow values.")

            if self.confidence is not None:
                raise ValueError("Skipped workflow steps cannot record a confidence.")

        return self


class WorkflowRun(BaseModel):
    """The complete recorded result of executing one workflow candidate.

    The workflow revision names the specification revision the executed
    candidate was generated from. It is absent for runs of unrevisioned
    candidates and for runs recorded before revisions existed.

    A run that completes has succeeded, even when steps whose failure policy
    tolerates failure failed along the way. A run fails only when it halts:
    a `fail_workflow` step failed and the run stopped, and the halting step
    names that step. Runs recorded before halting was recorded leave both
    fields unset, and are judged as before: failed when any step failed.
    """

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=uuid4)

    workflow: WorkflowMetadata

    workflow_revision: int | None = Field(
        default=None,
        ge=1,
    )
    steps: tuple[WorkflowStepRun, ...] = Field(min_length=1)

    initial_context: Context
    final_context: Context

    started_at: datetime
    completed_at: datetime

    halted: bool | None = None
    halting_step_id: UUID | None = None

    @property
    def values(self) -> tuple[WorkflowValue, ...]:
        """Return all workflow values in recorded step order."""

        return tuple(value for step in self.steps for value in step.values)

    @property
    def statistics(self) -> WorkflowRunStatistics:
        """Return statistics derived from the recorded workflow execution."""

        executed_steps = sum(step.status is WorkflowStepStatus.EXECUTED for step in self.steps)
        failed_steps = sum(step.status is WorkflowStepStatus.FAILED for step in self.steps)
        skipped_steps = sum(step.status is WorkflowStepStatus.SKIPPED for step in self.steps)

        attempts = tuple(attempt for step in self.steps for attempt in step.attempts)

        successful_attempts = sum(attempt.succeeded for attempt in attempts)
        failed_attempts = len(attempts) - successful_attempts

        retry_count = sum(
            max(
                len(step.attempts) - 1,
                0,
            )
            for step in self.steps
        )

        duration_seconds = (self.completed_at - self.started_at).total_seconds()

        return WorkflowRunStatistics(
            total_steps=len(self.steps),
            executed_steps=executed_steps,
            failed_steps=failed_steps,
            skipped_steps=skipped_steps,
            total_attempts=len(attempts),
            successful_attempts=successful_attempts,
            failed_attempts=failed_attempts,
            retry_count=retry_count,
            duration_seconds=duration_seconds,
        )

    @property
    def reliability(self) -> WorkflowReliabilityMetrics:
        """Return reliability metrics derived from workflow execution."""

        statistics = self.statistics

        completion_rate = (
            statistics.executed_steps / statistics.total_steps
            if statistics.total_steps > 0
            else 0.0
        )

        attempted_steps = statistics.executed_steps + statistics.failed_steps

        if attempted_steps == 0:
            return WorkflowReliabilityMetrics(
                completion_rate=completion_rate,
                first_attempt_success_rate=0.0,
                retry_rate=0.0,
                failure_rate=0.0,
            )

        first_attempt_successes = sum(
            step.status is WorkflowStepStatus.EXECUTED
            and len(step.attempts) == 1
            and step.attempts[0].succeeded
            for step in self.steps
        )

        retried_steps = sum(
            len(step.attempts) > 1
            for step in self.steps
            if step.status
            in (
                WorkflowStepStatus.EXECUTED,
                WorkflowStepStatus.FAILED,
            )
        )

        return WorkflowReliabilityMetrics(
            completion_rate=completion_rate,
            first_attempt_success_rate=(first_attempt_successes / attempted_steps),
            retry_rate=(retried_steps / attempted_steps),
            failure_rate=(statistics.failed_steps / attempted_steps),
        )

    @property
    def evaluation(self) -> WorkflowEvaluation:
        """Return an evaluation derived from this workflow run."""

        return WorkflowEvaluation(
            workflow_id=self.workflow.id,
            statistics=self.statistics,
            reliability=self.reliability,
            evaluated_at=datetime.now(
                tz=UTC,
            ),
        )

    @property
    def succeeded(self) -> bool:
        """Return whether the workflow run completed without halting.

        A run recorded before halting was recorded succeeded only when no
        step failed.
        """

        if self.halted is not None:
            return not self.halted

        return self.statistics.failed_steps == 0

    @property
    def failed(self) -> bool:
        """Return whether the workflow run halted on a failed step."""

        return not self.succeeded

    @property
    def duration_seconds(self) -> float:
        """Return the workflow execution duration in seconds."""

        return self.statistics.duration_seconds

    @property
    def retry_count(self) -> int:
        """Return the total retry count across the workflow."""

        return self.statistics.retry_count

    @property
    def executed_step_count(self) -> int:
        """Return the number of executed workflow steps."""

        return self.statistics.executed_steps

    @property
    def failed_step_count(self) -> int:
        """Return the number of failed workflow steps."""

        return self.statistics.failed_steps

    @property
    def skipped_step_count(self) -> int:
        """Return the number of skipped workflow steps."""

        return self.statistics.skipped_steps

    @property
    def total_attempt_count(self) -> int:
        """Return the total number of recorded execution attempts."""

        return self.statistics.total_attempts

    def values_named(
        self,
        name: str,
    ) -> tuple[WorkflowValue, ...]:
        """Return all workflow values with the supplied name."""

        return tuple(value for value in self.values if value.name == name)

    def values_from(
        self,
        producer_step_id: UUID,
    ) -> tuple[WorkflowValue, ...]:
        """Return all workflow values produced by one workflow step."""

        return tuple(value for value in self.values if value.producer_step_id == producer_step_id)

    @model_validator(mode="after")
    def validate_timestamps(self) -> "WorkflowRun":
        """Ensure workflow completion does not precede workflow start."""

        if self.completed_at < self.started_at:
            raise ValueError("Workflow completion time cannot precede its start time.")

        return self

    @model_validator(mode="after")
    def validate_halting(self) -> "WorkflowRun":
        """Ensure a halted run names the failed step that halted it, and only then."""

        if self.halted is not True:
            if self.halting_step_id is not None:
                raise ValueError("Only a halted workflow run can name a halting step.")

            return self

        if self.halting_step_id is None:
            raise ValueError("A halted workflow run must name the failed step that halted it.")

        if not any(
            step.step_id == self.halting_step_id and step.status is WorkflowStepStatus.FAILED
            for step in self.steps
        ):
            raise ValueError(
                f"Workflow run halting step {self.halting_step_id} is not a failed step of the run."
            )

        return self
