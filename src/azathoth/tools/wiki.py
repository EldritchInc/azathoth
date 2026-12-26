"""Wiki tools: a step submits to, asks after and reads the wiki, in process (ADR 0165).

A wiki implementation names one of the engine's operations: `submit`,
`receipt`, `read`, `page` (ADR 0167) or `recall` (ADR 0170). It runs only in
a step of a run, as that step, so what it writes goes where the step's tree
writes, keyed by the step's attempt, and as the tree's caller. The wiki used
is the one made current inside `providing_wiki`; otherwise, the one
Azathoth's own environment configures.

`page` and `recall` say what they read, as a step's declared reads are
recorded: its kind, target, the wiki's revision and the digest of what the
step was shown (ADR 0172).
"""

import asyncio
import importlib
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Final
from uuid import UUID

from pydantic import JsonValue, ValidationError

from azathoth.context import active_step_lineage
from azathoth.tools.context import read_record
from azathoth.tools.exceptions import ToolExecutionError, UnsupportedToolRuntimeError
from azathoth.tools.implementation import (
    WIKI_PAGE_OPERATION,
    WIKI_READ_OPERATION,
    WIKI_RECALL_OPERATION,
    WIKI_RECEIPT_OPERATION,
    WIKI_SUBMIT_OPERATION,
    WIKI_TOOL_RUNTIME,
    ToolImplementation,
)
from azathoth.wiki import (
    Submission,
    WikiAccess,
    WikiConflictError,
    WikiSubmissionError,
    render_summary,
)

ENVIRONMENT_WIKI_MODULE: Final = "azathoth.cli.wiki"
"""The module that opens the wiki Azathoth's environment configures."""

_ACTIVE: ContextVar[WikiAccess | None] = ContextVar("azathoth_active_wiki", default=None)


def active_wiki() -> WikiAccess | None:
    """Return the wiki made current for the running work, if any."""

    return _ACTIVE.get()


@contextmanager
def providing_wiki(
    access: WikiAccess,
) -> Iterator[WikiAccess]:
    """Reach this wiki for the work inside the block; the previous one is restored afterwards."""

    token = _ACTIVE.set(access)

    try:
        yield access
    finally:
        _ACTIVE.reset(token)


def environment_wiki() -> WikiAccess:
    """Return the wiki Azathoth's own environment configures.

    It is opened by the command line, which tools never import, so the
    module is found by name the first time it is needed.
    """

    module = importlib.import_module(ENVIRONMENT_WIKI_MODULE)
    access: WikiAccess = module.environment_wiki()

    return access


def _uuid(
    implementation: ToolImplementation,
    value: JsonValue,
    name: str,
) -> UUID:
    """Return an input as an ID.

    Raises:
        ToolExecutionError: It is not one.
    """

    try:
        return UUID(str(value))
    except ValueError as exc:
        raise ToolExecutionError(
            f"Tool implementation {implementation.id} was given {name} {value!r}, which is "
            "not an ID."
        ) from exc


