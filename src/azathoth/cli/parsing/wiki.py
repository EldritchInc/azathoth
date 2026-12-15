"""Wiki command-line parser construction (ADRs 0165, 0169 and 0170)."""

from __future__ import annotations

from argparse import ArgumentParser, ArgumentTypeError, _SubParsersAction
from datetime import datetime
from pathlib import Path
from typing import Final
from uuid import UUID

from azathoth.cli.parsing.common import sensitivity

WIKI_COMMAND: Final = "wiki"

WIKI_ACTION_ATTRIBUTE: Final = "wiki_action"

WIKI_SUBJECTS_ACTION: Final = "subjects"
WIKI_SHOW_ACTION: Final = "show"
WIKI_HISTORY_ACTION: Final = "history"
WIKI_SUBMISSIONS_ACTION: Final = "submissions"
WIKI_RECEIPT_ACTION: Final = "receipt"
WIKI_SUBMIT_ACTION: Final = "submit"
WIKI_GRANTS_ACTION: Final = "grants"
WIKI_GRANT_ACTION: Final = "grant"
WIKI_REVOKE_ACTION: Final = "revoke"
WIKI_PAGE_ACTION: Final = "page"
WIKI_TOPIC_ACTION: Final = "topic"
WIKI_JUDGE_ACTION: Final = "judge"
WIKI_WEIGHER_ACTION: Final = "weigher"
WIKI_RECALL_ACTION: Final = "recall"
WIKI_EMBEDDING_ACTION: Final = "embedding"

WIKI_ROLE_ACTION_ATTRIBUTE: Final = "wiki_role_action"

WIKI_ROLE_SHOW_ACTION: Final = "show"
WIKI_ROLE_SET_ACTION: Final = "set"
WIKI_ROLE_CLEAR_ACTION: Final = "clear"
WIKI_ROLE_RUN_ACTION: Final = "run"
WIKI_ROLE_WAITING_ACTION: Final = "waiting"

WIKI_EMBEDDING_ACTION_ATTRIBUTE: Final = "wiki_embedding_action"

WIKI_EMBEDDING_SHOW_ACTION: Final = "show"
WIKI_EMBEDDING_SET_ACTION: Final = "set"
WIKI_EMBEDDING_CLEAR_ACTION: Final = "clear"

WIKI_SUBJECT_ATTRIBUTE: Final = "wiki_subject"
WIKI_SCOPE_ATTRIBUTE: Final = "wiki_scope"
WIKI_AT_ATTRIBUTE: Final = "wiki_at"
WIKI_SUBMISSION_ATTRIBUTE: Final = "wiki_submission"
WIKI_DOCUMENT_ATTRIBUTE: Final = "wiki_document"
WIKI_SENSITIVITY_ATTRIBUTE: Final = "wiki_sensitivity"
WIKI_PRINCIPAL_ATTRIBUTE: Final = "wiki_principal"
WIKI_COMPARTMENT_ATTRIBUTE: Final = "wiki_compartment"
WIKI_OUTPUT_ATTRIBUTE: Final = "wiki_output"
WIKI_DEPTH_ATTRIBUTE: Final = "wiki_depth"
WIKI_WORKFLOW_ATTRIBUTE: Final = "wiki_workflow"
WIKI_JUDGE_MODELS_ATTRIBUTE: Final = "wiki_judge_models"
WIKI_DECISION_MODELS_ATTRIBUTE: Final = "wiki_decision_models"
WIKI_LIMIT_ATTRIBUTE: Final = "wiki_limit"
WIKI_RETRY_ATTRIBUTE: Final = "wiki_retry"
WIKI_REASONS_ATTRIBUTE: Final = "wiki_reasons"
WIKI_ASKED_ATTRIBUTE: Final = "wiki_asked"
WIKI_MODEL_ATTRIBUTE: Final = "wiki_model"

WIKI_RECALL_LIMIT: Final = 10
"""How many subjects `wiki recall` recalls when not told."""

WIKI_OUTPUT_FORMATS: Final = ("text", "json")
"""How a reading prints: as lines, or as the service API's value in JSON."""


def moment(
    text: str,
) -> datetime:
    """Read a time with its zone, such as 2026-12-08T13:00:00+00:00 or 2026-12-08T13:00Z.

    Raises:
        ArgumentTypeError: The text is not a time, or names no zone.
    """

    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ArgumentTypeError(f"{text!r} is not a time, such as 2026-12-08T13:00Z") from exc

    if parsed.utcoffset() is None:
        raise ArgumentTypeError(f"{text!r} names no time zone, such as Z or -05:00")

    return parsed


