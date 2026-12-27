"""Running and invoking workflows, and watching them run (ADR 0120).

`run` is what `azathoth workflow run` does: the workflow's latest revision
runs as configured, not as promoted, and the finished run is kept as
evidence whether it succeeded or failed. `invoke` is what `azathoth job run`
does: the workflow's active production state runs under an idempotency key,
so the same request again replays its outcome, or resumes it.

Either may be given a file as its input, checked and kept as the command
line's `--input-file` is (ADR 0121).

Each call returns when it has finished. While it runs, an optional callback
receives each event on the caller's thread, and an optional cancellation
token stops it.
"""

import asyncio
import json
import threading
from collections.abc import Callable, Coroutine, Mapping
from datetime import UTC, datetime
from typing import Any, Final, Literal, TypeVar
from uuid import UUID, uuid4

from pydantic import JsonValue

from azathoth.agents import run_refusal
from azathoth.api.annotations import run_annotations
from azathoth.api.browsing import LIMIT_MESSAGE, Document, RepositoriesAccess
from azathoth.api.catalog import DirectoriesAccess, discover
from azathoth.api.errors import (
    ConflictError,
    InvalidArgumentError,
    InvalidDocumentError,
    NotFoundError,
    RunCancelledError,
    RunNotResumableError,
    RunNotStartedError,
)
from azathoth.api.feedback import latest_dispositions, record_feedback, run_feedback
from azathoth.api.files import INLINE_ONLY, INPUT_FILE_NAME, MAX_INPUT_FILE_BYTES, file_input
from azathoth.api.memory import memory_of
from azathoth.api.models import (
    Annotations,
    ChildStatus,
    ContextChanged,
    EvaluationEvidence,
    InterruptedRun,
    InvocationError,
    InvocationFinished,
    InvocationOutcome,
    ReplayReport,
    ReplaySummary,
    RunChildSummary,
    RunDetail,
    RunError,
    RunEvaluation,
    RunEvent,
    RunFeedback,
    RunFile,
    RunFinished,
    RunInput,
    RunLineage,
    RunResult,
    RunSource,
    RunStarted,
    RunStepDetail,
    RunSummary,
    StepFailure,
    StepFinished,
    StepKind,
    StepMetrics,
    StepReadiness,
    StepResource,
    StepStarted,
    StepTrial,
    WorkflowReadiness,
    WorkflowReplaySummary,
)
from azathoth.api.replays import replay_report
from azathoth.api.resuming import ConfiguredRunResumeError, resume_configured_workflow
from azathoth.budgets import lowering_refusal, spent_budgets
from azathoth.context import (
    Caller,
    Context,
    RunBudgetError,
    RunModels,
    context_sensitivity,
    create_input_sensitivity_event,
    create_run_agent_event,
    create_run_budget_event,
    create_run_caller_event,
    lineage_of,
    run_agent,
)
from azathoth.inputs import (
    JSON_MEDIA_TYPE,
    ContentStore,
    InlineInput,
    InputProvenance,
    InputResolutionError,
    ResolvedInput,
    resolve_inline_input,
)
from azathoth.jobs import (
    InvokeJobRequest,
    JobResult,
    JobStatus,
    run_invoke_job,
    runtime_job_invoker,
    runtime_job_resumer,
)
from azathoth.persistence.repositories import Repositories
from azathoth.prompting import (
    ContextDecisionStrategy,
    ContextDecisionStrategySpec,
    ContextPromptStrategy,
    ContextPromptStrategySpec,
    FixedModelSelection,
    ModelSelection,
    strategy_model,
)
from azathoth.providers import (
    LanguageModelRegistry,
    ModelCatalog,
    ModelPortfolioLoader,
)
from azathoth.runtime import AzathothRuntime
from azathoth.sensitivity import (
    RESTRICTED_REFUSAL_HINT,
    Sensitivity,
    may_receive,
    restricted_refusal,
)
from azathoth.strategies import Strategy, StrategyExecutionMetrics
from azathoth.telemetry import Telemetry
from azathoth.telemetry.invocations import traced_job_invoker
from azathoth.telemetry.runs import tracing_runner
from azathoth.tools import (
    ToolCatalogLoader,
    ToolStrategy,
    declared_tool_data_labels,
    refused_tool_side_effects,
)
from azathoth.workflows import (
    AGENT_HALT_CODES,
    WORKFLOW_INPUT_EVENT_TYPE,
    InvocationIdempotency,
    JournalRunStarted,
    ProductionInvocationResult,
    RunAgentPausedError,
    RunChild,
    RunJournalEntry,
    RunLeaseError,
    RunResumeError,
    ToolStepSpecification,
    WorkflowCandidate,
    WorkflowCatalogLoader,
    WorkflowConstantValue,
    WorkflowDocumentError,
    WorkflowGenerationError,
    WorkflowInputBinding,
    WorkflowNamedValueReference,
    WorkflowResultError,
    WorkflowRun,
    WorkflowRunEvaluation,
    WorkflowRunEvent,
    WorkflowRunner,
    WorkflowSpecification,
    WorkflowSpecificationRevision,
    WorkflowStepFailure,
    WorkflowStepRun,
    WorkflowStepSpecification,
    WorkflowStepStarted,
    WorkflowStepStatus,
    WorkflowValueReference,
    create_workflow_input_events,
    decode_workflow_document,
    generate_workflow_candidate,
    journal_resumes,
    root_run_agent,
    validate_idempotency_key,
    workflow_result,
)
from azathoth.workflows.replaying import ReplayMode, RunReplay

SENSITIVITY_WITHOUT_INPUT_MESSAGE: Final = "A sensitivity labels a run's input; give input too."

NO_RUNS_NAMED_MESSAGE: Final = "Name a workflow, an agent or both, whose runs to list."
"""Why listing runs that names neither a workflow nor an agent is refused (ADR 0178)."""
"""What a run given a label but no input is refused with (ADR 0123)."""

RUN_PRODUCER: Final = "azathoth.api"
"""The producer of the input event a run given input starts with."""

CANCEL_POLL_SECONDS: Final = 0.05
"""How often a running workflow checks its cancellation token."""

GENERATED_KEY_PREFIX: Final = "api-"
"""What begins the idempotency key an invocation is given when it names none."""


EventCallback = Callable[[RunEvent], None]
"""Receive one run event, on the run's thread; it must return quickly."""

RunT = TypeVar("RunT")
"""What a cancellable call finishes with: a run, a job's result, or a resumed invocation's."""

LanguageModelsAccess = Callable[[ModelCatalog], LanguageModelRegistry]
"""Return the executable models an instance's providers serve, for the models discovered."""

CallerAccess = Callable[[], Caller | None]
"""Return who the instance's caller is now, or None when it cannot tell (ADR 0165)."""

RuntimeAccess = Callable[[Repositories], AzathothRuntime]
"""Compose the runtime that promotions and resumed invocations run in, over the repositories."""


class CancellationToken:
    """Stop a run from another thread, as a stop button does.

    Cancelling stops the run where it is, as Ctrl-C stops `azathoth workflow
    run`: its lease is released, and its journal can be resumed. A token
    cancelled before the run starts stops it before anything runs.
    """

    def __init__(
        self,
    ) -> None:
        """Make a token that has not been cancelled."""

        self._cancelled = threading.Event()

    def cancel(
        self,
    ) -> None:
        """Ask the run to stop; asking again changes nothing."""

        self._cancelled.set()

    @property
    def cancelled(
        self,
    ) -> bool:
        """Return whether the run was asked to stop."""

        return self._cancelled.is_set()


