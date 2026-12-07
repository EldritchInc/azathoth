"""Run command-line parser construction."""

from __future__ import annotations

from argparse import ArgumentParser, ArgumentTypeError, _SubParsersAction
from datetime import UTC, date, datetime
from uuid import UUID

from azathoth.cli.output_format import DEFAULT_WORKFLOW_OUTPUT_FORMAT, WorkflowOutputFormat
from azathoth.cli.parsing.common import json_value, positive_integer
from azathoth.workflows.run_compaction import DEFAULT_BATCH_SIZE

RUN_COMMAND = "run"

RUN_ACTION_ATTRIBUTE = "run_action"

RUN_ANNOTATIONS_ACTION = "annotations"
RUN_CHILDREN_ACTION = "children"
RUN_COMPACT_ACTION = "compact"
RUN_PRUNE_ACTION = "prune"
RUN_FEEDBACK_ACTION = "feedback"
RUN_INTERRUPTED_ACTION = "interrupted"
RUN_RESUME_ACTION = "resume"
RUN_SHOW_ACTION = "show"

RUN_ID_ATTRIBUTE = "run_id"
RUN_COMPACT_BATCH_SIZE_ATTRIBUTE = "run_compact_batch_size"
RUN_PRUNE_BEFORE_ATTRIBUTE = "run_prune_before"
RUN_PRUNE_DRY_RUN_ATTRIBUTE = "run_prune_dry_run"
RUN_FEEDBACK_CORRECTED_OUTPUT_ATTRIBUTE = "run_feedback_corrected_output"
RUN_FEEDBACK_DISPOSITION_ATTRIBUTE = "run_feedback_disposition"
RUN_FEEDBACK_REASON_ATTRIBUTE = "run_feedback_reason"
RUN_OUTPUT_ATTRIBUTE = "run_output"
RUN_WORKFLOW_ID_ATTRIBUTE = "run_workflow_id"

RUN_FEEDBACK_GOOD = "good"
RUN_FEEDBACK_BAD = "bad"


