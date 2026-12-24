"""Operational workflow commands for the Azathoth command-line application."""

import asyncio
import sys
from dataclasses import replace
from typing import Final
from uuid import UUID

from pydantic import JsonValue

from azathoth import api
from azathoth.agents import run_refusal
from azathoth.budgets import lowering_refusal
from azathoth.cli.benchmark_checks import (
    benchmark_has_cases,
    comparisons_supported,
    configured_benchmark,
    optimization_policy,
    results_declared,
)
from azathoth.cli.benchmark_execution import case_runner
from azathoth.cli.bootstrap import load_runtime
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.execution import (
    CONFIGURED_RUN_PRODUCER,
    WorkflowRunInput,
    configured_run_context,
    execute_configured_workflow,
)
from azathoth.cli.inputs import (
    WorkflowInputFile,
    resolve_input_file,
)
from azathoth.cli.keyed_invocation import invoke_with_key
from azathoth.cli.lineage import parent_lineage
from azathoth.cli.optimization import optimize_configured_workflow
from azathoth.cli.output_format import (
    DEFAULT_WORKFLOW_OUTPUT_FORMAT,
    WorkflowOutputFormat,
)
from azathoth.cli.persistence import repositories
from azathoth.cli.production import invoke_active_production_workflow
from azathoth.cli.promotion import (
    WorkflowExperimentNotFoundError,
    promote_configured_workflow,
)
from azathoth.cli.remote_benchmarks import optimize_on_remote
from azathoth.cli.remote_choice import chosen_remote
from azathoth.cli.remote_runs import (
    child_run,
    deploy_on_remote,
    invoke_on_remote,
    run_on_remote,
)
from azathoth.cli.rendering import (
    render_workflow_optimization_session,
    render_workflow_promotion,
    render_workflow_rollback,
)
from azathoth.cli.reporting import (
    invocation_sensitivity,
    report_configured_run,
    report_invocation_result,
    step_observer,
)
from azathoth.cli.service import current_author, local_caller
from azathoth.cli.step_output import (
    JsonLinesOutputWriter,
)
from azathoth.cli.tracing import run_traced
from azathoth.cli.workflow_configuration import (
    export_workflow,
    import_workflow,
    list_workflow_history,
    list_workflows,
    show_workflow,
)
from azathoth.context import (
    Context,
    WorkflowLineage,
    create_run_agent_event,
    create_run_budget_event,
    create_run_caller_event,
)
from azathoth.inputs import (
    InputProvenance,
    InputResolutionError,
    InputSourceError,
)
from azathoth.runtime import (
    JudgeUnavailableError,
    WorkflowNotConfiguredError,
)
from azathoth.sensitivity import Sensitivity
from azathoth.telemetry import Telemetry
from azathoth.telemetry.invocations import traced_invocation
from azathoth.telemetry.runs import tracing_runner
from azathoth.workflows import (
    WorkflowExperimentEvidenceRecorder,
    WorkflowGenerationError,
    WorkflowResultError,
    WorkflowRollbackError,
    roll_back_workflow_production,
)
from azathoth.workflows.replaying import ReplayMode, RunReplay

SENSITIVITY_WITHOUT_INPUT_MESSAGE: Final = (
    "--sensitivity labels the run's input; give --input or --input-file too."
)
"""What a run given a label but no input is refused with (ADR 0123)."""


