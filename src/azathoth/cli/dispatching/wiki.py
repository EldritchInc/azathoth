"""Wiki command dispatch for the Azathoth CLI (ADRs 0165 and 0169)."""

from argparse import Namespace
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import cast
from uuid import UUID

from azathoth.cli.parsing.wiki import (
    WIKI_ACTION_ATTRIBUTE,
    WIKI_AT_ATTRIBUTE,
    WIKI_COMPARTMENT_ATTRIBUTE,
    WIKI_DECISION_MODELS_ATTRIBUTE,
    WIKI_DEPTH_ATTRIBUTE,
    WIKI_DOCUMENT_ATTRIBUTE,
    WIKI_GRANT_ACTION,
    WIKI_GRANTS_ACTION,
    WIKI_HISTORY_ACTION,
    WIKI_JUDGE_ACTION,
    WIKI_JUDGE_MODELS_ATTRIBUTE,
    WIKI_LIMIT_ATTRIBUTE,
    WIKI_OUTPUT_ATTRIBUTE,
    WIKI_PAGE_ACTION,
    WIKI_PRINCIPAL_ATTRIBUTE,
    WIKI_REASONS_ATTRIBUTE,
    WIKI_RECEIPT_ACTION,
    WIKI_RETRY_ATTRIBUTE,
    WIKI_REVOKE_ACTION,
    WIKI_ROLE_ACTION_ATTRIBUTE,
    WIKI_ROLE_CLEAR_ACTION,
    WIKI_ROLE_RUN_ACTION,
    WIKI_ROLE_SET_ACTION,
    WIKI_ROLE_SHOW_ACTION,
    WIKI_ROLE_WAITING_ACTION,
    WIKI_SCOPE_ATTRIBUTE,
    WIKI_SENSITIVITY_ATTRIBUTE,
    WIKI_SHOW_ACTION,
    WIKI_SUBJECT_ATTRIBUTE,
    WIKI_SUBJECTS_ACTION,
    WIKI_SUBMISSION_ATTRIBUTE,
    WIKI_SUBMISSIONS_ACTION,
    WIKI_SUBMIT_ACTION,
    WIKI_TOPIC_ACTION,
    WIKI_WEIGHER_ACTION,
    WIKI_WORKFLOW_ATTRIBUTE,
)
from azathoth.sensitivity import Sensitivity
from azathoth.wiki import WikiRole


@dataclass(frozen=True)
class WikiHandlers:
    """What each wiki command runs, returning its exit code."""

    subjects: Callable[[str], int]
    show: Callable[[UUID, str, datetime | None, str], int]
    history: Callable[[UUID], int]
    submissions: Callable[[UUID], int]
    receipt: Callable[[UUID, bool, str], int]
    submit: Callable[[Path, Sensitivity | None], int]
    grants: Callable[[str | None, str], int]
    grant: Callable[[str, str], int]
    revoke: Callable[[str, str], int]
    page: Callable[[UUID, datetime | None, str], int]
    topic: Callable[[UUID, int, datetime | None, str], int]
    workflow: Callable[[WikiRole, str], int]
    set_workflow: Callable[[WikiRole, UUID, tuple[str, ...], tuple[str, ...], str], int]
    clear_workflow: Callable[[WikiRole, str], int]
    judge: Callable[[int | None, bool, str], int]
    weigh: Callable[[int | None, bool, str], int]
    waiting: Callable[[WikiRole, int | None, bool, str], int]