class _CallbackObserver:
    """Turn the runner's step events into API events for one callback.

    The runner discards what an observer raises, so the observer catches it
    itself: a callback that raises is detached for the rest of the run, and
    its failure becomes a warning on the result.
    """

    def __init__(
        self,
        callback: EventCallback | None,
    ) -> None:
        self._callback = callback
        self.warnings: list[str] = []

    def emit(
        self,
        event: RunEvent,
    ) -> None:
        """Deliver one event, detaching the callback if it raises."""

        if self._callback is None:
            return

        try:
            self._callback(event)
        except Exception as exc:
            self._callback = None
            self.warnings.append(
                f"The event callback raised {type(exc).__name__}: {exc}, and was detached."
            )

    def observe(
        self,
        event: WorkflowRunEvent,
    ) -> None:
        """Deliver the API's events for one of the runner's."""

        if isinstance(event, WorkflowStepStarted):
            self.emit(
                StepStarted(
                    step_id=event.step.id,
                    layer=event.layer_index,
                    message=event.step.message,
                )
            )

            return

        self.emit(
            StepFinished(
                step_id=event.step.id,
                layer=event.layer_index,
                status=step_status(event.status),
                failure=_failure_message(event.failure),
                confidence=event.confidence,
                emits_values=event.step.emit_values,
            )
        )

        if event.values:
            self.emit(
                ContextChanged(
                    step_id=event.step.id,
                    values={value.name: value.value for value in event.values},
                )
            )


def step_status(
    status: WorkflowStepStatus,
) -> Literal["executed", "failed", "skipped"]:
    """Return a step status as the API names it."""

    if status is WorkflowStepStatus.EXECUTED:
        return "executed"

    if status is WorkflowStepStatus.FAILED:
        return "failed"

    return "skipped"


def _failure_message(
    failure: WorkflowStepFailure | None,
) -> str | None:
    """Return the message of a step's final failure, if it failed."""

    return failure.message if failure is not None else None


