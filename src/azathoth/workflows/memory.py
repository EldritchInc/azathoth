"""Reading the memory a step declares, and rendering it for the step's model (ADR 0172).

The runner reads a step's memory once its inputs are bound, as the step's
run reads: its caller's compartment, the compartments granted that caller,
and `everyone`, under the run's label. The wiki and the mutable context are
read alike, through the same grants. Each read is rendered as lines a model
reads easily, cut to its budget of tokens, and lands in the step's context
as a `memory.read` event, beside its bound inputs, which fills the read's
variable when the step's template renders.

A claim is one line: its scope and value, and, in brackets, its claim ID,
its confidence (the weigher in production's weight of it, when there is
one) and its lifetime; an overlay stands in place of the claim it covers
and says so. A context value is its key and its value as JSON.

The memory a runner reads is the one it is given, else the one made current
inside `providing_memory`, else the one Azathoth's environment configures.
"""

import asyncio
import importlib
import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from typing import Final
from uuid import UUID

from pydantic import JsonValue

from azathoth.budgets.ceilings import tokens_at_most
from azathoth.context import Context, ContextEvent, RunLineage, context_sensitivity
from azathoth.mutable_context import CONTEXT_INSTANCE_SLICE, ContextRepository
from azathoth.prompting import MEMORY_READ_EVENT_TYPE, WORKFLOW_INPUT_BOUND_EVENT_TYPE
from azathoth.revisions import json_digest
from azathoth.wiki import (
    ClaimRecord,
    LifetimeBasis,
    LifetimeKind,
    Reader,
    RecallAnswer,
    Standing,
    SubjectPage,
    Veracity,
    WikiAccess,
    run_reader,
)
from azathoth.workflows.reads import (
    ContextRead,
    LinksRead,
    MemoryRead,
    PageRead,
    RecallRead,
    TopicRead,
)
from azathoth.workflows.value import WorkflowInputResolutionError

ENVIRONMENT_MEMORY_MODULE: Final = "azathoth.cli.memory"
"""The module that opens the memory Azathoth's environment configures."""

MEMORY_READ_PRODUCER: Final = "workflow-runner"
"""Who records each memory read in a step's context."""

_ACTIVE: ContextVar["MemoryAccess | None"] = ContextVar("azathoth_active_memory", default=None)


class WorkflowMemoryReadError(WorkflowInputResolutionError):
    """A step's memory could not be read: a read's subject or question is not one it can read.

    Reading is part of resolving what a step is given, so a step whose
    memory cannot be read fails, once, under its own failure policy.
    """


class MemoryAccess:
    """Reach the wiki and the mutable context a step reads."""

    def __init__(
        self,
        wiki: WikiAccess,
        context: ContextRepository,
    ) -> None:
        self._wiki = wiki
        self._context = context

    @property
    def wiki(
        self,
    ) -> WikiAccess:
        """Return the wiki."""

        return self._wiki

    @property
    def context(
        self,
    ) -> ContextRepository:
        """Return the mutable context."""

        return self._context


def active_memory() -> MemoryAccess | None:
    """Return the memory made current for the running work, if any."""

    return _ACTIVE.get()


@contextmanager
def providing_memory(
    access: MemoryAccess,
) -> Iterator[MemoryAccess]:
    """Read this memory for the work inside the block; the previous one is restored afterwards."""

    token = _ACTIVE.set(access)

    try:
        yield access
    finally:
        _ACTIVE.reset(token)


def environment_memory() -> MemoryAccess:
    """Return the memory Azathoth's own environment configures.

    It is opened by the command line, which the engine never imports, so the
    module is found by name the first time it is needed.
    """

    module = importlib.import_module(ENVIRONMENT_MEMORY_MODULE)
    access: MemoryAccess = module.environment_memory()

    return access


def step_reader(
    access: MemoryAccess,
    *,
    step_id: UUID,
    lineage: RunLineage | None,
    context: Context,
) -> Reader:
    """Return what a step reads memory as: its run's caller and grants, under the run's label.

    A run with no lineage holds `everyone` alone, under its context's label.
    """

    if lineage is None:
        return run_reader(None, frozenset(), context_sensitivity(context))

    return access.wiki.reader(lineage.step(step_id=step_id, attempt=1))


# Rendering