def run_workflow(
    workflow_id: UUID,
    *,
    workflow_input: WorkflowRunInput | WorkflowInputFile | None = None,
    output: WorkflowOutputFormat = DEFAULT_WORKFLOW_OUTPUT_FORMAT,
    sensitivity: Sensitivity | None = None,
    replay: ReplayMode = ReplayMode.SLOTS,
    budget_usd: float | None = None,
    agent_id: UUID | None = None,
) -> int:
    """Execute one configured workflow and persist its run as evidence.

    Completed runs are persisted whether they succeeded or failed, so configured
    execution history is inspectable alongside production invocation history.
    Runs that never start, because no candidate could be generated, leave no
    evidence.

    Supplied input starts the run with one canonical workflow input event, so
    the run can later become a benchmark case. Without input the run starts
    with an empty context.

    An input file is resolved before anything else happens (ADR 0096): its
    content is stored, and its provenance is recorded in the run's initial
    context. A file that cannot be resolved starts no run.

    The output format decides what the operator sees while and after the run
    executes. The command returns 0 when the run ends in a result record, and
    1 when it halted or did not produce its declared result.

    With tracing on, the run and its steps are traced (ADR 0100).

    A run started by a step of another run records the lineage it was given
    in `AZATHOTH_LINEAGE` (ADR 0104). Lineage that is not valid, or a run
    nested too deeply, raises before anything is resolved or recorded.

    The input is labelled with `sensitivity` when it is given (ADR 0123);
    a run given a label needs input.

    `replay` says how the run replays its models' recorded answers: as
    each step says, the latest answer for every step that asks a model, or
    never (ADR 0153).

    With `budget_usd`, the run and every child it starts are held to that
    budget, which may lower the budget per run but not raise it (ADR 0164);
    a run another run's step started is held to its root's.

    The run records who ran it, `AZATHOTH_AUTHOR` or the operating system
    user, as its caller; a run another run's step started records none
    (ADR 0165).

    With `agent_id`, the run acts for that agent, which must exist and be
    active, and so does every child it starts; a run another run's step
    started acts for its root's agent, and takes none of its own (ADR 0174).

    With `--remote`, the run is made on that remote and reported as it is
    here (ADR 0140); a run another run's step started takes no remote.
    """

    if chosen_remote() is not None:
        if child_run():
            return 2

        if sensitivity is not None and workflow_input is None:
            print(SENSITIVITY_WITHOUT_INPUT_MESSAGE, file=sys.stderr)

            return 1

        return run_on_remote(
            workflow_id,
            payload=(
                workflow_input.payload if isinstance(workflow_input, WorkflowRunInput) else None
            ),
            given=isinstance(workflow_input, WorkflowRunInput),
            workflow_file=workflow_input if isinstance(workflow_input, WorkflowInputFile) else None,
            output=output,
            sensitivity=sensitivity,
            replay=replay,
            budget_usd=budget_usd,
            agent_id=agent_id,
        )

    return run_traced(
        lambda telemetry: _run_workflow(
            workflow_id,
            workflow_input=workflow_input,
            output=output,
            telemetry=telemetry,
            sensitivity=sensitivity,
            replay=replay,
            budget_usd=budget_usd,
            agent_id=agent_id,
        )
    )


def _run_workflow(
    workflow_id: UUID,
    *,
    workflow_input: WorkflowRunInput | WorkflowInputFile | None,
    output: WorkflowOutputFormat,
    telemetry: Telemetry,
    sensitivity: Sensitivity | None = None,
    replay: ReplayMode = ReplayMode.SLOTS,
    budget_usd: float | None = None,
    agent_id: UUID | None = None,
) -> int:
    """Execute one configured workflow, tracing it with the given telemetry."""

    lineage = parent_lineage(workflow_id)

    if agent_id is not None:
        refusal = _agent_refusal(agent_id, lineage)

        if refusal is not None:
            print(refusal, file=sys.stderr)

            return 1

    if sensitivity is not None and workflow_input is None:
        print(SENSITIVITY_WITHOUT_INPUT_MESSAGE, file=sys.stderr)

        return 1

    configuration = CliRuntimeConfiguration.from_environment()

    run_input: WorkflowRunInput | None

    if isinstance(workflow_input, WorkflowInputFile):
        run_input = _resolve_input_file(
            workflow_input,
            configuration,
        )

        if run_input is None:
            return 1
    else:
        run_input = workflow_input

    if run_input is not None and sensitivity is not None:
        run_input = replace(run_input, sensitivity=sensitivity)

    context = configured_run_context(run_input, lineage=lineage)

    if budget_usd is not None and lineage is None:
        raising = lowering_refusal(
            repositories(configuration).budgets.budgets(), workflow_id, budget_usd
        )

        if raising is not None:
            print(raising, file=sys.stderr)

            return 1

        context = Context(
            events=(
                *context.events,
                create_run_budget_event(budget_usd, producer=CONFIGURED_RUN_PRODUCER),
            )
        )

    if agent_id is not None:
        context = Context(
            events=(
                *context.events,
                create_run_agent_event(agent_id, producer=CONFIGURED_RUN_PRODUCER),
            )
        )

    caller = local_caller(lineage)

    if caller is not None:
        context = Context(
            events=(
                *context.events,
                create_run_caller_event(caller, producer=CONFIGURED_RUN_PRODUCER),
            )
        )

    runtime = load_runtime(configuration)

    writer = JsonLinesOutputWriter(sys.stdout) if output is WorkflowOutputFormat.JSONL else None

    try:
        run = asyncio.run(
            execute_configured_workflow(
                runtime=runtime,
                workflow_id=workflow_id,
                context=context,
                runner=tracing_runner(
                    telemetry,
                    observer=step_observer(
                        output,
                        writer,
                    ),
                    journal=repositories(configuration).run_journal,
                    leases=repositories(configuration).run_leases,
                    children=repositories(configuration).run_children,
                    content=repositories(configuration).tool_content,
                    replay=RunReplay.configured(
                        answers=repositories(configuration).replay_answers,
                        runs=repositories(configuration).runs,
                    ).with_mode(replay),
                ),
            )
        )
    except (
        WorkflowNotConfiguredError,
        WorkflowGenerationError,
    ) as exc:
        print(
            str(exc),
            file=sys.stderr,
        )

        return 1

    repositories(configuration).runs.save(run)

    #
    # Only a record names the declared result, so text never reads the
    # specification.
    #
    specification = (
        None if output is WorkflowOutputFormat.TEXT else runtime.workflows.get(workflow_id)
    )

    return report_configured_run(
        run,
        specification=specification,
        output=output,
        writer=writer,
    )