def dispatch_wiki_command(
    arguments: Namespace,
    *,
    handlers: WikiHandlers,
) -> int | None:
    """Dispatch one parsed wiki command; None when it names no action."""

    action = cast(str | None, getattr(arguments, WIKI_ACTION_ATTRIBUTE, None))
    output = cast(str, getattr(arguments, WIKI_OUTPUT_ATTRIBUTE, "text"))

    if action == WIKI_SUBJECTS_ACTION:
        return handlers.subjects(output)

    if action == WIKI_SHOW_ACTION:
        return handlers.show(
            cast(UUID, getattr(arguments, WIKI_SUBJECT_ATTRIBUTE)),
            cast(str, getattr(arguments, WIKI_SCOPE_ATTRIBUTE)),
            cast(datetime | None, getattr(arguments, WIKI_AT_ATTRIBUTE)),
            output,
        )

    if action == WIKI_PAGE_ACTION:
        return handlers.page(
            cast(UUID, getattr(arguments, WIKI_SUBJECT_ATTRIBUTE)),
            cast(datetime | None, getattr(arguments, WIKI_AT_ATTRIBUTE)),
            output,
        )

    if action == WIKI_TOPIC_ACTION:
        return handlers.topic(
            cast(UUID, getattr(arguments, WIKI_SUBJECT_ATTRIBUTE)),
            cast(int, getattr(arguments, WIKI_DEPTH_ATTRIBUTE)),
            cast(datetime | None, getattr(arguments, WIKI_AT_ATTRIBUTE)),
            output,
        )

    if action == WIKI_HISTORY_ACTION:
        return handlers.history(cast(UUID, getattr(arguments, WIKI_SUBJECT_ATTRIBUTE)))

    if action == WIKI_SUBMISSIONS_ACTION:
        return handlers.submissions(cast(UUID, getattr(arguments, WIKI_SUBJECT_ATTRIBUTE)))

    if action == WIKI_RECEIPT_ACTION:
        return handlers.receipt(
            cast(UUID, getattr(arguments, WIKI_SUBMISSION_ATTRIBUTE)),
            cast(bool, getattr(arguments, WIKI_REASONS_ATTRIBUTE)),
            output,
        )

    if action == WIKI_SUBMIT_ACTION:
        return handlers.submit(
            cast(Path, getattr(arguments, WIKI_DOCUMENT_ATTRIBUTE)),
            cast(Sensitivity | None, getattr(arguments, WIKI_SENSITIVITY_ATTRIBUTE)),
        )

    if action == WIKI_GRANTS_ACTION:
        return handlers.grants(
            cast(str | None, getattr(arguments, WIKI_PRINCIPAL_ATTRIBUTE)), output
        )

    if action in (WIKI_GRANT_ACTION, WIKI_REVOKE_ACTION):
        granted = (
            cast(str, getattr(arguments, WIKI_PRINCIPAL_ATTRIBUTE)),
            cast(str, getattr(arguments, WIKI_COMPARTMENT_ATTRIBUTE)),
        )

        return (
            handlers.grant(*granted) if action == WIKI_GRANT_ACTION else handlers.revoke(*granted)
        )

    if action in (WIKI_JUDGE_ACTION, WIKI_WEIGHER_ACTION):
        return _dispatch_role(arguments, WikiRole(action), output, handlers)

    return None


def _dispatch_role(
    arguments: Namespace,
    role: WikiRole,
    output: str,
    handlers: WikiHandlers,
) -> int | None:
    """Dispatch one command of `wiki judge` or `wiki weigher`; None when it names no action."""

    action = cast(str | None, getattr(arguments, WIKI_ROLE_ACTION_ATTRIBUTE, None))

    if action == WIKI_ROLE_SHOW_ACTION:
        return handlers.workflow(role, output)

    if action == WIKI_ROLE_SET_ACTION:
        return handlers.set_workflow(
            role,
            cast(UUID, getattr(arguments, WIKI_WORKFLOW_ATTRIBUTE)),
            tuple(cast(list[str], getattr(arguments, WIKI_JUDGE_MODELS_ATTRIBUTE))),
            tuple(cast(list[str], getattr(arguments, WIKI_DECISION_MODELS_ATTRIBUTE))),
            output,
        )

    if action == WIKI_ROLE_CLEAR_ACTION:
        return handlers.clear_workflow(role, output)

    if action not in (WIKI_ROLE_RUN_ACTION, WIKI_ROLE_WAITING_ACTION):
        return None

    limit = cast(int | None, getattr(arguments, WIKI_LIMIT_ATTRIBUTE))
    retry = cast(bool, getattr(arguments, WIKI_RETRY_ATTRIBUTE))

    if action == WIKI_ROLE_WAITING_ACTION:
        return handlers.waiting(role, limit, retry, output)

    run = handlers.judge if role == WikiRole.JUDGE else handlers.weigh

    return run(limit, retry, output)


__all__ = [
    "WikiHandlers",
    "dispatch_wiki_command",
]