def _json(
    value: JsonValue,
) -> str:
    """Return a value as one line of JSON."""

    return json.dumps(value, ensure_ascii=False)


def _lifetime(
    claim: ClaimRecord,
) -> str:
    """Return how long a claim holds, in a few words."""

    lifetime = claim.claim.lifetime
    guessed = " (guessed)" if lifetime.basis is LifetimeBasis.GUESSED else ""

    if lifetime.kind is LifetimeKind.SHORT_LIVED and lifetime.until is not None:
        return f"short-lived until {lifetime.until.isoformat()}{guessed}"

    return f"{lifetime.kind.value.replace('_', '-')}{guessed}"


def claim_line(
    standing: Standing,
    veracity: Veracity | None,
    *,
    linked: str | None = None,
) -> str:
    """Return what stands in one scope as one line: its value, then its claim, confidence and life.

    An overlay stands in place of the claim it covers, and says so.
    """

    claim = standing.claim

    assert claim is not None

    value = _json(claim.claim.value)

    if linked is not None:
        value = f"{value} -> {linked}"

    scoped = f"{standing.scope}: {value}" if standing.scope else value
    said = [f"claim {claim.id}"]

    if veracity is not None and veracity.confidence is not None:
        said.append(f"confidence {_json(veracity.confidence)}")

    said.append(_lifetime(claim))

    if standing.overlay is not None:
        covered = standing.base

        said.append("overlay" if covered is None else f"in place of claim {covered.id}")

    return f"- {scoped}  [{'; '.join(said)}]"


def _called(
    subject_id: UUID,
    name: str | None,
) -> str:
    """Return a subject's name, or its ID when the reader may not see it named."""

    return name if name is not None else str(subject_id)


def page_lines(
    page: SubjectPage,
    veracity: Callable[[UUID], Veracity | None],
    *,
    note: str = "",
) -> list[str]:
    """Return a page as lines: its subject, a line for each claim, then its topics and links."""

    name = page.subject.name if page.subject is not None else None
    heading = f"{name} ({page.subject_id})" if name is not None else f"Subject {page.subject_id}"
    lines = [f"{heading}{note}"]
    linked = {link.scope: link for link in page.links}
    topics = {link.scope for link in page.topics}

    for standing in page.claims:
        if standing.claim is None or standing.scope in topics:
            continue

        link = linked.get(standing.scope)
        lines.append(
            claim_line(
                standing,
                veracity(standing.claim.id),
                linked=None
                if link is None
                else _called(link.subject_id, None if link.subject is None else link.subject.name),
            )
        )

    for label, links, scoped in (
        ("Topics", page.topics, False),
        ("Linked from", page.backlinks, True),
        ("Members", page.members, False),
    ):
        if links:
            named = ", ".join(
                _called(link.subject_id, None if link.subject is None else link.subject.name)
                + (f" ({link.scope})" if scoped else "")
                for link in links
            )
            lines.append(f"{label}: {named}")

    if len(lines) == 1:
        lines.append("Nothing about it is known.")

    return lines


def context_lines(
    values: Sequence[tuple[str, JsonValue]],
    *,
    key: str | None,
) -> list[str]:
    """Return context values as lines: each key and its value as JSON."""

    if not values:
        return [f"{key}: no value"] if key is not None else ["No values are held."]

    return [f"{held} = {_json(value)}" for held, value in values]


def cut_to(
    lines: Sequence[str],
    max_tokens: int,
) -> tuple[str, int]:
    """Return lines joined, as many as fit in a budget of tokens, and how many were cut.

    Lines are kept in order, and a line that does not fit is cut with every
    line after it; the text then ends saying how many were. A budget too
    small for any line and the note is given the note alone.
    """

    whole = "\n".join(lines)

    if tokens_at_most(whole) <= max_tokens:
        return whole, 0

    kept: list[str] = []

    for line in lines:
        trial = [*kept, line]
        rest = len(lines) - len(trial)
        shown = "\n".join([*trial, _cut_note(rest)] if rest else trial)

        if tokens_at_most(shown) > max_tokens:
            break

        kept = trial

    cut = len(lines) - len(kept)

    return "\n".join([*kept, _cut_note(cut)]), cut


def _cut_note(
    cut: int,
) -> str:
    """Return the line that says how many lines a read cut to fit its budget."""

    return f"… {cut} more line{'' if cut == 1 else 's'} cut"