def moment(
    value: str,
) -> datetime:
    """Parse a date, its midnight in UTC, or an ISO 8601 time, in UTC when it names no offset."""

    try:
        if len(value) == len("2026-11-01"):
            return datetime.combine(date.fromisoformat(value), datetime.min.time(), tzinfo=UTC)

        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ArgumentTypeError(
            "Expected a date, such as 2026-11-01, or a time, such as "
            f"2026-11-01T09:00:00-05:00, not {value!r}."
        ) from exc

    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def add_run_parser(
    commands: _SubParsersAction[ArgumentParser],
) -> None:
    """Add persisted workflow run commands to the Azathoth parser."""

    run_parser = commands.add_parser(
        RUN_COMMAND,
        help="Inspect, judge and resume workflow runs.",
    )

    run_actions = run_parser.add_subparsers(
        dest=RUN_ACTION_ATTRIBUTE,
    )

    run_show_parser = run_actions.add_parser(
        RUN_SHOW_ACTION,
        help="Show one persisted workflow run with step evidence and resources.",
    )

    run_show_parser.add_argument(
        RUN_ID_ATTRIBUTE,
        type=UUID,
        metavar="RUN_ID",
        help="Workflow run UUID to inspect.",
    )

    run_annotations_parser = run_actions.add_parser(
        RUN_ANNOTATIONS_ACTION,
        help="Print every verified citation a run's cited steps kept, as W3C Web Annotations.",
    )

    run_annotations_parser.add_argument(
        RUN_ID_ATTRIBUTE,
        type=UUID,
        metavar="RUN_ID",
        help="Workflow run UUID whose citations to export.",
    )

    run_children_parser = run_actions.add_parser(
        RUN_CHILDREN_ACTION,
        help="List the runs a run's steps started, with each one's status.",
    )

    run_children_parser.add_argument(
        RUN_ID_ATTRIBUTE,
        type=UUID,
        metavar="RUN_ID",
        help="Workflow run UUID whose children to list.",
    )

    run_interrupted_parser = run_actions.add_parser(
        RUN_INTERRUPTED_ACTION,
        help="List a workflow's runs that started and never finished, and how to resume each.",
    )

    run_interrupted_parser.add_argument(
        RUN_WORKFLOW_ID_ATTRIBUTE,
        type=UUID,
        metavar="WORKFLOW_ID",
        help="Workflow UUID whose interrupted runs to list.",
    )

    run_resume_parser = run_actions.add_parser(
        RUN_RESUME_ACTION,
        help="Resume an interrupted configured run where it stopped.",
    )

    run_resume_parser.add_argument(
        RUN_ID_ATTRIBUTE,
        type=UUID,
        metavar="RUN_ID",
        help="Workflow run UUID to resume.",
    )

    run_resume_parser.add_argument(
        "--output",
        dest=RUN_OUTPUT_ATTRIBUTE,
        choices=tuple(output_format.value for output_format in WorkflowOutputFormat),
        default=DEFAULT_WORKFLOW_OUTPUT_FORMAT.value,
        help=(
            "Output format: jsonl streams step records and a terminal record "
            "(default), text prints the human-readable report, result prints "
            "only the result as JSON."
        ),
    )

    run_compact_parser = run_actions.add_parser(
        RUN_COMPACT_ACTION,
        help="Store once every run and journal this machine's database recorded before 1.8.",
    )

    run_compact_parser.add_argument(
        "--batch-size",
        dest=RUN_COMPACT_BATCH_SIZE_ATTRIBUTE,
        type=positive_integer,
        default=DEFAULT_BATCH_SIZE,
        metavar="COUNT",
        help=f"How many runs, or journals, each batch rewrites (default {DEFAULT_BATCH_SIZE}).",
    )

    run_prune_parser = run_actions.add_parser(
        RUN_PRUNE_ACTION,
        help="Remove the runs that finished before a date and that nothing still needs.",
    )

    run_prune_parser.add_argument(
        "--before",
        dest=RUN_PRUNE_BEFORE_ATTRIBUTE,
        type=moment,
        required=True,
        metavar="DATE_OR_TIME",
        help=(
            "Remove runs that finished before this: a date, its midnight in UTC, or an "
            "ISO 8601 time, in UTC when it names no offset."
        ),
    )

    run_prune_parser.add_argument(
        "--dry-run",
        dest=RUN_PRUNE_DRY_RUN_ATTRIBUTE,
        action="store_true",
        help="Say what would be removed and kept, and remove nothing.",
    )

    run_feedback_parser = run_actions.add_parser(
        RUN_FEEDBACK_ACTION,
        help="Record one good or bad judgment about a persisted workflow run.",
    )

    run_feedback_parser.add_argument(
        RUN_ID_ATTRIBUTE,
        type=UUID,
        metavar="RUN_ID",
        help="Workflow run UUID to judge.",
    )

    disposition = run_feedback_parser.add_mutually_exclusive_group(
        required=True,
    )

    disposition.add_argument(
        "--good",
        dest=RUN_FEEDBACK_DISPOSITION_ATTRIBUTE,
        action="store_const",
        const=RUN_FEEDBACK_GOOD,
        help="Judge the run as good.",
    )

    disposition.add_argument(
        "--bad",
        dest=RUN_FEEDBACK_DISPOSITION_ATTRIBUTE,
        action="store_const",
        const=RUN_FEEDBACK_BAD,
        help="Judge the run as bad. Requires --reason.",
    )

    run_feedback_parser.add_argument(
        "--reason",
        dest=RUN_FEEDBACK_REASON_ATTRIBUTE,
        default=None,
        metavar="TEXT",
        help="Why the run was judged this way.",
    )

    run_feedback_parser.add_argument(
        "--corrected-output",
        dest=RUN_FEEDBACK_CORRECTED_OUTPUT_ATTRIBUTE,
        type=json_value,
        default=None,
        metavar="JSON",
        help="What the run should have produced, as JSON. Only with --bad.",
    )
