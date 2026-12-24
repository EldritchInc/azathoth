"""Workflow command dispatch for the Azathoth CLI."""

import sys
from argparse import Namespace
from collections.abc import Callable
from pathlib import Path
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from azathoth.cli.execution import WorkflowRunInput
from azathoth.cli.inputs import WorkflowInputFile
from azathoth.cli.output_format import WorkflowOutputFormat
from azathoth.cli.parsing import (
    GENERATIONS_ATTRIBUTE,
    TARGET_COST_ATTRIBUTE,
    TARGET_LATENCY_ATTRIBUTE,
    WORKFLOW_ACTION_ATTRIBUTE,
    WORKFLOW_AGENT_ATTRIBUTE,
    WORKFLOW_BENCHMARK_ID_ATTRIBUTE,
    WORKFLOW_BUDGET_ATTRIBUTE,
    WORKFLOW_DOCUMENT_ATTRIBUTE,
    WORKFLOW_EXPERIMENT_LIMIT_ATTRIBUTE,
    WORKFLOW_EXPERIMENTS_ACTION,
    WORKFLOW_EXPORT_ACTION,
    WORKFLOW_HISTORY_ACTION,
    WORKFLOW_HISTORY_LIMIT_ATTRIBUTE,
    WORKFLOW_ID_ATTRIBUTE,
    WORKFLOW_IDEMPOTENCY_KEY_ATTRIBUTE,
    WORKFLOW_IMPORT_ACTION,
    WORKFLOW_INPUT_ATTRIBUTE,
    WORKFLOW_INPUT_FILE_ATTRIBUTE,
    WORKFLOW_INPUT_MEDIA_TYPE_ATTRIBUTE,
    WORKFLOW_INPUT_SENSITIVITY_ATTRIBUTE,
    WORKFLOW_INVOCATION_LIMIT_ATTRIBUTE,
    WORKFLOW_INVOCATIONS_ACTION,
    WORKFLOW_INVOKE_ACTION,
    WORKFLOW_LIST_ACTION,
    WORKFLOW_OPTIMIZE_ACTION,
    WORKFLOW_OUTPUT_ATTRIBUTE,
    WORKFLOW_PRODUCTION_ACTION,
    WORKFLOW_PROMOTE_ACTION,
    WORKFLOW_PROMOTE_EXPERIMENT_ATTRIBUTE,
    WORKFLOW_REPLAY_ATTRIBUTE,
    WORKFLOW_REPLAYS_ACTION,
    WORKFLOW_REVISION_LIMIT_ATTRIBUTE,
    WORKFLOW_REVISIONS_ACTION,
    WORKFLOW_ROLLBACK_ACTION,
    WORKFLOW_ROLLBACK_TO_ATTRIBUTE,
    WORKFLOW_RUN_ACTION,
    WORKFLOW_RUN_LIMIT_ATTRIBUTE,
    WORKFLOW_RUNS_ACTION,
    WORKFLOW_SHOW_ACTION,
    WORKFLOW_SPECIFICATION_REVISION_ATTRIBUTE,
)
from azathoth.sensitivity import Sensitivity
from azathoth.workflows.replaying import ReplayMode

WorkflowIdentifierHandler = Callable[[UUID], int]
WorkflowReplaysHandler = Callable[[UUID | None], int]
WorkflowImportHandler = Callable[[Path], int]
WorkflowListHandler = Callable[[], int]
WorkflowInvokeHandler = Callable[..., int]
WorkflowOptimizeHandler = Callable[..., int]
WorkflowPromoteHandler = Callable[..., int]
WorkflowRollbackHandler = Callable[..., int]
WorkflowHistoryHandler = Callable[..., int]
WorkflowRevisionHandler = Callable[..., int]
WorkflowRunHandler = Callable[..., int]