class Runs:
    """Runs of an instance's configured workflows."""

    def __init__(
        self,
        repositories: RepositoriesAccess,
        directories: DirectoriesAccess,
        language_models: LanguageModelsAccess,
        telemetry: Telemetry,
        caller: CallerAccess = lambda: None,
    ) -> None:
        """Run workflows over the repositories and providers given, traced by `telemetry`.

        Every run and invocation started here records `caller`'s answer as
        who started its tree (ADR 0165).
        """

        self._repositories = repositories
        self._directories = directories
        self._language_models = language_models
        self._telemetry = telemetry
        self._caller = caller

    def run(
        self,
        workflow_id: UUID,
        *,
        input: RunInput | RunFile | None = None,
        sensitivity: Sensitivity | None = None,
        replay: ReplayMode = ReplayMode.SLOTS,
        budget_usd: float | None = None,
        agent_id: UUID | None = None,
        on_event: EventCallback | None = None,
        cancel: CancellationToken | None = None,
    ) -> RunResult:
        """Run a workflow's latest revision as configured, and keep the finished run.

        A run given input starts with it as its workflow input event; a run
        given none starts with an empty context. A file given as input is
        checked before anything else, and kept in the content store when it
        is binary. The input is labelled `sensitivity` when it is given
        (ADR 0123). The run is kept whether it succeeded or failed, and its
        result says which.

        `replay` says how the run replays its models' recorded answers: as
        each step says, `slots`; the latest answer found for every step that
        asks a model, `latest`; or not at all, `off` (ADR 0153).

        `budget_usd` holds the run and every child it starts to a budget
        lower than the operator's budget per run of the workflow, or the one
        naming none; a model call that would take its tree past it fails its
        step before the model is asked (ADR 0164).

        The run records who started it: the instance's author (ADR 0165).
        Given `agent_id`, it acts for that agent, as every child it starts
        does; the agent must exist and be active (ADR 0174).

        It is the `run_workflow` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: A file given as input is not its media
                type, is of one Azathoth does not accept, or is too large,
                or a sensitivity is given without input, or `replay` is no
                replay mode, or `budget_usd` is below 0, not finite, or above
                the operator's budget per run.
            NotFoundError: No workflow has this ID, or no agent `agent_id`.
            ConflictError: The agent is not active.
            RunNotStartedError: No executable candidate could be made, for
                example because a step's tool or model is not available.
            RunCancelledError: The token was cancelled before the run finished.
            ProviderConfigurationError: A provider is configured in a way
                that cannot be used.
            ProviderUnavailableError: A provider could not be asked.
        """

        if cancel is not None and cancel.cancelled:
            raise RunCancelledError()

        if sensitivity is not None and input is None:
            raise InvalidArgumentError(SENSITIVITY_WITHOUT_INPUT_MESSAGE)

        mode = _replay_mode(replay)
        source = file_input(input) if isinstance(input, RunFile) else input
        repositories = self._repositories()
        runtime = self._runtime(repositories)
        specification = runtime.workflows.get(workflow_id)

        if specification is None:
            raise NotFoundError(f"Workflow {workflow_id} is not configured.")

        context = _context(source, repositories.content, sensitivity)

        if budget_usd is not None:
            context = _with_budget(context, repositories, workflow_id, budget_usd)

        if agent_id is not None:
            _check_agent(repositories, agent_id)
            context = Context(
                events=(*context.events, create_run_agent_event(agent_id, producer=RUN_PRODUCER))
            )

        caller = self._caller()

        if caller is not None:
            context = Context(
                events=(*context.events, create_run_caller_event(caller, producer=RUN_PRODUCER))
            )

        try:
            candidate = runtime.generate_workflow_candidate(workflow_id, sensitivity=sensitivity)
        except WorkflowGenerationError as exc:
            raise RunNotStartedError(str(exc)) from exc

        observer = _CallbackObserver(on_event)
        runner = tracing_runner(
            self._telemetry,
            observer=observer,
            journal=repositories.run_journal,
            leases=repositories.run_leases,
            children=repositories.run_children,
            content=repositories.tool_content,
            replay=RunReplay.configured(
                answers=repositories.replay_answers, runs=repositories.runs
            ).with_mode(mode),
            memory=memory_of(repositories),
        )

        run_id = uuid4()
        observer.emit(RunStarted(workflow_id=workflow_id, run_id=run_id))

        run = asyncio.run(
            _until_cancelled(
                runner.run_recording_failures(
                    candidate,
                    context,
                    run_id=run_id,
                ),
                cancel,
            )
        )

        repositories.runs.save(run)

        has_result, value, error = _outcome(run, specification)

        observer.emit(RunFinished(run_id=run.id, succeeded=error is None))

        return RunResult(
            run_id=run.id,
            workflow_id=workflow_id,
            workflow_revision=run.workflow_revision,
            succeeded=error is None,
            has_result=has_result,
            result=value,
            error=error,
            warnings=tuple(observer.warnings),
            started_at=run.started_at,
            completed_at=run.completed_at,
            command=f"azathoth run show {run.id}",
        )

    def invoke(
        self,
        workflow_id: UUID,
        *,
        input: JsonValue | RunFile,
        sensitivity: Sensitivity | None = None,
        idempotency_key: str | None = None,
        caller_metadata: Mapping[str, JsonValue] | None = None,
        agent_id: UUID | None = None,
        on_event: EventCallback | None = None,
        cancel: CancellationToken | None = None,
    ) -> InvocationOutcome:
        """Invoke a workflow's active production state under an idempotency key.

        As `azathoth job run` does: a key recorded with the same request
        replays its outcome; a key recorded with another request is
        rejected as an `idempotency_conflict`; an invocation whose run was
        stopped is resumed from its journal. Without a key, one beginning
        `api-` is made. A workflow not in production, or that fails, is an
        outcome, not an error. The caller metadata is recorded with the
        invocation. A file given as input is checked before anything is
        recorded, and is part of the request its key is recorded with, as
        the input's `sensitivity` is when it is given (ADR 0123).

        Events report the run as it happens, and `invocation_finished` ends
        every call, including a replay or a rejection. The invocation records
        who started it: the instance's author (ADR 0165). Given `agent_id`, it
        acts for that agent, which must exist and be active; the agent is bound
        to the invocation, not to its request, as the models a run may use are
        (ADR 0174).

        It is the `invoke` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The idempotency key is empty, too long or
                holds a control character, or a file given as input is not
                its media type, is of one Azathoth does not accept, or is too
                large.
            RunCancelledError: The token was cancelled before the invocation
                finished; the same request under the same key resumes it.
            ProviderConfigurationError: A provider is configured in a way
                that cannot be used.
            ProviderUnavailableError: A provider could not be asked.
            NotFoundError: No agent has the ID `agent_id`.
            ConflictError: The agent is not active.
        """

        return self._invoke(
            workflow_id,
            input=input,
            sensitivity=sensitivity,
            idempotency_key=idempotency_key,
            caller_metadata=caller_metadata,
            on_event=on_event,
            cancel=cancel,
            agent_id=agent_id,
        )

    def _invoke(
        self,
        workflow_id: UUID,
        *,
        input: JsonValue | RunFile,
        sensitivity: Sensitivity | None = None,
        idempotency_key: str | None = None,
        caller_metadata: Mapping[str, JsonValue] | None = None,
        on_event: EventCallback | None = None,
        cancel: CancellationToken | None = None,
        models: RunModels | None = None,
        agent_id: UUID | None = None,
    ) -> InvocationOutcome:
        """Invoke a workflow as `invoke` does; a run given `models` may use only them (ADR 0169).

        The models are bound to the invocation, not to its request: the same
        request under the same key replays its outcome whatever they are.
        """

        if cancel is not None and cancel.cancelled:
            raise RunCancelledError()

        key = idempotency_key if idempotency_key is not None else f"{GENERATED_KEY_PREFIX}{uuid4()}"

        try:
            validate_idempotency_key(key)
        except ValueError as exc:
            raise InvalidArgumentError(str(exc)) from exc

        unlabelled = file_input(input) if isinstance(input, RunFile) else InlineInput(value=input)
        request_input = unlabelled.model_copy(update={"sensitivity": sensitivity})

        repositories = self._repositories()

        if agent_id is not None:
            _check_agent(repositories, agent_id)

        observer = _CallbackObserver(on_event)
        runner = tracing_runner(
            self._telemetry,
            observer=observer,
            journal=repositories.run_journal,
            leases=repositories.run_leases,
            children=repositories.run_children,
            content=repositories.tool_content,
            replay=RunReplay.production(
                answers=repositories.replay_answers, runs=repositories.runs
            ),
            memory=memory_of(repositories),
        )

        def load_runtime() -> AzathothRuntime:
            return self._runtime(repositories)

        invoker = runtime_job_invoker(
            load_runtime,
            invocation_repository=repositories.invocations,
            run_repository=repositories.runs,
            invocation_run_repository=repositories.invocation_runs,
            runner=runner,
            caller=self._caller(),
            models=models,
            agent_id=agent_id,
        )

        async def invoke(
            *,
            workflow_id: UUID,
            payload: JsonValue,
            caller_metadata: Mapping[str, JsonValue],
            input_provenance: InputProvenance | None,
            sensitivity: Sensitivity | None,
            idempotency: InvocationIdempotency,
        ) -> ProductionInvocationResult:
            observer.emit(RunStarted(workflow_id=workflow_id))

            return await invoker(
                workflow_id=workflow_id,
                payload=payload,
                caller_metadata=caller_metadata,
                input_provenance=input_provenance,
                sensitivity=sensitivity,
                idempotency=idempotency,
            )

        job = asyncio.run(
            _until_cancelled(
                run_invoke_job(
                    InvokeJobRequest(
                        kind="invoke",
                        version=1,
                        idempotency_key=key,
                        workflow_id=workflow_id,
                        input=request_input,
                        caller_metadata=dict(caller_metadata or {}),
                    ),
                    policy=INLINE_ONLY,
                    store=repositories.content,
                    invocation_repository=repositories.invocations,
                    invoke=traced_job_invoker(self._telemetry, invoke),
                    resume=runtime_job_resumer(
                        load_runtime,
                        invocation_repository=repositories.invocations,
                        run_repository=repositories.runs,
                        invocation_run_repository=repositories.invocation_runs,
                        revision_repository=repositories.production_revisions,
                        journal=repositories.run_journal,
                        runner=runner,
                    ),
                ),
                cancel,
            )
        )

        outcome = _invocation_outcome(job, key, warnings=())

        observer.emit(
            InvocationFinished(invocation_id=outcome.invocation_id, status=outcome.status)
        )

        return outcome.model_copy(update={"warnings": tuple(observer.warnings)})

    def list(
        self,
        workflow_id: UUID | None = None,
        *,
        agent_id: UUID | None = None,
        limit: int | None = None,
    ) -> tuple[RunSummary, ...]:
        """Return kept runs newest first, at most `limit` of them (ADRs 0121 and 0178).

        Given `workflow_id`, a workflow's runs are listed as `azathoth
        workflow runs` lists them: a workflow since removed from
        configuration keeps its runs. Given `agent_id`, the root runs acting
        for that agent are listed, of every workflow, as `azathoth agent
        runs` lists them; a child is listed under its parent, not here.
        Given both, the agent's root runs of that workflow are listed. Each
        is judged by the revision that ran. A run that has not finished is
        not kept yet, so it is not listed.

        It is the `read_runs` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The limit is below 1, or neither a workflow
                nor an agent is named.
            NotFoundError: The workflow is neither configured nor has runs,
                or no agent has the ID `agent_id`.
        """

        if limit is not None and limit < 1:
            raise InvalidArgumentError(LIMIT_MESSAGE)

        if workflow_id is None and agent_id is None:
            raise InvalidArgumentError(NO_RUNS_NAMED_MESSAGE)

        repositories = self._repositories()

        if agent_id is not None and repositories.agents.agent(agent_id) is None:
            raise NotFoundError(f"No agent has ID {agent_id}.")

        if workflow_id is None:
            assert agent_id is not None
            runs = repositories.runs.runs_for_agent(agent_id)
        else:
            runs = repositories.runs.runs_for_workflow(workflow_id)

            if not runs and not repositories.workflows.revisions(workflow_id):
                raise NotFoundError(f"Workflow {workflow_id} is not configured.")

            if agent_id is not None:
                runs = tuple(run for run in runs if root_run_agent(run) == agent_id)

        newest_first = sorted(runs, key=lambda run: run.started_at, reverse=True)[:limit]
        workflow_ids = tuple(dict.fromkeys(run.workflow.id for run in newest_first))
        histories = {listed: repositories.workflows.revisions(listed) for listed in workflow_ids}
        invocations = _invocations(repositories)
        judgments = latest_dispositions(repositories.feedback.feedback())
        sources: dict[UUID, RunSource] = {}

        for listed in workflow_ids:
            sources.update(_sources(repositories, listed, invocations))

        return tuple(
            _summary(
                run, _judged(run, histories[run.workflow.id]), invocations.get(run.id)
            ).model_copy(
                update={
                    "feedback": judgments.get(run.id),
                    "source": sources.get(run.id, "configured"),
                }
            )
            for run in newest_first
        )

    def get(
        self,
        run_id: UUID,
    ) -> RunDetail:
        """Return one kept run with its input, its result and each step's evidence (ADR 0121).

        It is the `read_runs` action, and for a run of restricted input the
        `read_restricted` action too (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: No run has this ID, or it has not finished.
        """

        repositories = self._repositories()
        run = repositories.runs.get(run_id)
        entries = repositories.run_journal.entries(run_id)

        if run is None:
            raise NotFoundError(
                _unfinished_message(run_id, entries[0].invocation_id)
                if entries
                else f"Run {run_id} was not found."
            )

        has_result, value, error = _judged(run, repositories.workflows.revisions(run.workflow.id))
        invocations = _invocations(repositories)
        summary = _summary(run, (has_result, value, error), invocations.get(run.id))
        has_input, given = _run_input(run)
        judgments = latest_dispositions(repositories.feedback.feedback_for_run(run_id))
        sources = _sources(repositories, run.workflow.id, invocations)

        return RunDetail(
            **summary.model_copy(
                update={
                    "feedback": judgments.get(run_id),
                    "source": sources.get(run_id, "configured"),
                }
            ).model_dump(),
            has_result=has_result,
            result=value,
            has_input=has_input,
            input=given,
            resumes=journal_resumes(entries),
            steps=tuple(_step_detail(step) for step in run.steps),
            lineage=_lineage(run.initial_context),
            evaluations=tuple(
                _evaluation(record)
                for record in repositories.run_evaluations.evaluations_for_run(run_id)
            ),
        )

    def record_feedback(
        self,
        run_id: UUID,
        disposition: str,
        *,
        reason: str | None = None,
        corrected_output: JsonValue = None,
    ) -> RunFeedback:
        """Record one immutable `good` or `bad` judgment of a kept run (ADR 0129).

        A bad judgment needs a reason; a blank one is none. A corrected
        output, what the run should have produced, is accepted only with
        bad. Nothing is saved when any check fails.

        It is the `annotate_run` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The disposition is neither good nor bad, a
                bad judgment has no reason, or a good one has a corrected output.
            NotFoundError: No kept run has this ID.
        """

        return record_feedback(
            self._repositories(),
            run_id,
            disposition,
            reason=reason,
            corrected_output=corrected_output,
        )

    def annotations(
        self,
        run_id: UUID,
    ) -> Annotations:
        """Return the W3C Web Annotations of every citation a run's steps verified (ADR 0129).

        A run still under way exports what its committed steps checked. Only
        durable state is read.

        It is the `read_runs` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: The run was neither kept nor journaled.
            ContentUnavailableError: A record of its citations cannot be read.
        """

        return run_annotations(self._repositories(), run_id)

    def interrupted(
        self,
        workflow_id: UUID,
        *,
        limit: int | None = None,
    ) -> tuple[InterruptedRun, ...]:
        """Return a workflow's runs that started and never finished, newest first (ADR 0129).

        Each says how often it was resumed, and the command that resumes it:
        `run resume`, or `invocation resume` for a run that executes an
        invocation. Only durable state is read.

        It is the `read_runs` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The limit is below 1.
            NotFoundError: The workflow is neither configured nor journaled any run.
        """

        if limit is not None and limit < 1:
            raise InvalidArgumentError(LIMIT_MESSAGE)

        repositories = self._repositories()
        journaled = repositories.run_journal.journaled_runs(workflow_id)

        if not journaled and not repositories.workflows.revisions(workflow_id):
            raise NotFoundError(f"Workflow {workflow_id} is not configured.")

        interrupted = (
            _interrupted(run_id, repositories.run_journal.entries(run_id))
            for run_id in journaled
            if repositories.runs.get(run_id) is None
        )

        return tuple(run for run in interrupted if run is not None)[:limit]

    def replays(
        self,
        workflow_id: UUID,
    ) -> ReplayReport:
        """Return how a workflow's steps that ask a model were answered (ADR 0153).

        For each step: how many answers were asked of its model and how
        many replayed, what the asked ones cost and the replayed ones saved,
        and how often its model gave the same answer to the same question.
        Configured and production runs are read, not benchmarks' or
        experiments'. It holds no answer, so a restricted run's is never
        shown.

        It is the `read_runs` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: The workflow is neither configured nor has runs.
        """

        repositories = self._repositories()
        runs = repositories.runs.runs_for_workflow(workflow_id)
        specification = repositories.workflows.get(workflow_id)

        if not runs and specification is None:
            raise NotFoundError(f"Workflow {workflow_id} is not configured.")

        return replay_report(
            workflow_id,
            runs,
            sources=_sources(repositories, workflow_id, _invocations(repositories)),
            specification=specification,
            kept=repositories.runs.get,
        )

    def replay_summary(
        self,
    ) -> ReplaySummary:
        """Return what replay did in each of the instance's workflows that has runs (ADR 0155).

        Every kept run is read once. Each workflow with a configured or
        production run is summed as `runs.replays` reports it: its runs, the
        steps that asked a model, the answers asked and replayed, and what
        they spent and saved. Workflows follow the order their configuration
        was first imported, then those no longer configured, by their first
        run. Benchmarks' and experiments' runs are not read, and it holds no
        answer.

        It is the `read_runs` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
        """

        repositories = self._repositories()
        invocations = _invocations(repositories)
        specifications = {
            specification.metadata.id: specification
            for specification in repositories.workflows.specifications()
        }
        runs: dict[UUID, list[WorkflowRun]] = {workflow_id: [] for workflow_id in specifications}

        for run in repositories.runs.runs():
            runs.setdefault(run.workflow.id, []).append(run)

        workflows: list[WorkflowReplaySummary] = []

        for workflow_id, kept in runs.items():
            if not kept:
                continue

            specification = specifications.get(workflow_id)
            report = replay_report(
                workflow_id,
                kept,
                sources=_sources(repositories, workflow_id, invocations),
                specification=specification,
                kept=repositories.runs.get,
            )

            if report.configured_runs + report.production_runs == 0:
                continue

            name = (
                specification.metadata.name
                if specification is not None
                else max(kept, key=lambda run: run.started_at).workflow.name
            )
            workflows.append(replay_totals(report, name=name))

        return ReplaySummary(
            workflows=tuple(workflows),
            spent_usd=sum(workflow.spent_usd for workflow in workflows),
            saved_usd=sum(workflow.saved_usd for workflow in workflows),
            saved_seconds=sum(workflow.saved_seconds for workflow in workflows),
        )

    def resume(
        self,
        run_id: UUID,
        *,
        on_event: EventCallback | None = None,
        cancel: CancellationToken | None = None,
    ) -> RunResult:
        """Continue an interrupted configured run from its journal, and keep it (ADR 0129).

        It resumes from the revision it started from, under its own ID, in
        the replay mode it started in (ADR 0155), reporting events as
        `runs.run` does, and returns its result as `runs.run` would have. A
        run that executes a production invocation resumes as its invocation,
        with `invocations.resume`.

        It is the `annotate_run` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: The run was never journaled.
            RunNotResumableError: It finished, executes an invocation, is still
                held by another process, or its journal cannot be resumed.
            RunNotStartedError: No executable candidate could be made of the
                revision it started from.
            RunCancelledError: The token was cancelled before the run finished.
            ProviderConfigurationError: A provider is configured in a way
                that cannot be used.
            ProviderUnavailableError: A provider could not be asked.
        """

        if cancel is not None and cancel.cancelled:
            raise RunCancelledError()

        repositories = self._repositories()

        if repositories.runs.get(run_id) is not None:
            raise RunNotResumableError(str(ConfiguredRunResumeError.finished(run_id)))

        entries = repositories.run_journal.entries(run_id)

        if not entries:
            raise NotFoundError(f"Run {run_id} was not found.")

        first = entries[0].event
        mode = first.replay_mode if isinstance(first, JournalRunStarted) else ReplayMode.SLOTS
        runtime = self._runtime(repositories)
        observer = _CallbackObserver(on_event)
        runner = tracing_runner(
            self._telemetry,
            observer=observer,
            journal=repositories.run_journal,
            leases=repositories.run_leases,
            children=repositories.run_children,
            content=repositories.tool_content,
            replay=RunReplay.configured(
                answers=repositories.replay_answers, runs=repositories.runs
            ).with_mode(mode),
            memory=memory_of(repositories),
        )

        observer.emit(RunStarted(workflow_id=entries[0].workflow_id, run_id=run_id))

        try:
            run, specification = asyncio.run(
                _until_cancelled(
                    resume_configured_workflow(
                        runtime=runtime,
                        run_id=run_id,
                        entries=entries,
                        specifications=repositories.workflows,
                        runner=runner,
                    ),
                    cancel,
                )
            )
        except (ConfiguredRunResumeError, RunResumeError, RunLeaseError) as exc:
            raise RunNotResumableError(str(exc)) from exc
        except WorkflowGenerationError as exc:
            raise RunNotStartedError(str(exc)) from exc

        if repositories.runs.get(run.id) is None:
            repositories.runs.save(run)

        has_result, value, error = _outcome(run, specification)

        observer.emit(RunFinished(run_id=run.id, succeeded=error is None))

        return RunResult(
            run_id=run.id,
            workflow_id=run.workflow.id,
            workflow_revision=run.workflow_revision,
            succeeded=error is None,
            has_result=has_result,
            result=value,
            error=error,
            warnings=tuple(observer.warnings),
            started_at=run.started_at,
            completed_at=run.completed_at,
            command=f"azathoth run show {run.id}",
        )

    def children(
        self,
        run_id: UUID,
    ) -> tuple[RunChildSummary, ...]:
        """Return the runs a run's steps started, oldest first, each with how it ended (ADR 0129).

        It works for a run that never finished, since a child is indexed as
        it starts. Only durable state is read.

        It is the `read_runs` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: The run was neither kept nor journaled.
        """

        repositories = self._repositories()
        children = repositories.run_children.children_of(run_id)

        if (
            not children
            and repositories.runs.get(run_id) is None
            and not repositories.run_journal.entries(run_id)
        ):
            raise NotFoundError(f"Run {run_id} was not found.")

        return tuple(_child(repositories, child) for child in children)

    def feedback(
        self,
        run_id: UUID,
    ) -> tuple[RunFeedback, ...]:
        """Return every judgment of a kept run, newest first (ADR 0129).

        It is the `read_runs` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: No kept run has this ID.
        """

        return run_feedback(self._repositories(), run_id)

    def try_step(
        self,
        document: Document,
        step_id: UUID,
        *,
        inputs: Mapping[str, JsonValue | RunFile] | None = None,
        input: RunInput | RunFile | None = None,
        sensitivity: Sensitivity | None = None,
        on_event: EventCallback | None = None,
        cancel: CancellationToken | None = None,
    ) -> StepTrial:
        """Try one step of a workflow document alone, and keep nothing of it (ADR 0121).

        The step runs as a run would run it, on the inputs given: each value
        `inputs` names takes the place of that input's source, a file being
        checked and kept as a run's file is. An input not given keeps its
        source: a constant its value, and a field of the run's input the
        field of `input`. An input taking a value another step produces has
        no step to produce it, so it must be given. `sensitivity` labels
        everything the step is given, `inputs` as well as `input` (ADR 0123).

        The step's conditions are not asked, and it is retried as its retry
        policy says. Its events reach `on_event` as a run's do, without the
        run's own. No run, journal or trace is kept, and the document need
        not have been imported; what the step keeps by its digest in the
        content store, such as a file given, is kept as any run keeps it.

        It is the `run_workflow` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidDocumentError: It is not a workflow document.
            NotFoundError: The document has no step with this ID.
            InvalidArgumentError: An input given is not one the step takes,
                one another step produces is not given, or a file given is
                not one Azathoth accepts.
            RunNotStartedError: The step could not be made executable, for
                example because its tool or model is not available.
            RunCancelledError: The token was cancelled before the step finished.
            ProviderConfigurationError: A provider is configured in a way
                that cannot be used.
            ProviderUnavailableError: A provider could not be asked.
        """

        if cancel is not None and cancel.cancelled:
            raise RunCancelledError()

        repositories = self._repositories()
        specification = _decoded(document)
        step = next((each for each in specification.steps if each.id == step_id), None)

        if step is None:
            raise NotFoundError(f"The workflow document has no step {step_id}.")

        given = dict(inputs or {})
        _check_inputs(step, given)
        source = file_input(input) if isinstance(input, RunFile) else input
        files = {
            name: file_input(value) for name, value in given.items() if isinstance(value, RunFile)
        }
        runtime = self._runtime(repositories)
        plain = {name: value for name, value in given.items() if not isinstance(value, RunFile)}

        #
        # The step is made executable before a file given is kept, so a
        # step that cannot start keeps nothing.
        #
        _candidate(
            specification,
            _alone(step, plain | dict.fromkeys(files)),
            runtime,
            sensitivity,
        )

        resolved = {name: _resolved(each, repositories.content) for name, each in files.items()}
        candidate = _candidate(specification, _alone(step, plain | resolved), runtime, sensitivity)

        observer = _CallbackObserver(on_event)
        runner = WorkflowRunner(
            observer=observer,
            content=repositories.tool_content,
            memory=memory_of(repositories),
        )

        run = asyncio.run(
            _until_cancelled(
                runner.run_recording_failures(
                    candidate,
                    _context(source, repositories.content, sensitivity),
                ),
                cancel,
            )
        )

        return StepTrial(
            step=_step_detail(run.steps[0]),
            warnings=tuple(observer.warnings),
        )

    def readiness(
        self,
        document: Document,
        *,
        sensitivity: Sensitivity | None = None,
    ) -> WorkflowReadiness:
        """Return whether each step of a workflow document could run here now.

        The providers are asked what they serve, as a run asks them, and
        each step is resolved as a run resolves it: a prompt step to the
        models it could run on, in the order a run tries them, and a tool
        step to the implementation it would run. Nothing is saved, and the
        document need not have been imported.

        With `sensitivity`, each step is resolved as for a run whose input is
        so labelled (ADR 0123): a context prompt step of a restricted run
        could run only on models declared to neither retain nor train on
        data, and one with none says why.

        `spent_budgets` says each budget per day, week or month already
        spent, under which a step that asks a priced model is refused until
        its period ends (ADR 0164).

        It is the `read_catalog` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidDocumentError: It is not a workflow document.
            ProviderConfigurationError: A provider is configured in a way
                that cannot be used.
            ProviderUnavailableError: A provider could not be asked.
        """

        repositories = self._repositories()

        specification = _decoded(document)
        runtime = self._runtime(repositories)
        steps = tuple(_step_readiness(step, runtime, sensitivity) for step in specification.steps)

        return WorkflowReadiness(
            ready=all(step.ready for step in steps),
            steps=steps,
            spent_budgets=spent_budgets(
                repositories.budgets.budgets(), repositories.model_spend, datetime.now(UTC)
            ),
        )

    def _runtime(
        self,
        repositories: Repositories,
    ) -> AzathothRuntime:
        """Compose the runtime a run needs, as the command line does."""

        return configured_runtime(repositories, self._directories, self._language_models)