# Reading


def _bound_input(
    context: Context,
    name: str,
) -> JsonValue:
    """Return the latest value bound to a step input by name.

    Raises:
        WorkflowMemoryReadError: No input with that name was bound.
    """

    for event in reversed(context.by_type(WORKFLOW_INPUT_BOUND_EVENT_TYPE)):
        if event.payload.get("name") == name:
            return event.payload.get("value")

    raise WorkflowMemoryReadError(f"No input named {name!r} was bound to read memory from.")


def _subject(
    read: PageRead | LinksRead | TopicRead,
    context: Context,
) -> UUID:
    """Return the subject a read names, or the ID its input holds.

    Raises:
        WorkflowMemoryReadError: The input holds no subject's ID.
    """

    if read.subject is not None:
        return read.subject

    assert read.subject_input is not None

    held = _bound_input(context, read.subject_input)

    try:
        return UUID(str(held))
    except ValueError as exc:
        raise WorkflowMemoryReadError(
            f"Variable {read.variable!r} reads the subject in input {read.subject_input!r}, "
            f"which holds {_json(held)}, not a subject's ID."
        ) from exc


def _asked(
    read: RecallRead,
    context: Context,
) -> str:
    """Return what a recall asks, or the text its input holds.

    Raises:
        WorkflowMemoryReadError: The input holds no text.
    """

    if read.asked is not None:
        return read.asked

    assert read.asked_input is not None

    held = _bound_input(context, read.asked_input)

    if not isinstance(held, str):
        raise WorkflowMemoryReadError(
            f"Variable {read.variable!r} recalls what input {read.asked_input!r} asks, "
            f"which holds {_json(held)}, not text."
        )

    return held


class _Reading:
    """One step's reads of memory, as one reader, at one moment."""

    def __init__(
        self,
        access: MemoryAccess,
        *,
        reader: Reader,
        at: datetime,
    ) -> None:
        self._access = access
        self._reader = reader
        self._at = at

    def _veracity(
        self,
        claim_id: UUID,
    ) -> Veracity | None:
        return self._access.wiki.veracity(claim_id, reader=self._reader, at=self._at)

    def _page(
        self,
        subject_id: UUID,
    ) -> SubjectPage:
        return self._access.wiki.page(subject_id, step=None, reader=self._reader, at=self._at)

    def lines(
        self,
        read: MemoryRead,
        context: Context,
    ) -> tuple[list[str], JsonValue, int]:
        """Return a read's lines, what it read, and the revision of the memory it read.

        Raises:
            WorkflowMemoryReadError: What it reads cannot be read.
        """

        if isinstance(read, ContextRead):
            return self._context(read)

        revision = self._access.wiki.revision()

        if isinstance(read, PageRead):
            subject = _subject(read, context)

            return page_lines(self._page(subject), self._veracity), str(subject), revision

        if isinstance(read, LinksRead):
            subject = _subject(read, context)

            return self._links(subject, read.hops), str(subject), revision

        if isinstance(read, TopicRead):
            subject = _subject(read, context)

            return self._topic(subject, read.depth), str(subject), revision

        asked = _asked(read, context)

        try:
            answer = self._access.wiki.recall(
                asked, step=None, limit=read.limit, reader=self._reader, at=self._at
            )
        except ValueError as exc:
            raise WorkflowMemoryReadError(
                f"Variable {read.variable!r} recalls nothing: {exc}"
            ) from exc

        return self._recall(answer), asked, answer.revision

    def _links(
        self,
        subject_id: UUID,
        hops: int,
    ) -> list[str]:
        """Return a subject's page, then those linked from it, nearest first, each once."""

        seen = {subject_id}
        level = [subject_id]
        lines = page_lines(self._page(subject_id), self._veracity)

        for distance in range(1, hops + 1):
            found: list[UUID] = []

            for current in level:
                for link in self._page(current).links:
                    if link.subject_id not in seen:
                        seen.add(link.subject_id)
                        found.append(link.subject_id)

            for linked in found:
                away = f" ({distance} link{'' if distance == 1 else 's'} away)"
                lines.extend(["", *page_lines(self._page(linked), self._veracity, note=away)])

            level = found

            if not level:
                break

        return lines

    def _topic(
        self,
        topic_id: UUID,
        depth: int,
    ) -> list[str]:
        """Return a topic's page, then the page of each subject in it, nearest first."""

        lines = page_lines(self._page(topic_id), self._veracity)

        for member in self._access.wiki.members(
            topic_id, reader=self._reader, at=self._at, depth=depth
        ):
            down = f" (in the topic, {member.depth} level{'' if member.depth == 1 else 's'} down)"
            lines.extend(
                ["", *page_lines(self._page(member.subject_id), self._veracity, note=down)]
            )

        return lines

    def _recall(
        self,
        answer: RecallAnswer,
    ) -> list[str]:
        """Return what a recall found: what it searched, then each match's page."""

        found = len(answer.matches)
        heading = f"{_json(answer.asked)} recalled by {', '.join(answer.searched)}"

        if not found:
            return [f"{heading}: nothing found."]

        complete = "" if answer.complete else "; more were found than these"
        lines = [f"{heading}: {found} subject{'' if found == 1 else 's'}{complete}."]

        for match in answer.matches:
            veracity = {each.claim_id: each for each in match.veracity}
            lines.extend(["", *page_lines(match.page, veracity.get)])

        return lines

    def _context(
        self,
        read: ContextRead,
    ) -> tuple[list[str], JsonValue, int]:
        """Return the context values the reader may see: one key's, or every one."""

        context = self._access.context
        held = (
            context.values(CONTEXT_INSTANCE_SLICE)
            if read.key is None
            else tuple(
                value
                for value in (context.value(CONTEXT_INSTANCE_SLICE, read.key),)
                if value is not None
            )
        )
        shown = [
            (value.key, value.value)
            for value in held
            if self._reader.may_see(value.compartments, value.sensitivity)
        ]
        target: JsonValue = {"slice": CONTEXT_INSTANCE_SLICE, "key": read.key}

        return (
            context_lines(shown, key=read.key),
            target,
            context.revision(CONTEXT_INSTANCE_SLICE),
        )