def _output(
    parser: ArgumentParser,
) -> None:
    parser.add_argument(
        "--output",
        dest=WIKI_OUTPUT_ATTRIBUTE,
        choices=WIKI_OUTPUT_FORMATS,
        default="text",
        help="Print lines, the default, or the service API's value as JSON.",
    )


def _subject(
    parser: ArgumentParser,
) -> None:
    parser.add_argument(
        WIKI_SUBJECT_ATTRIBUTE,
        type=UUID,
        metavar="SUBJECT_ID",
        help="The subject to read.",
    )


def _at(
    parser: ArgumentParser,
) -> None:
    parser.add_argument(
        "--at",
        dest=WIKI_AT_ATTRIBUTE,
        type=moment,
        metavar="TIME",
        help="Show what stood at this time, with its zone; now by default.",
    )


def _granted(
    parser: ArgumentParser,
) -> None:
    parser.add_argument(WIKI_PRINCIPAL_ATTRIBUTE, metavar="PRINCIPAL", help="Who is granted it.")
    parser.add_argument(
        WIKI_COMPARTMENT_ATTRIBUTE, metavar="COMPARTMENT", help="The compartment granted."
    )


def _pass(
    parser: ArgumentParser,
    does: str,
) -> None:
    """Add what a pass, or a look at what it would do, takes."""

    parser.add_argument(
        "--limit",
        dest=WIKI_LIMIT_ATTRIBUTE,
        type=int,
        metavar="COUNT",
        help=f"{does.capitalize()} at most this many; every one by default.",
    )
    parser.add_argument(
        "--retry",
        dest=WIKI_RETRY_ATTRIBUTE,
        action="store_true",
        help="Try again what this revision could not do before.",
    )
    _output(parser)


def _role(
    actions: _SubParsersAction[ArgumentParser],
    role: str,
    does: str,
) -> _SubParsersAction[ArgumentParser]:
    """Add the commands that show, set and clear the workflow named to one role (ADR 0169).

    Return the role's commands, for the ones only it has.
    """

    named = actions.add_parser(
        role, help=f"Show, set or clear the workflow that {does} the wiki, and its models."
    )
    role_actions = named.add_subparsers(dest=WIKI_ROLE_ACTION_ATTRIBUTE)

    _output(
        role_actions.add_parser(
            WIKI_ROLE_SHOW_ACTION, help=f"Show the workflow that {does} the wiki, and its models."
        )
    )

    setting = role_actions.add_parser(
        WIKI_ROLE_SET_ACTION,
        help=f"Name the workflow that {does} the wiki, and the models its runs may use.",
    )
    setting.add_argument(
        WIKI_WORKFLOW_ATTRIBUTE, type=UUID, metavar="WORKFLOW_ID", help="The workflow to name."
    )
    setting.add_argument(
        "--judge-model",
        dest=WIKI_JUDGE_MODELS_ATTRIBUTE,
        action="append",
        required=True,
        metavar="MODEL",
        help="A language model its runs may judge with, as provider/model; one or more.",
    )
    setting.add_argument(
        "--decision-model",
        dest=WIKI_DECISION_MODELS_ATTRIBUTE,
        action="append",
        required=True,
        metavar="MODEL",
        help="A decision model its runs may decide with, as provider/model; one or more.",
    )
    _output(setting)

    _output(
        role_actions.add_parser(
            WIKI_ROLE_CLEAR_ACTION, help=f"Name no workflow that {does} the wiki."
        )
    )

    return role_actions


def _embedding(
    actions: _SubParsersAction[ArgumentParser],
) -> None:
    """Add the commands that show, set and clear the wiki's embedding model (ADR 0170)."""

    embedding = actions.add_parser(
        WIKI_EMBEDDING_ACTION,
        help="Show, set or clear the embedding model the wiki recalls descriptions with.",
    )
    embedding_actions = embedding.add_subparsers(dest=WIKI_EMBEDDING_ACTION_ATTRIBUTE)

    _output(
        embedding_actions.add_parser(
            WIKI_EMBEDDING_SHOW_ACTION,
            help="Show the embedding model the wiki names, and every naming.",
        )
    )

    setting = embedding_actions.add_parser(
        WIKI_EMBEDDING_SET_ACTION,
        help="Name the embedding model the wiki recalls descriptions with.",
    )
    setting.add_argument(
        WIKI_MODEL_ATTRIBUTE,
        metavar="MODEL",
        help="An embedding model served and authorized, as provider/model.",
    )
    _output(setting)

    _output(
        embedding_actions.add_parser(
            WIKI_EMBEDDING_CLEAR_ACTION,
            help="Name no embedding model, so descriptions are recalled by shared words.",
        )
    )