def configured_runtime(
    repositories: Repositories,
    directories: DirectoriesAccess,
    language_models: LanguageModelsAccess,
) -> AzathothRuntime:
    """Compose the runtime that runs and promotions need, as the command line does.

    The providers are asked which models they serve now, so a promotion
    chooses among the models a run would. Every model call the runtime
    makes is written to the database's spend ledger (ADR 0164).
    """

    models = discover(repositories, directories())
    tool_loader = ToolCatalogLoader(repositories.tools)

    return AzathothRuntime(
        workflows=WorkflowCatalogLoader(repositories.workflows).load_catalog(),
        production_states=repositories.production_states.states(),
        models=models,
        portfolio=ModelPortfolioLoader(repositories.portfolio).load_portfolio(),
        language_models=language_models(models),
        tools=tool_loader.load_catalog(),
        tool_implementations=tool_loader.load_implementation_catalog(),
        judges=repositories.judges.rotation(),
        tool_data_labels=declared_tool_data_labels(repositories.tool_policies),
        refused_tool_side_effects=refused_tool_side_effects(repositories.tool_policies),
        model_spend=repositories.model_spend,
        budgets=repositories.budgets,
    )


def _decoded(
    document: Document,
) -> WorkflowSpecification:
    """Return the specification a workflow document holds.

    Raises:
        InvalidDocumentError: It is not a workflow document.
    """

    try:
        return decode_workflow_document(
            document if isinstance(document, str) else json.dumps(dict(document))
        )
    except WorkflowDocumentError as exc:
        raise InvalidDocumentError(str(exc)) from exc


