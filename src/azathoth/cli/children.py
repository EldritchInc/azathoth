"""Child workflows invoked in their parent's process, as the environment configures (ADR 0159).

A child is invoked exactly as `azathoth workflow invoke` invokes it, with
the same database, content store, providers and telemetry, read from
Azathoth's environment as a child process would have read them. A keyed
child runs as `workflow invoke --idempotency-key` runs it: the same request
again replays its result, or resumes it once nothing runs it (ADR 0105).

Asking the providers which models they serve is the slow part of composing a
runtime, so the children of one root run share what the first of them found.
Everything else, from the child's production state to its tools, is read
from the database for each child, so a child always runs the state promoted
when it was invoked. What was found is kept for the most recent roots only.
"""

import asyncio
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Final
from uuid import UUID

from pydantic import JsonValue

from azathoth.cli import bootstrap
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.inputs import CLI_INPUT_POLICY
from azathoth.cli.persistence import local_repositories
from azathoth.context import WorkflowLineage
from azathoth.inputs import InlineInput
from azathoth.jobs import (
    InvokeJobRequest,
    JobResult,
    JobStatus,
    run_invoke_job,
    runtime_job_invoker,
    runtime_job_resumer,
)
from azathoth.persistence.repositories import Repositories
from azathoth.providers import LanguageModelRegistry, ModelCatalog
from azathoth.runtime import AzathothRuntime
from azathoth.telemetry import Telemetry
from azathoth.telemetry.api import active_telemetry
from azathoth.telemetry.invocations import traced_invocation, traced_job_invoker
from azathoth.telemetry.runs import tracing_runner
from azathoth.tools import (
    ChildWorkflowCall,
    ChildWorkflowError,
    ChildWorkflowRunningError,
)
from azathoth.workflows import (
    ProductionInvocationFailure,
    ProductionInvocationResult,
    WorkflowRunner,
    invoke_production_workflow,
)
from azathoth.workflows.replaying import RunReplay

ROOTS_KEPT: Final = 16
"""How many root runs' discovered providers are kept for their children."""