class WikiToolExecutor:
    """Execute wiki tool implementations: the step's submissions, receipts and reads."""

    def __init__(
        self,
        access: WikiAccess | None = None,
    ) -> None:
        self._access = access

    async def execute(
        self,
        implementation: ToolImplementation,
        inputs: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        """Run the operation the implementation names, as the running step.

        Raises:
            UnsupportedToolRuntimeError: The implementation is not a wiki
                implementation.
            ToolExecutionError: No step is running, the inputs are not what
                the operation takes, or the wiki refused the submission.
        """

        if implementation.runtime != WIKI_TOOL_RUNTIME:
            raise UnsupportedToolRuntimeError("WikiToolExecutor only supports the 'wiki' runtime.")

        step = active_step_lineage()

        if step is None:
            raise ToolExecutionError(
                f"Tool implementation {implementation.id} reaches the wiki only from a step "
                "of a run."
            )

        access = self._access or active_wiki() or environment_wiki()

        if implementation.entrypoint == WIKI_SUBMIT_OPERATION:
            try:
                submission = Submission.model_validate(inputs.get("submission"))
            except ValidationError as exc:
                raise ToolExecutionError(
                    f"Tool implementation {implementation.id} was given no submission: "
                    f"{exc.errors()[0]['msg']}."
                ) from exc

            position = inputs.get("position", 0)

            if isinstance(position, bool) or not isinstance(position, int) or position < 0:
                raise ToolExecutionError(
                    f"Tool implementation {implementation.id} was given position "
                    f"{position!r}; a position is a whole number of 0 or more."
                )

            try:
                receipt = await asyncio.to_thread(
                    access.submit, submission, step=step, position=position
                )
            except (WikiSubmissionError, WikiConflictError) as exc:
                raise ToolExecutionError(str(exc)) from exc

            return {"receipt": receipt.model_dump(mode="json", exclude_none=True)}

        if implementation.entrypoint == WIKI_RECEIPT_OPERATION:
            submission_id = _uuid(implementation, inputs.get("submission_id"), "submission_id")
            found = await asyncio.to_thread(access.receipt, submission_id, step=step)

            return {
                "receipt": None
                if found is None
                else found.model_dump(mode="json", exclude_none=True)
            }

        if implementation.entrypoint == WIKI_READ_OPERATION:
            subject_id = _uuid(implementation, inputs.get("subject_id"), "subject_id")
            scope = inputs.get("scope", "")

            if not isinstance(scope, str):
                raise ToolExecutionError(
                    f"Tool implementation {implementation.id} was given scope {scope!r}; a "
                    "scope is text."
                )

            reading = await asyncio.to_thread(access.read, subject_id, scope=scope, step=step)

            return {"reading": reading.model_dump(mode="json", exclude_none=True)}

        if implementation.entrypoint == WIKI_PAGE_OPERATION:
            subject_id = _uuid(implementation, inputs.get("subject_id"), "subject_id")
            page = await asyncio.to_thread(access.page, subject_id, step=step)
            revision = await asyncio.to_thread(access.revision)
            summary = render_summary(page)

            return {
                "page": page.model_dump(mode="json", exclude_none=True),
                "summary": summary,
                "read": read_record("page", str(subject_id), revision=revision, shown=summary),
            }

        if implementation.entrypoint == WIKI_RECALL_OPERATION:
            asked = inputs.get("asked")
            limit = inputs.get("limit", 10)

            if not isinstance(asked, str):
                raise ToolExecutionError(
                    f"Tool implementation {implementation.id} was given asked {asked!r}; what "
                    "a recall asks by is text."
                )

            if isinstance(limit, bool) or not isinstance(limit, int):
                raise ToolExecutionError(
                    f"Tool implementation {implementation.id} was given limit {limit!r}; a "
                    "limit is a whole number."
                )

            try:
                answer = await asyncio.to_thread(access.recall, asked, step=step, limit=limit)
            except ValueError as exc:
                raise ToolExecutionError(str(exc)) from exc

            shown = answer.model_dump(mode="json", exclude_none=True)

            return {
                "answer": shown,
                "read": read_record("recall", asked, revision=answer.revision, shown=shown),
            }

        raise ToolExecutionError(
            f"Tool implementation {implementation.id} names operation "
            f"{implementation.entrypoint!r}, which Azathoth does not run."
        )

    def replay_reads(
        self,
        implementation: ToolImplementation,
    ) -> JsonValue:
        """Return what a read of the wiki by the running step reads at (ADR 0177).

        It is the wiki's revision, the reader the step's run reads as, its
        caller, and, for a tree not started for production, the tree whose
        own memory it reads too; None outside a step, where nothing is read.
        """

        step = active_step_lineage()

        if step is None or implementation.runtime != WIKI_TOOL_RUNTIME:
            return None

        access = self._access or active_wiki() or environment_wiki()

        return {
            "wiki_revision": access.revision(),
            "reader": access.reader(step).model_dump(mode="json"),
            "caller": None if step.caller is None else step.caller.principal,
            "tree": None if step.production else str(step.root.run_id),
        }


__all__ = [
    "ENVIRONMENT_WIKI_MODULE",
    "WikiToolExecutor",
    "active_wiki",
    "environment_wiki",
    "providing_wiki",
]