def _agent_refusal(
    agent_id: UUID,
    lineage: WorkflowLineage | None,
) -> str | None:
    """Return why a run or invocation may not act for an agent, or None when it may (ADR 0174)."""

    if lineage is not None:
        return "A run another run's step started acts for its root's agent, and takes no other."

    configuration = CliRuntimeConfiguration.from_environment()

    return run_refusal(repositories(configuration).agents.agent(agent_id), agent_id)


def _resolve_input_file(
    input_file: WorkflowInputFile,
    configuration: CliRuntimeConfiguration,
) -> WorkflowRunInput | None:
    """Resolve one input file into a run input, or report why it cannot be.

    The file's content is stored in the configured database.
    """

    try:
        resolved = resolve_input_file(
            input_file,
            store=repositories(configuration).content,
        )
    except (
        InputSourceError,
        InputResolutionError,
    ) as exc:
        print(
            str(exc),
            file=sys.stderr,
        )

        return None

    return WorkflowRunInput.from_resolved(resolved)


def promote_workflow(
    workflow_id: UUID,
    *,
    experiment_id: UUID | None = None,
) -> int:
    """Promote one configured workflow to active production.

    With an experiment ID, the experiment's winner is promoted instead of the
    configured candidate (ADR 0092). Who promotes is told as for an import,
    before the runtime is loaded, and recorded with the revision (ADR 0128).

    Given `--remote`, the remote promotes, as the caller its token names
    (ADR 0140).
    """

    if chosen_remote() is not None:
        return deploy_on_remote(
            lambda instance: instance.production.promote(workflow_id, experiment_id=experiment_id),
            status="promoted",
        )

    author = current_author()

    if author is None:
        return 1

    configuration = CliRuntimeConfiguration.from_environment()

    runtime = load_runtime(configuration)

    try:
        revision = promote_configured_workflow(
            runtime=runtime,
            workflow_id=workflow_id,
            production_repository=repositories(configuration).production_states,
            revision_repository=repositories(configuration).production_revisions,
            experiment_id=experiment_id,
            experiment_repository=repositories(configuration).experiments,
            author=author,
        )
    except (
        WorkflowNotConfiguredError,
        WorkflowExperimentNotFoundError,
        WorkflowGenerationError,
        WorkflowResultError,
    ) as exc:
        print(
            str(exc),
            file=sys.stderr,
        )

        return 1

    print(
        render_workflow_promotion(
            revision,
        )
    )

    return 0


def rollback_workflow(
    workflow_id: UUID,
    *,
    to: UUID | None = None,
) -> int:
    """Restore an earlier production revision of one workflow, as a new revision (ADR 0128).

    Without `to`, the revision before the active one is restored. Who rolls
    back is told as for a promotion, and recorded with the new revision.
    Only durable state is read, so the runtime is never loaded and no
    provider credentials are needed; the portfolio decides whether the
    restored state's models may still run.

    Given `--remote`, the remote rolls back, as the caller its token names
    (ADR 0140).
    """

    if chosen_remote() is not None:
        return deploy_on_remote(
            lambda instance: _roll_back_on(instance, workflow_id, to=to),
            status="rolled back",
        )

    author = current_author()

    if author is None:
        return 1

    configuration = CliRuntimeConfiguration.from_environment()
    stores = repositories(configuration)
    portfolio = stores.portfolio

    try:
        revision = roll_back_workflow_production(
            workflow_id=workflow_id,
            repository=stores.production_states,
            revision_repository=stores.production_revisions,
            authorized=lambda identifier: portfolio.get(identifier) is not None,
            to=to,
            author=author,
        )
    except WorkflowRollbackError as exc:
        print(
            str(exc),
            file=sys.stderr,
        )

        return 1

    print(
        render_workflow_rollback(
            revision,
        )
    )

    return 0