def _check_inputs(
    step: WorkflowStepSpecification,
    given: Mapping[str, JsonValue | RunFile],
) -> None:
    """Refuse the inputs given a step tried alone that it could not run on.

    Raises:
        InvalidArgumentError: An input given is not one the step takes, or
            one another step produces is not given.
    """

    names = {binding.name for binding in step.inputs}
    unknown = next((name for name in given if name not in names), None)

    if unknown is not None:
        raise InvalidArgumentError(f"Step {step.id} has no input {unknown!r}.")

    produced = next(
        (
            binding.name
            for binding in step.inputs
            if binding.name not in given
            and isinstance(binding.source, WorkflowValueReference | WorkflowNamedValueReference)
        ),
        None,
    )

    if produced is not None:
        raise InvalidArgumentError(
            f"Step {step.id} input {produced!r} takes a value another step produces, "
            "so trying the step alone needs it given."
        )


def _resolved(
    given: InlineInput,
    store: ContentStore,
) -> JsonValue:
    """Return the value a file given as a step's input stands for, keeping it when binary.

    Raises:
        InvalidArgumentError: The file could not be resolved.
    """

    try:
        return resolve_inline_input(given, policy=INLINE_ONLY, store=store).value
    except InputResolutionError as exc:
        raise InvalidArgumentError(str(exc)) from exc