def add_wiki_parser(
    commands: _SubParsersAction[ArgumentParser],
) -> None:
    """Add the wiki commands to the Azathoth parser."""

    wiki_parser = commands.add_parser(
        WIKI_COMMAND,
        help="Read, submit to and grant compartments of this instance's wiki (ADR 0165).",
    )

    actions = wiki_parser.add_subparsers(dest=WIKI_ACTION_ATTRIBUTE)

    _output(actions.add_parser(WIKI_SUBJECTS_ACTION, help="List every subject the wiki keeps."))

    show = actions.add_parser(
        WIKI_SHOW_ACTION, help="Show what stands for a subject, read in every compartment."
    )
    _subject(show)
    show.add_argument(
        "--scope",
        dest=WIKI_SCOPE_ATTRIBUTE,
        default="",
        metavar="SCOPE",
        help="The scope to read; the whole subject by default.",
    )
    _at(show)
    _output(show)

    page = actions.add_parser(
        WIKI_PAGE_ACTION,
        help="Show a subject's page: its claims, links and topics, and a summary (ADR 0167).",
    )
    _subject(page)
    _at(page)
    _output(page)

    recall = actions.add_parser(
        WIKI_RECALL_ACTION,
        help="Recall subjects by a name or a description, and how far each claim may be "
        "trusted (ADR 0170).",
    )
    recall.add_argument(
        WIKI_ASKED_ATTRIBUTE,
        metavar="ASKED",
        help="A subject's name or alias, or words describing it.",
    )
    recall.add_argument(
        "--limit",
        dest=WIKI_LIMIT_ATTRIBUTE,
        type=int,
        default=WIKI_RECALL_LIMIT,
        metavar="COUNT",
        help=f"Recall at most this many subjects, 1 to 50; {WIKI_RECALL_LIMIT} by default.",
    )
    _at(recall)
    _output(recall)

    topic = actions.add_parser(
        WIKI_TOPIC_ACTION,
        help="Show the topics a subject is in and the subjects in it (ADR 0167).",
    )
    _subject(topic)
    topic.add_argument(
        "--depth",
        dest=WIKI_DEPTH_ATTRIBUTE,
        type=int,
        default=1,
        metavar="LEVELS",
        help="How many levels of topics to walk, 1 to 8; 1 by default.",
    )
    _at(topic)
    _output(topic)

    _subject(
        actions.add_parser(
            WIKI_HISTORY_ACTION, help="List every claim accepted of a subject, and its end."
        )
    )
    _subject(
        actions.add_parser(
            WIKI_SUBMISSIONS_ACTION, help="List every submission naming a subject, and its state."
        )
    )

    receipt = actions.add_parser(WIKI_RECEIPT_ACTION, help="Show where a submission stands.")
    receipt.add_argument(
        WIKI_SUBMISSION_ATTRIBUTE,
        type=UUID,
        metavar="SUBMISSION_ID",
        help="The submission to ask after.",
    )
    receipt.add_argument(
        "--no-reasons",
        dest=WIKI_REASONS_ATTRIBUTE,
        action="store_false",
        help="Withhold the verdict, showing its decision only (ADR 0169).",
    )
    _output(receipt)

    submit = actions.add_parser(
        WIKI_SUBMIT_ACTION, help="Submit claims and their evidence; it waits for the judge."
    )
    submit.add_argument(
        WIKI_DOCUMENT_ATTRIBUTE,
        type=Path,
        metavar="FILE",
        help="A JSON file holding one submission.",
    )
    submit.add_argument(
        "--sensitivity",
        dest=WIKI_SENSITIVITY_ATTRIBUTE,
        type=sensitivity,
        metavar="LABEL",
        help="Label the evidence public, internal or restricted (ADR 0123).",
    )

    grants = actions.add_parser(
        WIKI_GRANTS_ACTION, help="List the compartments granted each principal."
    )
    grants.add_argument(
        "--principal",
        dest=WIKI_PRINCIPAL_ATTRIBUTE,
        metavar="PRINCIPAL",
        help="List only this principal's grants.",
    )
    _output(grants)

    _granted(
        actions.add_parser(
            WIKI_GRANT_ACTION, help="Grant a principal a compartment their runs read."
        )
    )
    _granted(
        actions.add_parser(WIKI_REVOKE_ACTION, help="Revoke a compartment granted a principal.")
    )
    judging = _role(actions, WIKI_JUDGE_ACTION, "judges")
    _pass(
        judging.add_parser(
            WIKI_ROLE_RUN_ACTION,
            help="Run the judge on what waits, oldest first, and keep its verdicts (ADR 0169).",
        ),
        "judge",
    )
    _pass(
        judging.add_parser(
            WIKI_ROLE_WAITING_ACTION,
            help="Show what a pass of the judge would judge next, running nothing.",
        ),
        "judge",
    )
    weighing = _role(actions, WIKI_WEIGHER_ACTION, "weighs")
    _pass(
        weighing.add_parser(
            WIKI_ROLE_RUN_ACTION,
            help="Run the weigher on the claims due a weight and keep its weights (ADR 0169).",
        ),
        "weigh",
    )
    _pass(
        weighing.add_parser(
            WIKI_ROLE_WAITING_ACTION,
            help="Show which claims a pass of the weigher would weigh next, running nothing.",
        ),
        "weigh",
    )
    _embedding(actions)