def read_memory(
    reads: Sequence[MemoryRead],
    *,
    step_id: UUID,
    context: Context,
    access: MemoryAccess,
    reader: Reader,
    at: datetime,
) -> tuple[ContextEvent, ...]:
    """Read each of a step's reads as `reader`, and return the `memory.read` event of each.

    Each event names the step, the variable, the read's kind and what it
    read, the revision of the memory it read, the text it fills its variable
    with, the digest of that text, and how many lines were cut to fit.

    Raises:
        WorkflowMemoryReadError: A read's subject or question cannot be read.
    """

    reading = _Reading(access, reader=reader, at=at)
    events: list[ContextEvent] = []

    for read in reads:
        lines, target, revision = reading.lines(read, context)
        text, cut = cut_to(lines, read.max_tokens)
        events.append(
            ContextEvent(
                event_type=MEMORY_READ_EVENT_TYPE,
                payload={
                    "step_id": str(step_id),
                    "variable": read.variable,
                    "kind": read.kind.value,
                    "target": target,
                    "revision": revision,
                    "text": text,
                    "digest": json_digest(text),
                    "cut": cut,
                },
                producer=MEMORY_READ_PRODUCER,
            )
        )

    return tuple(events)


async def read_step_memory(
    reads: Sequence[MemoryRead],
    *,
    step_id: UUID,
    context: Context,
    access: MemoryAccess,
    lineage: RunLineage | None,
    at: datetime,
) -> Context:
    """Return a step's context with its memory read into it, last, as its run reads.

    Raises:
        WorkflowMemoryReadError: A read's subject or question cannot be read.
    """

    if not reads:
        return context

    reader = step_reader(access, step_id=step_id, lineage=lineage, context=context)
    events = await asyncio.to_thread(
        read_memory,
        reads,
        step_id=step_id,
        context=context,
        access=access,
        reader=reader,
        at=at,
    )

    for event in events:
        context = context.append(event)

    return context


__all__ = [
    "ENVIRONMENT_MEMORY_MODULE",
    "MEMORY_READ_PRODUCER",
    "MemoryAccess",
    "WorkflowMemoryReadError",
    "active_memory",
    "claim_line",
    "context_lines",
    "cut_to",
    "environment_memory",
    "page_lines",
    "providing_memory",
    "read_memory",
    "read_step_memory",
    "step_reader",
]
