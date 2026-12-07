"""Run command dispatch for the Azathoth CLI."""

from argparse import Namespace
from collections.abc import Callable
from datetime import datetime
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from azathoth.cli.output_format import WorkflowOutputFormat
from azathoth.cli.parsing import (
    RUN_ACTION_ATTRIBUTE,
    RUN_ANNOTATIONS_ACTION,
    RUN_CHILDREN_ACTION,
    RUN_COMPACT_ACTION,
    RUN_COMPACT_BATCH_SIZE_ATTRIBUTE,
    RUN_FEEDBACK_ACTION,
    RUN_FEEDBACK_CORRECTED_OUTPUT_ATTRIBUTE,
    RUN_FEEDBACK_DISPOSITION_ATTRIBUTE,
    RUN_FEEDBACK_REASON_ATTRIBUTE,
    RUN_ID_ATTRIBUTE,
    RUN_INTERRUPTED_ACTION,
    RUN_OUTPUT_ATTRIBUTE,
    RUN_PRUNE_ACTION,
    RUN_PRUNE_BEFORE_ATTRIBUTE,
    RUN_PRUNE_DRY_RUN_ATTRIBUTE,
    RUN_RESUME_ACTION,
    RUN_SHOW_ACTION,
    RUN_WORKFLOW_ID_ATTRIBUTE,
)
from azathoth.workflows import WorkflowRunFeedbackDisposition

RunFeedbackHandler = Callable[..., int]
RunIdentifierHandler = Callable[[UUID], int]
RunResumeHandler = Callable[..., int]
RunCompactHandler = Callable[..., int]
RunPruneHandler = Callable[..., int]


def dispatch_run_command(
    arguments: Namespace,
    *,
    record_run_feedback: RunFeedbackHandler,
    show_run: RunIdentifierHandler,
    resume_run: RunResumeHandler,
    list_run_children: RunIdentifierHandler,
    export_run_annotations: RunIdentifierHandler,
    list_interrupted_runs: RunIdentifierHandler,
    compact_runs: RunCompactHandler,
    prune_runs: RunPruneHandler,
) -> int | None:
    """Dispatch one parsed run command."""

    action = cast(
        str | None,
        getattr(
            arguments,
            RUN_ACTION_ATTRIBUTE,
            None,
        ),
    )

    if action == RUN_SHOW_ACTION:
        return show_run(
            cast(
                UUID,
                getattr(
                    arguments,
                    RUN_ID_ATTRIBUTE,
                ),
            )
        )

    if action == RUN_ANNOTATIONS_ACTION:
        return export_run_annotations(cast(UUID, getattr(arguments, RUN_ID_ATTRIBUTE)))

    if action == RUN_CHILDREN_ACTION:
        return list_run_children(cast(UUID, getattr(arguments, RUN_ID_ATTRIBUTE)))

    if action == RUN_INTERRUPTED_ACTION:
        return list_interrupted_runs(cast(UUID, getattr(arguments, RUN_WORKFLOW_ID_ATTRIBUTE)))

    if action == RUN_COMPACT_ACTION:
        return compact_runs(
            batch_size=cast(int, getattr(arguments, RUN_COMPACT_BATCH_SIZE_ATTRIBUTE))
        )

    if action == RUN_PRUNE_ACTION:
        return prune_runs(
            before=cast(datetime, getattr(arguments, RUN_PRUNE_BEFORE_ATTRIBUTE)),
            dry_run=cast(bool, getattr(arguments, RUN_PRUNE_DRY_RUN_ATTRIBUTE)),
        )

    if action == RUN_RESUME_ACTION:
        return resume_run(
            cast(UUID, getattr(arguments, RUN_ID_ATTRIBUTE)),
            output=WorkflowOutputFormat(cast(str, getattr(arguments, RUN_OUTPUT_ATTRIBUTE))),
        )

    if action == RUN_FEEDBACK_ACTION:
        return record_run_feedback(
            cast(
                UUID,
                getattr(
                    arguments,
                    RUN_ID_ATTRIBUTE,
                ),
            ),
            disposition=WorkflowRunFeedbackDisposition(
                cast(
                    str,
                    getattr(
                        arguments,
                        RUN_FEEDBACK_DISPOSITION_ATTRIBUTE,
                    ),
                )
            ),
            reason=cast(
                str | None,
                getattr(
                    arguments,
                    RUN_FEEDBACK_REASON_ATTRIBUTE,
                    None,
                ),
            ),
            corrected_output=cast(
                JsonValue,
                getattr(
                    arguments,
                    RUN_FEEDBACK_CORRECTED_OUTPUT_ATTRIBUTE,
                    None,
                ),
            ),
        )

    return None