__all__ = [
    "WIKI_ACTION_ATTRIBUTE",
    "WIKI_ASKED_ATTRIBUTE",
    "WIKI_AT_ATTRIBUTE",
    "WIKI_COMMAND",
    "WIKI_COMPARTMENT_ATTRIBUTE",
    "WIKI_DECISION_MODELS_ATTRIBUTE",
    "WIKI_DEPTH_ATTRIBUTE",
    "WIKI_DOCUMENT_ATTRIBUTE",
    "WIKI_EMBEDDING_ACTION",
    "WIKI_EMBEDDING_ACTION_ATTRIBUTE",
    "WIKI_EMBEDDING_CLEAR_ACTION",
    "WIKI_EMBEDDING_SET_ACTION",
    "WIKI_EMBEDDING_SHOW_ACTION",
    "WIKI_GRANTS_ACTION",
    "WIKI_GRANT_ACTION",
    "WIKI_HISTORY_ACTION",
    "WIKI_JUDGE_ACTION",
    "WIKI_JUDGE_MODELS_ATTRIBUTE",
    "WIKI_LIMIT_ATTRIBUTE",
    "WIKI_MODEL_ATTRIBUTE",
    "WIKI_OUTPUT_ATTRIBUTE",
    "WIKI_OUTPUT_FORMATS",
    "WIKI_PAGE_ACTION",
    "WIKI_PRINCIPAL_ATTRIBUTE",
    "WIKI_REASONS_ATTRIBUTE",
    "WIKI_RECALL_ACTION",
    "WIKI_RECALL_LIMIT",
    "WIKI_RECEIPT_ACTION",
    "WIKI_REVOKE_ACTION",
    "WIKI_ROLE_ACTION_ATTRIBUTE",
    "WIKI_RETRY_ATTRIBUTE",
    "WIKI_ROLE_CLEAR_ACTION",
    "WIKI_ROLE_RUN_ACTION",
    "WIKI_ROLE_SET_ACTION",
    "WIKI_ROLE_SHOW_ACTION",
    "WIKI_ROLE_WAITING_ACTION",
    "WIKI_SCOPE_ATTRIBUTE",
    "WIKI_SENSITIVITY_ATTRIBUTE",
    "WIKI_SHOW_ACTION",
    "WIKI_SUBJECTS_ACTION",
    "WIKI_SUBJECT_ATTRIBUTE",
    "WIKI_SUBMISSIONS_ACTION",
    "WIKI_SUBMISSION_ATTRIBUTE",
    "WIKI_SUBMIT_ACTION",
    "WIKI_TOPIC_ACTION",
    "WIKI_WEIGHER_ACTION",
    "WIKI_WORKFLOW_ATTRIBUTE",
    "add_wiki_parser",
    "moment",
]