def _roll_back_on(
    instance: api.Instance,
    workflow_id: UUID,
    *,
    to: UUID | None,
) -> api.ProductionRevisionSummary:
    """Roll a remote workflow back, refusing one the remote knows nothing of as not in production.

    Here, a workflow with no production is not in production, whether or
    not it is configured, so it is refused the same way there.

    Raises:
        ApiError: The remote refused the rollback.
    """

    try:
        instance.production.get(workflow_id)
    except api.NotFoundError as exc:
        raise api.NothingToRollBackToError(f"Workflow {workflow_id} is not in production.") from exc

    return instance.production.roll_back(workflow_id, to=to)


def invoke_workflow(
    *,
    workflow_id: UUID,
    payload: JsonValue | WorkflowInputFile,
    output: WorkflowOutputFormat = DEFAULT_WORKFLOW_OUTPUT_FORMAT,
    idempotency_key: str | None = None,
    sensitivity: Sensitivity | None = None,
    agent_id: UUID | None = None,
) -> int:
    """Invoke one active production workflow.

    The payload is the JSON input, or an input file. A file is resolved before
    anything else happens (ADR 0096), and its provenance is recorded with the
    invocation; a file that cannot be resolved records no invocation.

    The output format decides what the caller sees while and after the
    invocation executes. The command returns 0 when the invocation succeeds
    and 1 when it fails.

    With tracing on, the invocation, its run and their steps are traced
    (ADR 0100).

    An invocation started by a step of another run records the lineage it
    was given in `AZATHOTH_LINEAGE` (ADR 0104). Lineage that is not valid, or
    an invocation nested too deeply, raises before anything is resolved or
    recorded.

    With an idempotency key, the invocation runs as `job run` runs a request
    under that key (ADR 0097): the same request again replays its result, or
    resumes it once nothing runs it (ADR 0105).

    The input is labelled with `sensitivity` when it is given, and the label
    is part of a keyed request (ADR 0123). The invocation records who
    invoked it as its caller, as a run does (ADR 0165), and acts for
    `agent_id` when given, as a run does (ADR 0174).

    With `--remote`, the invocation is made on that remote and reported as
    it is here (ADR 0140); one another run's step started takes no remote.
    """

    if chosen_remote() is not None:
        if child_run():
            return 2

        return invoke_on_remote(
            workflow_id,
            payload=payload,
            output=output,
            idempotency_key=idempotency_key,
            sensitivity=sensitivity,
            agent_id=agent_id,
        )

    return run_traced(
        lambda telemetry: _invoke_workflow(
            workflow_id=workflow_id,
            payload=payload,
            output=output,
            telemetry=telemetry,
            idempotency_key=idempotency_key,
            sensitivity=sensitivity,
            agent_id=agent_id,
        )
    )