def _candidate(
    specification: WorkflowSpecification,
    step: WorkflowStepSpecification,
    runtime: AzathothRuntime,
    sensitivity: Sensitivity | None,
) -> WorkflowCandidate:
    """Return the candidate of a workflow of one step alone, as a run labelled so would make it.

    Raises:
        RunNotStartedError: The step could not be made executable.
    """

    try:
        return generate_workflow_candidate(
            WorkflowSpecification(metadata=specification.metadata, steps=(step,)),
            runtime.models,
            runtime.language_models,
            portfolio=runtime.portfolio,
            tool_resolver=runtime.tool_resolver,
            tool_implementation_resolver=runtime.tool_implementation_resolver,
            sensitivity=sensitivity,
        )
    except WorkflowGenerationError as exc:
        raise RunNotStartedError(str(exc)) from exc


def _alone(
    step: WorkflowStepSpecification,
    values: Mapping[str, JsonValue],
) -> WorkflowStepSpecification:
    """Return a step as it runs alone: on the values given, depending on nothing, unconditioned.

    Alone, it has no step to run on a model other than (ADR 0171).
    """

    return step.model_copy(
        update={
            "depends_on": (),
            "conditions": (),
            "distinct_from": (),
            "inputs": tuple(
                WorkflowInputBinding(
                    name=binding.name,
                    source=WorkflowConstantValue(value=values[binding.name]),
                )
                if binding.name in values
                else binding
                for binding in step.inputs
            ),
        }
    )


def _unfinished_message(
    run_id: UUID,
    invocation_id: UUID | None,
) -> str:
    """Return what `run show` says of a run that journaled but never finished."""

    if invocation_id is not None:
        return (
            f"Run {run_id} has not finished; resume it with "
            f"azathoth invocation resume {invocation_id}."
        )

    return f"Run {run_id} has not finished; resume it with azathoth run resume {run_id}."


def replay_totals(
    report: ReplayReport,
    *,
    name: str,
) -> WorkflowReplaySummary:
    """Return one workflow's replay report summed, under the name given (ADR 0155)."""

    return WorkflowReplaySummary(
        workflow_id=report.workflow_id,
        name=name,
        configured_runs=report.configured_runs,
        production_runs=report.production_runs,
        steps=sum(1 for step in report.steps if step.kind == "model"),
        tool_steps=sum(1 for step in report.steps if step.kind == "tool"),
        asked=sum(step.asked for step in report.steps),
        replayed=sum(step.replayed for step in report.steps),
        spent_usd=report.spent_usd,
        unpriced_asked=sum(step.unpriced_asked for step in report.steps),
        saved_usd=report.saved_usd,
        unpriced_replayed=sum(step.unpriced_replayed for step in report.steps),
        saved_seconds=report.saved_seconds,
    )


def _sources(
    repositories: Repositories,
    workflow_id: UUID,
    invocations: Mapping[UUID, UUID],
) -> dict[UUID, RunSource]:
    """Return what made each of a workflow's kept runs that a run asked for did not.

    A run a benchmark execution recorded came from a benchmark, and one an
    experiment observed from an optimization. A run that executed a
    production invocation came from production, over both.
    """

    sources: dict[UUID, RunSource] = {
        case.run_id: "benchmark"
        for execution in repositories.benchmark_executions.executions_for_workflow(workflow_id)
        for candidate in execution.candidates
        if candidate.workflow.id == workflow_id
        for case in candidate.cases
    }

    for experiment in repositories.experiments.experiments_for_workflow(workflow_id):
        for observation in experiment.observations:
            for case in observation.cases:
                sources[case.run_id] = "experiment"

    for run_id in invocations:
        sources[run_id] = "production"

    return sources


def _lineage(
    context: Context,
) -> RunLineage | None:
    """Return where a run its initial context names a parent of came from, or None for a root."""

    lineage = lineage_of(context)

    if lineage is None:
        return None

    return RunLineage(
        depth=lineage.depth,
        parent_workflow_id=lineage.parent.workflow_id,
        parent_run_id=lineage.parent.run_id,
        parent_step_id=lineage.parent.step_id,
        parent_attempt=lineage.parent.attempt,
        root_workflow_id=lineage.root.workflow_id,
        root_run_id=lineage.root.run_id,
    )


def _agent(
    context: Context,
) -> UUID | None:
    """Return the agent a run's initial context says its tree acts for, or None (ADR 0174)."""

    lineage = lineage_of(context)

    return run_agent(context) if lineage is None else lineage.agent_id


def _evaluation(
    record: WorkflowRunEvaluation,
) -> RunEvaluation:
    """Return the API's view of one evaluator judgment of a kept run."""

    evaluation = record.evaluation

    return RunEvaluation(
        evaluation_id=record.id,
        evaluated_at=record.evaluated_at,
        evaluator_name=evaluation.evaluator_name,
        evaluator_version=evaluation.evaluator_version,
        status=evaluation.status.value,
        score=evaluation.score,
        threshold=evaluation.threshold,
        reason=evaluation.reason,
        evidence=tuple(
            EvaluationEvidence(label=item.label, value=item.value) for item in evaluation.evidence
        ),
    )


def _invocations(
    repositories: Repositories,
) -> dict[UUID, UUID]:
    """Return the production invocation each run that executed one executed, by run."""

    return {
        association.run_id: association.invocation_id
        for association in repositories.invocation_runs.associations()
    }


def _judged(
    run: WorkflowRun,
    history: tuple[WorkflowSpecificationRevision, ...],
) -> tuple[bool, JsonValue, RunError | None]:
    """Return whether a kept run has its result, the result, and why not, by the revision it ran.

    A run recorded before revisions is judged by the latest. A run of a
    workflow removed from configuration has no declared result to judge it
    by, so it failed only when it halted.
    """

    specification = (
        (history[-1].specification if history else None)
        if run.workflow_revision is None
        else next(
            (
                revision.specification
                for revision in history
                if revision.number == run.workflow_revision
            ),
            None,
        )
    )

    if specification is None:
        return False, None, _halt(run)

    return _outcome(run, specification)