def dispatch_workflow_command(
    arguments: Namespace,
    *,
    export_workflow: WorkflowRevisionHandler,
    import_workflow: WorkflowImportHandler,
    invoke_workflow: WorkflowInvokeHandler,
    list_workflow_experiments: WorkflowHistoryHandler,
    list_workflow_history: WorkflowHistoryHandler,
    list_workflow_invocations: WorkflowHistoryHandler,
    list_workflow_revisions: WorkflowHistoryHandler,
    list_workflow_runs: WorkflowHistoryHandler,
    list_workflows: WorkflowListHandler,
    optimize_workflow: WorkflowOptimizeHandler,
    promote_workflow: WorkflowPromoteHandler,
    rollback_workflow: WorkflowRollbackHandler,
    run_workflow: WorkflowRunHandler,
    show_workflow: WorkflowRevisionHandler,
    show_workflow_production: WorkflowIdentifierHandler,
    show_workflow_replays: WorkflowReplaysHandler,
) -> int | None:
    """Dispatch one parsed workflow command."""

    action = cast(
        str | None,
        getattr(
            arguments,
            WORKFLOW_ACTION_ATTRIBUTE,
            None,
        ),
    )

    if action == WORKFLOW_LIST_ACTION:
        return list_workflows()

    if action == WORKFLOW_SHOW_ACTION:
        workflow_id = cast(
            UUID,
            getattr(
                arguments,
                WORKFLOW_ID_ATTRIBUTE,
            ),
        )

        return show_workflow(
            workflow_id,
            revision=_specification_revision(arguments),
        )

    if action == WORKFLOW_EXPORT_ACTION:
        return export_workflow(
            cast(
                UUID,
                getattr(
                    arguments,
                    WORKFLOW_ID_ATTRIBUTE,
                ),
            ),
            revision=_specification_revision(arguments),
        )

    if action == WORKFLOW_HISTORY_ACTION:
        return list_workflow_history(
            cast(
                UUID,
                getattr(
                    arguments,
                    WORKFLOW_ID_ATTRIBUTE,
                ),
            ),
            limit=cast(
                int | None,
                getattr(
                    arguments,
                    WORKFLOW_HISTORY_LIMIT_ATTRIBUTE,
                    None,
                ),
            ),
        )

    if action == WORKFLOW_IMPORT_ACTION:
        workflow_document = cast(
            Path,
            getattr(
                arguments,
                WORKFLOW_DOCUMENT_ATTRIBUTE,
            ),
        )

        return import_workflow(workflow_document)

    if action in (WORKFLOW_RUN_ACTION, WORKFLOW_INVOKE_ACTION) and _media_type_without_file(
        arguments,
    ):
        print(
            "--media-type requires --input-file.",
            file=sys.stderr,
        )

        return 1

    if action == WORKFLOW_RUN_ACTION:
        workflow_id = cast(
            UUID,
            getattr(
                arguments,
                WORKFLOW_ID_ATTRIBUTE,
            ),
        )

        return run_workflow(
            workflow_id,
            workflow_input=_run_input(arguments),
            output=_output_format(arguments),
            sensitivity=_sensitivity(arguments),
            replay=ReplayMode(getattr(arguments, WORKFLOW_REPLAY_ATTRIBUTE, ReplayMode.SLOTS)),
            **_budget(arguments),
            **_agent(arguments),
        )

    if action == WORKFLOW_REPLAYS_ACTION:
        return show_workflow_replays(
            cast(UUID | None, getattr(arguments, WORKFLOW_ID_ATTRIBUTE, None))
        )

    if action == WORKFLOW_RUNS_ACTION:
        return list_workflow_runs(
            cast(
                UUID,
                getattr(
                    arguments,
                    WORKFLOW_ID_ATTRIBUTE,
                ),
            ),
            limit=cast(
                int | None,
                getattr(
                    arguments,
                    WORKFLOW_RUN_LIMIT_ATTRIBUTE,
                    None,
                ),
            ),
        )

    if action == WORKFLOW_EXPERIMENTS_ACTION:
        return list_workflow_experiments(
            cast(
                UUID,
                getattr(
                    arguments,
                    WORKFLOW_ID_ATTRIBUTE,
                ),
            ),
            limit=cast(
                int | None,
                getattr(
                    arguments,
                    WORKFLOW_EXPERIMENT_LIMIT_ATTRIBUTE,
                    None,
                ),
            ),
        )

    if action == WORKFLOW_PRODUCTION_ACTION:
        return show_workflow_production(
            cast(
                UUID,
                getattr(
                    arguments,
                    WORKFLOW_ID_ATTRIBUTE,
                ),
            )
        )

    if action == WORKFLOW_REVISIONS_ACTION:
        return list_workflow_revisions(
            cast(
                UUID,
                getattr(
                    arguments,
                    WORKFLOW_ID_ATTRIBUTE,
                ),
            ),
            limit=cast(
                int | None,
                getattr(
                    arguments,
                    WORKFLOW_REVISION_LIMIT_ATTRIBUTE,
                    None,
                ),
            ),
        )

    if action == WORKFLOW_INVOCATIONS_ACTION:
        return list_workflow_invocations(
            cast(
                UUID,
                getattr(
                    arguments,
                    WORKFLOW_ID_ATTRIBUTE,
                ),
            ),
            limit=cast(
                int | None,
                getattr(
                    arguments,
                    WORKFLOW_INVOCATION_LIMIT_ATTRIBUTE,
                    None,
                ),
            ),
        )

    if action == WORKFLOW_INVOKE_ACTION:
        input_file = _input_file(arguments)

        return invoke_workflow(
            workflow_id=cast(
                UUID,
                getattr(
                    arguments,
                    WORKFLOW_ID_ATTRIBUTE,
                ),
            ),
            payload=(
                input_file
                if input_file is not None
                else cast(
                    JsonValue,
                    getattr(
                        arguments,
                        WORKFLOW_INPUT_ATTRIBUTE,
                    ),
                )
            ),
            output=_output_format(arguments),
            idempotency_key=cast(
                str | None,
                getattr(arguments, WORKFLOW_IDEMPOTENCY_KEY_ATTRIBUTE, None),
            ),
            sensitivity=_sensitivity(arguments),
            **_agent(arguments),
        )

    if action == WORKFLOW_PROMOTE_ACTION:
        workflow_id = cast(
            UUID,
            getattr(
                arguments,
                WORKFLOW_ID_ATTRIBUTE,
            ),
        )

        return promote_workflow(
            workflow_id,
            experiment_id=cast(
                UUID | None,
                getattr(
                    arguments,
                    WORKFLOW_PROMOTE_EXPERIMENT_ATTRIBUTE,
                    None,
                ),
            ),
        )

    if action == WORKFLOW_ROLLBACK_ACTION:
        return rollback_workflow(
            cast(
                UUID,
                getattr(
                    arguments,
                    WORKFLOW_ID_ATTRIBUTE,
                ),
            ),
            to=cast(
                UUID | None,
                getattr(
                    arguments,
                    WORKFLOW_ROLLBACK_TO_ATTRIBUTE,
                    None,
                ),
            ),
        )

    if action == WORKFLOW_OPTIMIZE_ACTION:
        return optimize_workflow(
            workflow_id=cast(
                UUID,
                getattr(
                    arguments,
                    WORKFLOW_ID_ATTRIBUTE,
                ),
            ),
            benchmark_id=cast(
                UUID,
                getattr(
                    arguments,
                    WORKFLOW_BENCHMARK_ID_ATTRIBUTE,
                ),
            ),
            target_latency_seconds=cast(
                float,
                getattr(
                    arguments,
                    TARGET_LATENCY_ATTRIBUTE,
                ),
            ),
            target_cost_usd=cast(
                float,
                getattr(
                    arguments,
                    TARGET_COST_ATTRIBUTE,
                ),
            ),
            generations=cast(
                int,
                getattr(
                    arguments,
                    GENERATIONS_ATTRIBUTE,
                ),
            ),
        )

    return None