def _invoke_workflow(
    *,
    workflow_id: UUID,
    payload: JsonValue | WorkflowInputFile,
    output: WorkflowOutputFormat,
    telemetry: Telemetry,
    idempotency_key: str | None = None,
    sensitivity: Sensitivity | None = None,
    agent_id: UUID | None = None,
) -> int:
    """Invoke one active production workflow, tracing it with the given telemetry."""

    lineage = parent_lineage(workflow_id)

    if agent_id is not None:
        refusal = _agent_refusal(agent_id, lineage)

        if refusal is not None:
            print(refusal, file=sys.stderr)

            return 1

    configuration = CliRuntimeConfiguration.from_environment()

    if idempotency_key is not None:
        return invoke_with_key(
            workflow_id=workflow_id,
            payload=payload,
            idempotency_key=idempotency_key,
            output=output,
            telemetry=telemetry,
            lineage=lineage,
            configuration=configuration,
            sensitivity=sensitivity,
            agent_id=agent_id,
        )

    invocation_input: JsonValue
    input_provenance: InputProvenance | None = None

    if isinstance(payload, WorkflowInputFile):
        resolved = _resolve_input_file(
            payload,
            configuration,
        )

        if resolved is None:
            return 1

        invocation_input = resolved.payload
        input_provenance = resolved.provenance
    else:
        invocation_input = payload

    runtime = load_runtime(configuration)

    writer = JsonLinesOutputWriter(sys.stdout) if output is WorkflowOutputFormat.JSONL else None

    with traced_invocation(
        telemetry,
        workflow_id=workflow_id,
    ) as trace:
        result = asyncio.run(
            invoke_active_production_workflow(
                runtime=runtime,
                workflow_id=workflow_id,
                payload=invocation_input,
                invocation_repository=repositories(configuration).invocations,
                run_repository=repositories(configuration).runs,
                invocation_run_repository=repositories(configuration).invocation_runs,
                input_provenance=input_provenance,
                lineage=lineage,
                sensitivity=sensitivity,
                caller=local_caller(lineage),
                agent_id=agent_id,
                runner=tracing_runner(
                    telemetry,
                    observer=step_observer(
                        output,
                        writer,
                    ),
                    journal=repositories(configuration).run_journal,
                    leases=repositories(configuration).run_leases,
                    children=repositories(configuration).run_children,
                    content=repositories(configuration).tool_content,
                    replay=RunReplay.production(
                        answers=repositories(configuration).replay_answers,
                        runs=repositories(configuration).runs,
                    ),
                ),
            )
        )

        trace.record(result)

    return report_invocation_result(
        result,
        output=output,
        writer=writer,
        sensitivity=invocation_sensitivity(
            repositories(configuration).invocations,
            result.invocation_id,
        ),
    )


def optimize_workflow(
    *,
    workflow_id: UUID,
    benchmark_id: UUID,
    target_latency_seconds: float,
    target_cost_usd: float,
    generations: int,
) -> int:
    """Empirically optimize one configured workflow against a durable benchmark.

    Every candidate runs every benchmark case, and each case judges the
    workflow's declared result with its own comparison. Fewer than one
    generation, a target not above zero, a missing or empty benchmark, an
    unsupported comparison, and a workflow without a declared result are
    rejected before runtime bootstrap, as `optimization.optimize` rejects
    them, without provider credentials and without executing any case.

    Every generation's candidate runs, evaluations, and experiment record are
    saved to the configured database, so the session can be inspected later.
    Given `--remote`, the remote optimizes it and saves them (ADR 0140).
    """

    if chosen_remote() is not None:
        return optimize_on_remote(
            workflow_id=workflow_id,
            benchmark_id=benchmark_id,
            target_latency_seconds=target_latency_seconds,
            target_cost_usd=target_cost_usd,
            generations=generations,
        )

    policy = optimization_policy(
        generations,
        target_latency_seconds=target_latency_seconds,
        target_cost_usd=target_cost_usd,
    )

    if policy is None:
        return 1

    configuration = CliRuntimeConfiguration.from_environment()

    dataset = configured_benchmark(
        configuration,
        benchmark_id,
    )

    if dataset is None:
        return 1

    if not benchmark_has_cases(dataset):
        return 1

    if not comparisons_supported(
        configuration,
        dataset,
    ):
        return 1

    if not results_declared(
        configuration,
        (workflow_id,),
    ):
        return 1

    runtime = load_runtime(configuration)

    try:
        session = asyncio.run(
            optimize_configured_workflow(
                runtime=runtime,
                workflow_id=workflow_id,
                dataset=dataset,
                scoring_policy=policy,
                max_generations=generations,
                recorder=WorkflowExperimentEvidenceRecorder(
                    runs=repositories(configuration).runs,
                    evaluations=repositories(configuration).run_evaluations,
                    experiments=repositories(configuration).experiments,
                ),
                workflow_runner=case_runner(repositories(configuration)),
            )
        )
    except (
        WorkflowNotConfiguredError,
        WorkflowGenerationError,
        JudgeUnavailableError,
        ValueError,
    ) as exc:
        print(
            str(exc),
            file=sys.stderr,
        )

        return 1

    print(
        render_workflow_optimization_session(
            session,
        )
    )

    return 0


__all__ = [
    "SENSITIVITY_WITHOUT_INPUT_MESSAGE",
    "export_workflow",
    "import_workflow",
    "invoke_workflow",
    "list_workflow_history",
    "list_workflows",
    "optimize_workflow",
    "promote_workflow",
    "run_workflow",
    "show_workflow",
]