class EnvironmentChildWorkflows:
    """Invoke child workflows against what Azathoth's environment configures.

    The environment is read for each child, so a child always sees the
    configuration its parent runs with.
    """

    def __init__(
        self,
        *,
        roots_kept: int = ROOTS_KEPT,
    ) -> None:
        self._roots_kept = roots_kept
        self._discovered: OrderedDict[
            UUID,
            tuple[CliRuntimeConfiguration, tuple[ModelCatalog, LanguageModelRegistry]],
        ] = OrderedDict()
        self._lock = threading.Lock()

    async def invoke(
        self,
        call: ChildWorkflowCall,
    ) -> JsonValue:
        """Invoke one child and return its result.

        Raises:
            ChildWorkflowRunningError: Another process still runs the
                invocation the call's key names.
            ChildWorkflowError: The child could not be invoked, or failed.
        """

        configuration = CliRuntimeConfiguration.from_environment()
        stores = local_repositories(configuration)
        telemetry = active_telemetry()
        runner = tracing_runner(
            telemetry,
            journal=stores.run_journal,
            leases=stores.run_leases,
            children=stores.run_children,
            content=stores.tool_content,
            replay=RunReplay.production(answers=stores.replay_answers, runs=stores.runs),
        )

        def load_runtime() -> AzathothRuntime:
            return self._runtime(configuration, call.lineage)

        try:
            if call.idempotency_key is None:
                return await self._invoke_unkeyed(
                    call,
                    stores=stores,
                    telemetry=telemetry,
                    runner=runner,
                    load_runtime=load_runtime,
                )

            job = await self._invoke_keyed(
                call,
                call.idempotency_key,
                stores=stores,
                telemetry=telemetry,
                runner=runner,
                load_runtime=load_runtime,
            )
        except ChildWorkflowError:
            raise
        except Exception as exc:
            raise ChildWorkflowError(f"Child workflow {call.workflow_id} failed: {exc}") from exc

        return self._job_result(call.workflow_id, job)

    def invocation_id(
        self,
        idempotency_key: str,
    ) -> UUID | None:
        """Return the invocation a key recorded, or None when it recorded none."""

        configuration = CliRuntimeConfiguration.from_environment()
        invocation = local_repositories(configuration).invocations.invocation_for_idempotency_key(
            idempotency_key
        )

        return invocation.id if invocation is not None else None

    def _runtime(
        self,
        configuration: CliRuntimeConfiguration,
        lineage: WorkflowLineage | None,
    ) -> AzathothRuntime:
        """Compose a child's runtime, from the providers its root run found when it can."""

        models, language_models = self._providers(configuration, lineage)

        return bootstrap.compose_runtime(
            configuration,
            models=models,
            language_models=language_models,
        )

    def _providers(
        self,
        configuration: CliRuntimeConfiguration,
        lineage: WorkflowLineage | None,
    ) -> tuple[ModelCatalog, LanguageModelRegistry]:
        """Return the providers' models a child runs with, asking them once per root run."""

        if lineage is None:
            return bootstrap.discover_providers(configuration)

        root = lineage.root.run_id

        with self._lock:
            kept = self._discovered.get(root)

            if kept is not None and kept[0] == configuration:
                self._discovered.move_to_end(root)

                return kept[1]

            discovered = bootstrap.discover_providers(configuration)
            self._discovered[root] = (configuration, discovered)
            self._discovered.move_to_end(root)

            while len(self._discovered) > self._roots_kept:
                self._discovered.popitem(last=False)

            return discovered

    @staticmethod
    async def _invoke_keyed(
        call: ChildWorkflowCall,
        key: str,
        *,
        stores: Repositories,
        telemetry: Telemetry,
        runner: WorkflowRunner,
        load_runtime: Callable[[], AzathothRuntime],
    ) -> JobResult:
        """Invoke a child as a keyed `workflow invoke` does, returning its job's result."""

        return await run_invoke_job(
            InvokeJobRequest(
                kind="invoke",
                version=1,
                idempotency_key=key,
                workflow_id=call.workflow_id,
                input=InlineInput(value=call.input),
            ),
            policy=CLI_INPUT_POLICY,
            store=stores.content,
            invocation_repository=stores.invocations,
            invoke=traced_job_invoker(
                telemetry,
                runtime_job_invoker(
                    load_runtime,
                    invocation_repository=stores.invocations,
                    run_repository=stores.runs,
                    invocation_run_repository=stores.invocation_runs,
                    runner=runner,
                    lineage=call.lineage,
                ),
            ),
            resume=runtime_job_resumer(
                load_runtime,
                invocation_repository=stores.invocations,
                run_repository=stores.runs,
                invocation_run_repository=stores.invocation_runs,
                revision_repository=stores.production_revisions,
                journal=stores.run_journal,
                runner=runner,
            ),
        )

    @classmethod
    async def _invoke_unkeyed(
        cls,
        call: ChildWorkflowCall,
        *,
        stores: Repositories,
        telemetry: Telemetry,
        runner: WorkflowRunner,
        load_runtime: Callable[[], AzathothRuntime],
    ) -> JsonValue:
        """Invoke a child started outside a step, as `workflow invoke` without a key does."""

        runtime = await asyncio.to_thread(load_runtime)

        with traced_invocation(telemetry, workflow_id=call.workflow_id) as trace:
            result = await invoke_production_workflow(
                workflow_id=call.workflow_id,
                payload=call.input,
                caller_metadata=None,
                production_state=runtime.production_state(call.workflow_id),
                catalog=runtime.models,
                registry=runtime.language_models,
                portfolio=runtime.portfolio,
                invocation_repository=stores.invocations,
                run_repository=stores.runs,
                invocation_run_repository=stores.invocation_runs,
                runner=runner,
                tool_resolver=runtime.tool_resolver,
                tool_implementation_resolver=runtime.tool_implementation_resolver,
                lineage=call.lineage,
            )

            trace.record(result)

        return cls._invocation_result(call.workflow_id, result)

    @staticmethod
    def _invocation_result(
        workflow_id: UUID,
        result: ProductionInvocationResult,
    ) -> JsonValue:
        """Return a finished invocation's result, or raise its failure."""

        if isinstance(result, ProductionInvocationFailure):
            raise ChildWorkflowError(
                f"Child workflow {workflow_id} invocation {result.invocation_id} failed: "
                f"{result.message}"
            )

        return result.result

    @staticmethod
    def _job_result(
        workflow_id: UUID,
        job: JobResult,
    ) -> JsonValue:
        """Return a keyed child's result, or raise why it has none."""

        if job.status is JobStatus.SUCCEEDED:
            return job.result

        message = job.error.message if job.error is not None else "it did not finish"
        invocation = f" invocation {job.invocation_id}" if job.invocation_id is not None else ""

        if job.status is JobStatus.INCOMPLETE and job.invocation_id is not None:
            raise ChildWorkflowRunningError(
                f"Child workflow {workflow_id}{invocation} is still running: {message}",
                invocation_id=job.invocation_id,
            )

        raise ChildWorkflowError(f"Child workflow {workflow_id}{invocation} failed: {message}")


_ENVIRONMENT = EnvironmentChildWorkflows()


def environment_child_workflows() -> EnvironmentChildWorkflows:
    """Return the child workflows this process's environment configures, shared by every step."""

    return _ENVIRONMENT


__all__ = [
    "ROOTS_KEPT",
    "EnvironmentChildWorkflows",
    "environment_child_workflows",
]