def _specification_revision(
    arguments: Namespace,
) -> int | None:
    """Return the requested imported revision number, if any."""

    return cast(
        int | None,
        getattr(
            arguments,
            WORKFLOW_SPECIFICATION_REVISION_ATTRIBUTE,
            None,
        ),
    )


def _input_file(
    arguments: Namespace,
) -> WorkflowInputFile | None:
    """Return the input file given to a workflow execution command, if any."""

    path = cast(
        Path | None,
        getattr(
            arguments,
            WORKFLOW_INPUT_FILE_ATTRIBUTE,
            None,
        ),
    )

    if path is None:
        return None

    return WorkflowInputFile(
        path=path,
        media_type=cast(
            str | None,
            getattr(
                arguments,
                WORKFLOW_INPUT_MEDIA_TYPE_ATTRIBUTE,
                None,
            ),
        ),
    )


def _budget(
    arguments: Namespace,
) -> dict[str, float]:
    """Return the budget a run was given, as the one argument naming it, or none (ADR 0164)."""

    budget = cast(float | None, getattr(arguments, WORKFLOW_BUDGET_ATTRIBUTE, None))

    return {} if budget is None else {"budget_usd": budget}


def _agent(
    arguments: Namespace,
) -> dict[str, UUID]:
    """Return the agent a run or invocation acts for, as the one argument naming it, or none."""

    agent_id = cast(UUID | None, getattr(arguments, WORKFLOW_AGENT_ATTRIBUTE, None))

    return {} if agent_id is None else {"agent_id": agent_id}


def _sensitivity(
    arguments: Namespace,
) -> Sensitivity | None:
    """Return the label given to a workflow execution command's input, if any (ADR 0123)."""

    return cast(
        Sensitivity | None,
        getattr(arguments, WORKFLOW_INPUT_SENSITIVITY_ATTRIBUTE, None),
    )


def _media_type_without_file(
    arguments: Namespace,
) -> bool:
    """Return whether a media type was given without an input file."""

    return (
        getattr(arguments, WORKFLOW_INPUT_MEDIA_TYPE_ATTRIBUTE, None) is not None
        and getattr(arguments, WORKFLOW_INPUT_FILE_ATTRIBUTE, None) is None
    )


def _run_input(
    arguments: Namespace,
) -> WorkflowRunInput | WorkflowInputFile | None:
    """Return the input supplied to a configured run, if any.

    An input file is returned as it is, to be resolved by the command. The
    JSON option is absent from the parsed arguments unless it was given, so a
    supplied JSON null is still input.
    """

    input_file = _input_file(arguments)

    if input_file is not None:
        return input_file

    if not hasattr(
        arguments,
        WORKFLOW_INPUT_ATTRIBUTE,
    ):
        return None

    return WorkflowRunInput(
        payload=cast(
            JsonValue,
            getattr(
                arguments,
                WORKFLOW_INPUT_ATTRIBUTE,
            ),
        )
    )


def _output_format(
    arguments: Namespace,
) -> WorkflowOutputFormat:
    """Return the requested output format of a workflow execution command."""

    return WorkflowOutputFormat(
        cast(
            str,
            getattr(
                arguments,
                WORKFLOW_OUTPUT_ATTRIBUTE,
            ),
        )
    )