def _interrupted(
    run_id: UUID,
    entries: tuple[RunJournalEntry, ...],
) -> InterruptedRun | None:
    """Return the API's view of one run its journal records starting, or None if it cannot.

    A journal that does not begin with the run's start is no run to resume.
    """

    if not entries or not isinstance(entries[0].event, JournalRunStarted):
        return None

    started = entries[0].event
    invocation_id = entries[0].invocation_id

    return InterruptedRun(
        run_id=run_id,
        workflow_id=started.workflow.id,
        workflow_name=started.workflow.name,
        workflow_revision=started.workflow_revision,
        invocation_id=invocation_id,
        started_at=started.started_at,
        last_recorded_at=entries[-1].recorded_at,
        resumes=journal_resumes(entries),
        command=(
            f"azathoth run resume {run_id}"
            if invocation_id is None
            else f"azathoth invocation resume {invocation_id}"
        ),
    )


def _child(
    repositories: Repositories,
    child: RunChild,
) -> RunChildSummary:
    """Return the API's view of one child run, judged by the revision it ran once it finished."""

    run = repositories.runs.get(child.child_run_id)
    status: ChildStatus = "unfinished"

    if run is not None:
        _, _, error = _judged(run, repositories.workflows.revisions(run.workflow.id))
        status = "succeeded" if error is None else "failed"

    return RunChildSummary(
        child_run_id=child.child_run_id,
        child_workflow_id=child.child_workflow_id,
        child_invocation_id=child.child_invocation_id,
        parent_run_id=child.parent_run_id,
        parent_step_id=child.parent_step_id,
        parent_attempt=child.parent_attempt,
        depth=child.depth,
        started_at=child.recorded_at,
        status=status,
        command=f"azathoth run show {child.child_run_id}" if run is not None else None,
    )


def _summary(
    run: WorkflowRun,
    judged: tuple[bool, JsonValue, RunError | None],
    invocation_id: UUID | None,
) -> RunSummary:
    """Return the API's view of one kept run, as `_judged` judged it."""

    error = judged[2]

    return RunSummary(
        run_id=run.id,
        workflow_id=run.workflow.id,
        workflow_name=run.workflow.name,
        workflow_revision=run.workflow_revision,
        invocation_id=invocation_id,
        succeeded=error is None,
        error=error,
        sensitivity=context_sensitivity(run.initial_context),
        started_at=run.started_at,
        completed_at=run.completed_at,
        command=f"azathoth run show {run.id}",
        agent_id=_agent(run.initial_context),
    )


def _run_input(
    run: WorkflowRun,
) -> tuple[bool, JsonValue]:
    """Return whether a run was given input, and the input, as its workflow input event holds it.

    A run of a production invocation is given its invocation's input this
    way too.
    """

    for event in run.initial_context.events:
        if event.event_type == WORKFLOW_INPUT_EVENT_TYPE:
            return True, event.payload.get("input")

    return False, None


def _step_metrics(
    metrics: StrategyExecutionMetrics,
) -> StepMetrics:
    """Return the API's view of what a step measured, saying how its cost is known.

    The basis is the one `azathoth spend` reads: the call's own, or, for a
    cost recorded before 1.5, its provider's (ADR 0132).
    """

    measured = metrics.model_dump(include=set(StepMetrics.model_fields) - {"cost_basis"})

    return StepMetrics(**measured, cost_basis=metrics.known_cost_basis)


def _step_detail(
    step: WorkflowStepRun,
) -> RunStepDetail:
    """Return the API's view of one step of a kept run."""

    execution = step.execution
    metrics = execution.metrics if execution is not None else None

    return RunStepDetail(
        step_id=step.step_id,
        status=step_status(step.status),
        attempts=len(step.attempts),
        confidence=step.confidence,
        layer=step.layer_index,
        started_at=step.attempts[0].started_at if step.attempts else None,
        completed_at=step.attempts[-1].completed_at if step.attempts else None,
        strategy=execution.strategy_name if execution is not None else None,
        metrics=_step_metrics(metrics) if metrics is not None else None,
        output=execution.output if execution is not None else None,
        values={value.name: value.value for value in step.values},
        failures=tuple(
            StepFailure(
                attempt=attempt.attempt_number,
                exception_type=attempt.failure.exception_type,
                message=attempt.failure.message,
            )
            for attempt in step.attempts
            if attempt.failure is not None
        ),
        resources=(
            tuple(
                StepResource(
                    kind=resource.kind,
                    identifier=resource.identifier,
                    attributes=dict(resource.attributes),
                )
                for resource in execution.resources
            )
            if execution is not None
            else ()
        ),
        passed_over=step.passed_over,
        reads=step.reads,
    )


NO_PORTFOLIO_MESSAGE: Final = "The portfolio authorizes no model."
"""Why a step that chooses its model has none to choose from."""

NO_MATCH_MESSAGE: Final = "No model in the portfolio meets what this step needs."
"""Why a step that chooses its model finds none that meets its needs."""


def _step_kind(
    step: WorkflowStepSpecification,
) -> StepKind:
    """Return how a step runs."""

    if isinstance(step.specification, ToolStepSpecification):
        return "tool"

    if isinstance(step.specification, ContextPromptStrategySpec):
        return "context_prompt"

    if isinstance(step.specification, ContextDecisionStrategySpec):
        return "decision"

    return "prompt"


def _model_of(
    strategy: Strategy,
) -> str | None:
    """Return the model a prompt-backed strategy runs on, or `None` for any other strategy."""

    return strategy_model(strategy)


def _no_model(
    selection: ModelSelection,
    runtime: AzathothRuntime,
) -> str:
    """Return why a prompt step choosing its model as `selection` says has none to run on."""

    if isinstance(selection, FixedModelSelection):
        if runtime.models.get(selection.identifier) is None:
            return f"Model {selection.identifier!r} is not currently available."

        return f"Model {selection.identifier!r} is served, but cannot be run here."

    if not runtime.portfolio.entries:
        return NO_PORTFOLIO_MESSAGE

    return NO_MATCH_MESSAGE


def _step_readiness(
    step: WorkflowStepSpecification,
    runtime: AzathothRuntime,
    sensitivity: Sensitivity | None,
) -> StepReadiness:
    """Return whether one step could run here now, for a run labelled so, and on what."""

    kind = _step_kind(step)
    unready = StepReadiness(
        step_id=step.id,
        kind=kind,
        ready=False,
        models=(),
        tool_id=None,
        tool_version=None,
        tool_implementation_id=None,
        problem=None,
    )

    specification = step.specification

    #
    # A tool step is resolved for the run's label, so an implementation that
    # may be given its data is chosen first (ADR 0163); a prompt step lists
    # every model it could run on, and says below which may receive it.
    #
    try:
        strategies = runtime.generate_step_strategies(
            step,
            sensitivity=(sensitivity if isinstance(specification, ToolStepSpecification) else None),
        )
    except WorkflowGenerationError as exc:
        return unready.model_copy(update={"problem": str(exc)})

    if isinstance(specification, ToolStepSpecification):
        [tool] = strategies

        assert isinstance(tool, ToolStrategy)

        implementation = tool.implementation
        refused = tool.side_effect_refusal() or tool.refusal(sensitivity)

        return unready.model_copy(
            update={
                "ready": refused is None,
                "tool_id": implementation.tool_id,
                "tool_version": implementation.tool_version,
                "tool_implementation_id": implementation.id,
                "problem": refused,
            }
        )

    models = tuple(
        model for model in (_model_of(strategy) for strategy in strategies) if model is not None
    )

    if not models:
        return unready.model_copy(
            update={"problem": _no_model(specification.model_selection, runtime)}
        )

    receiving = tuple(
        strategy
        for strategy in strategies
        if not isinstance(strategy, ContextPromptStrategy | ContextDecisionStrategy)
        or may_receive(strategy.data_policy, sensitivity)
    )

    if not receiving:
        [first, *_] = strategies

        assert isinstance(first, ContextPromptStrategy | ContextDecisionStrategy)

        model = models[0]

        return unready.model_copy(
            update={
                "problem": (
                    f"{restricted_refusal(model, first.data_policy)} "
                    f"{RESTRICTED_REFUSAL_HINT.format(model=model)}"
                )
            }
        )

    models = tuple(model for model in map(_model_of, receiving) if model is not None)

    return unready.model_copy(update={"ready": True, "models": models})


async def _unpaused(
    run: Coroutine[Any, Any, RunT],
) -> RunT:
    """Await a run, reporting one its paused agent stopped as a conflict (ADR 0174).

    Raises:
        ConflictError: The run stopped because its agent was paused.
    """

    try:
        return await run
    except RunAgentPausedError as exc:
        raise ConflictError(str(exc)) from exc


async def _until_cancelled(
    run: Coroutine[Any, Any, RunT],
    cancel: CancellationToken | None,
) -> RunT:
    """Await a run, cancelling it as soon as its token is cancelled.

    Raises:
        RunCancelledError: The token was cancelled before the run finished.
        ConflictError: The run stopped because the agent its tree acts for
            was paused; it resumes once the agent does (ADR 0174).
    """

    task = asyncio.ensure_future(_unpaused(run))

    if cancel is None:
        return await task

    while not task.done():
        if cancel.cancelled:
            task.cancel()

            try:
                return await task
            except asyncio.CancelledError:
                raise RunCancelledError() from None

        await asyncio.wait({task}, timeout=CANCEL_POLL_SECONDS)

    return task.result()


def _invocation_status(
    status: JobStatus,
) -> Literal["succeeded", "failed", "rejected", "incomplete"]:
    """Return a job's status as the API names it."""

    if status is JobStatus.SUCCEEDED:
        return "succeeded"

    if status is JobStatus.FAILED:
        return "failed"

    if status is JobStatus.REJECTED:
        return "rejected"

    return "incomplete"


def _invocation_outcome(
    job: JobResult,
    key: str,
    *,
    warnings: tuple[str, ...],
) -> InvocationOutcome:
    """Return the API's view of one job's result."""

    return InvocationOutcome(
        status=_invocation_status(job.status),
        replayed=job.replayed,
        idempotency_key=key,
        invocation_id=job.invocation_id,
        result=job.result,
        error=(
            InvocationError(
                code=job.error.code.value,
                message=job.error.message,
                metadata=job.error.metadata,
            )
            if job.error is not None
            else None
        ),
        warnings=warnings,
        command=(
            f"azathoth invocation show {job.invocation_id}"
            if job.invocation_id is not None
            else None
        ),
    )


def _context(
    run_input: RunInput | InlineInput | None,
    store: ContentStore,
    sensitivity: Sensitivity | None = None,
) -> Context:
    """Return the context a run starts with: its input events, or nothing.

    A file's input is resolved as an inline input is, so a binary one is
    kept in the store, and its provenance follows the input event. A label
    follows them (ADR 0123); one given without input is recorded alone.
    """

    if run_input is None:
        if sensitivity is None:
            return Context()

        return Context(events=(create_input_sensitivity_event(sensitivity, producer=RUN_PRODUCER),))

    if isinstance(run_input, RunInput):
        resolved = ResolvedInput(value=run_input.payload, media_type=JSON_MEDIA_TYPE)
    else:
        try:
            resolved = resolve_inline_input(run_input, policy=INLINE_ONLY, store=store)
        except InputResolutionError as exc:
            raise InvalidArgumentError(str(exc)) from exc

    labelled = resolved.model_copy(update={"sensitivity": sensitivity})

    return Context(events=create_workflow_input_events(labelled, producer=RUN_PRODUCER))


def _check_agent(
    repositories: Repositories,
    agent_id: UUID,
) -> None:
    """Refuse to start a run for an agent that does not exist or is not active (ADR 0174).

    Raises:
        NotFoundError: No agent has the ID.
        ConflictError: The agent is not active.
    """

    agent = repositories.agents.agent(agent_id)
    refusal = run_refusal(agent, agent_id)

    if refusal is None:
        return

    if agent is None:
        raise NotFoundError(refusal)

    raise ConflictError(refusal)


def _with_budget(
    context: Context,
    repositories: Repositories,
    workflow_id: UUID,
    limit_usd: float,
) -> Context:
    """Return a run's initial context with the budget it was given recorded last (ADR 0164).

    Raises:
        InvalidArgumentError: The budget is below 0, not finite, or above the
            operator's budget per run.
    """

    try:
        event = create_run_budget_event(limit_usd, producer=RUN_PRODUCER)
    except RunBudgetError as exc:
        raise InvalidArgumentError(str(exc)) from exc

    raising = lowering_refusal(repositories.budgets.budgets(), workflow_id, limit_usd)

    if raising is not None:
        raise InvalidArgumentError(raising)

    return Context(events=(*context.events, event))


def _halt(
    run: WorkflowRun,
) -> RunError | None:
    """Return the step that halted a run and its final failure, or None for a run that did not."""

    if not run.failed:
        return None

    failed = next(
        step
        for step in run.steps
        if step.status is WorkflowStepStatus.FAILED
        and (run.halting_step_id is None or step.step_id == run.halting_step_id)
    )
    failure = failed.attempts[-1].failure
    halted_for = None if failure is None else AGENT_HALT_CODES.get(failure.exception_type)

    return RunError(
        code="workflow_execution_failed" if halted_for is None else halted_for,
        step_id=failed.step_id,
        exception_type=failure.exception_type if failure is not None else None,
        message=failure.message if failure is not None else "The step failed.",
    )


def _outcome(
    run: WorkflowRun,
    specification: WorkflowSpecification,
) -> tuple[bool, JsonValue, RunError | None]:
    """Return whether a finished run has its result, the result, and why not.

    As `azathoth workflow run` reports it: a run that halted names the step
    that halted it and its final failure; a run that finished without
    producing its declared result says so; a run without a declared result
    succeeded with none.
    """

    halt = _halt(run)

    if halt is not None:
        return False, None, halt

    if specification.result is None:
        return False, None, None

    try:
        value = workflow_result(run, specification.result, steps=specification.steps)
    except WorkflowResultError as exc:
        return (
            False,
            None,
            RunError(
                code="result_not_produced",
                step_id=None,
                exception_type=None,
                message=str(exc),
            ),
        )

    return True, value, None


def _replay_mode(
    replay: str,
) -> ReplayMode:
    """Return the replay mode a run is given, by its name (ADR 0153).

    Raises:
        InvalidArgumentError: It names no replay mode.
    """

    try:
        return ReplayMode(replay)
    except ValueError:
        modes = ", ".join(mode.value for mode in ReplayMode)

        raise InvalidArgumentError(f"replay must be one of {modes}, not {replay!r}.") from None


__all__ = [
    "CANCEL_POLL_SECONDS",
    "GENERATED_KEY_PREFIX",
    "INPUT_FILE_NAME",
    "MAX_INPUT_FILE_BYTES",
    "RUN_PRODUCER",
    "SENSITIVITY_WITHOUT_INPUT_MESSAGE",
    "CancellationToken",
    "EventCallback",
    "LanguageModelsAccess",
    "Runs",
    "RuntimeAccess",
    "configured_runtime",
    "file_input",
    "replay_totals",
    "step_status",
]
