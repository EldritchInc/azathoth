"""A subject's page, worked out from the claims a reader may see (ADR 0167).

A page is never written: it is worked out, at a moment and for a reader,
from the claims the wiki accepted. It holds what stands for its subject in
each scope, the subjects its standing claims link to, the subjects whose
standing claims link to it, the topics it is in and, for a topic, the
subjects in it. Only claims with evidence the reader may see count, and a
subject at the other end of a link is named only when something of it is
visible to the reader too; otherwise only its id is shown.

Topics nest: a topic is a subject, and may be in topics of its own.
`reached_topics` and `reached_members` walk them level by level, each
subject once, as deep as asked and never deeper than `MAX_TOPIC_DEPTH`.
"""

import json
from datetime import datetime
from typing import Final
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from azathoth.wiki.compartments import Reader
from azathoth.wiki.shapes import Subject, topic_of, topic_scope
from azathoth.wiki.storage import (
    ClaimHistory,
    ClaimRecord,
    Standing,
    WikiRepository,
    standing_of,
)

MAX_TOPIC_DEPTH: Final = 8
"""The most levels of nested topics walked at once."""

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")


class PageLink(BaseModel):
    """A standing claim linking two subjects, and the subject at its other end.

    `subject` is that subject, named only when something of it is visible to
    the reader; `subject_id` is always shown.
    """

    model_config = _FROZEN

    scope: str
    claim: ClaimRecord
    subject_id: UUID
    subject: Subject | None = None


class SubjectPage(BaseModel):
    """What a reader is shown of one subject at a moment: its claims, links and topics.

    `claims` holds what stands in each scope, by scope; `links` the subjects
    its standing claims link to, other than its topics; `backlinks` the
    subjects whose standing claims link to it, other than as members;
    `topics` the topics it is in; and `members` the subjects in it, when it
    is a topic. `view` is what a weight for this reader is kept under.
    """

    model_config = _FROZEN

    subject_id: UUID
    subject: Subject | None
    at: AwareDatetime
    claims: tuple[Standing, ...]
    links: tuple[PageLink, ...]
    backlinks: tuple[PageLink, ...]
    topics: tuple[PageLink, ...]
    members: tuple[PageLink, ...]
    view: str = ""


class ReachedSubject(BaseModel):
    """A subject reached walking nested topics, how many levels away, and its name if visible.

    `via` is the standing claim that reached it: the first, by subject, of
    the claims putting it in a topic, or a member in it, one level nearer.
    """

    model_config = _FROZEN

    subject_id: UUID
    depth: int = Field(ge=1, le=MAX_TOPIC_DEPTH)
    via: ClaimRecord
    subject: Subject | None = None


def _visible(
    wiki: WikiRepository,
    reader: Reader,
    entries: tuple[ClaimHistory, ...],
) -> tuple[ClaimHistory, ...]:
    """Return the claims made by submissions some of whose evidence the reader may see."""

    shown: dict[UUID, bool] = {}

    def sees(
        submission_id: UUID,
    ) -> bool:
        if submission_id not in shown:
            record = wiki.submission(submission_id)
            shown[submission_id] = record is not None and reader.project(record) is not None

        return shown[submission_id]

    return tuple(entry for entry in entries if sees(entry.record.submission_id))


def _named(
    wiki: WikiRepository,
    reader: Reader,
    subject_id: UUID,
) -> Subject | None:
    """Return a kept subject when something of it is visible to the reader, or None."""

    subject = wiki.subject(subject_id)

    if subject is None:
        return None

    if any(reader.project(record) is not None for record in wiki.submissions(subject_id)):
        return subject

    return None


def visible_subject(
    wiki: WikiRepository,
    reader: Reader,
    subject_id: UUID,
) -> Subject | None:
    """Return a kept subject when something of it is visible to the reader, or None (ADR 0170).

    A reader is told of a subject, even that it is kept, only when it may
    see something submitted of it.
    """

    return _named(wiki, reader, subject_id)


def _standing(
    history: tuple[ClaimHistory, ...],
    subject_id: UUID,
    at: datetime,
) -> tuple[Standing, ...]:
    """Return what stands for a subject in each scope it has claims in, by scope."""

    scopes = sorted({entry.record.claim.scope for entry in history})
    standing = (standing_of(history, subject_id, scope, at) for scope in scopes)

    return tuple(found for found in standing if found.claim is not None)


def _links_to(
    wiki: WikiRepository,
    reader: Reader,
    subject_id: UUID,
    at: datetime,
) -> tuple[PageLink, ...]:
    """Return the standing claims of other subjects that link to a subject, by subject and scope."""

    linking = _visible(wiki, reader, wiki.linking(subject_id))
    places = sorted(
        {(entry.record.claim.subject_id, entry.record.claim.scope) for entry in linking},
        key=lambda place: (str(place[0]), place[1]),
    )
    found: list[PageLink] = []

    for other, scope in places:
        history = _visible(wiki, reader, wiki.history(other))
        claim = standing_of(history, other, scope, at).claim

        if claim is not None and claim.claim.links_to == subject_id:
            found.append(
                PageLink(
                    scope=scope,
                    claim=claim,
                    subject_id=other,
                    subject=_named(wiki, reader, other),
                )
            )

    return tuple(found)


def page_of(
    wiki: WikiRepository,
    subject_id: UUID,
    *,
    reader: Reader,
    at: datetime,
) -> SubjectPage:
    """Return a subject's page at a moment, as a reader is shown it."""

    history = _visible(wiki, reader, wiki.history(subject_id))
    claims = _standing(history, subject_id, at)
    out: list[PageLink] = []

    for standing in claims:
        claim = standing.claim

        assert claim is not None

        if claim.claim.links_to is not None:
            out.append(
                PageLink(
                    scope=standing.scope,
                    claim=claim,
                    subject_id=claim.claim.links_to,
                    subject=_named(wiki, reader, claim.claim.links_to),
                )
            )

    into = _links_to(wiki, reader, subject_id, at)
    own_topic = topic_scope(subject_id)

    return SubjectPage(
        subject_id=subject_id,
        subject=_named(wiki, reader, subject_id),
        at=at,
        claims=claims,
        links=tuple(link for link in out if topic_of(link.scope) is None),
        backlinks=tuple(link for link in into if link.scope != own_topic),
        topics=tuple(link for link in out if topic_of(link.scope) is not None),
        members=tuple(link for link in into if link.scope == own_topic),
        view=reader.view,
    )


def _walk(
    wiki: WikiRepository,
    subject_id: UUID,
    *,
    reader: Reader,
    at: datetime,
    depth: int,
    upward: bool,
) -> tuple[ReachedSubject, ...]:
    """Walk topics up from a subject, or members down from a topic, level by level.

    Raises:
        ValueError: The depth is below 1 or above `MAX_TOPIC_DEPTH`.
    """

    if not 1 <= depth <= MAX_TOPIC_DEPTH:
        raise ValueError(f"Topics are walked to a depth of 1 to {MAX_TOPIC_DEPTH}, not {depth}.")

    seen = {subject_id}
    level = [subject_id]
    reached: list[ReachedSubject] = []

    for distance in range(1, depth + 1):
        found: dict[UUID, ClaimRecord] = {}

        for current in level:
            page = page_of(wiki, current, reader=reader, at=at)

            for link in page.topics if upward else page.members:
                if link.subject_id not in seen:
                    found.setdefault(link.subject_id, link.claim)

        level = sorted(found, key=str)
        seen.update(level)
        reached.extend(
            ReachedSubject(
                subject_id=other,
                depth=distance,
                via=found[other],
                subject=_named(wiki, reader, other),
            )
            for other in level
        )

        if not level:
            break

    return tuple(reached)


def reached_topics(
    wiki: WikiRepository,
    subject_id: UUID,
    *,
    reader: Reader,
    at: datetime,
    depth: int = 1,
) -> tuple[ReachedSubject, ...]:
    """Return the topics a subject is in, and theirs, up to a depth, each once, nearest first.

    Raises:
        ValueError: The depth is below 1 or above `MAX_TOPIC_DEPTH`.
    """

    return _walk(wiki, subject_id, reader=reader, at=at, depth=depth, upward=True)


def reached_members(
    wiki: WikiRepository,
    topic_id: UUID,
    *,
    reader: Reader,
    at: datetime,
    depth: int = 1,
) -> tuple[ReachedSubject, ...]:
    """Return the subjects in a topic, and in theirs, down to a depth, each once, nearest first.

    Raises:
        ValueError: The depth is below 1 or above `MAX_TOPIC_DEPTH`.
    """

    return _walk(wiki, topic_id, reader=reader, at=at, depth=depth, upward=False)


def _called(
    subject_id: UUID,
    subject: Subject | None,
) -> str:
    """Return a subject's name, or its id when it is not named."""

    return subject.name if subject is not None else str(subject_id)


def _scoped(
    scope: str,
    value: str,
) -> str:
    return f"  {scope}: {value}" if scope else f"  {value}"


def render_summary(
    page: SubjectPage,
) -> str:
    """Return a page in a few lines, written from the claims on it alone.

    The first line names the subject. What stands in each scope follows,
    one line a scope, with the subject a link reaches after an arrow; then
    the topics it is in, the subjects linking to it and, for a topic, its
    members. A subject the reader may not see is given by id.
    """

    lines = [page.subject.name if page.subject is not None else f"Subject {page.subject_id}"]
    linked = {link.scope: link for link in page.links}
    topics = {link.scope for link in page.topics}

    for standing in page.claims:
        if standing.claim is None or standing.scope in topics:
            continue

        value = json.dumps(standing.claim.claim.value, ensure_ascii=False)
        link = linked.get(standing.scope)

        if link is not None:
            value = f"{value} -> {_called(link.subject_id, link.subject)}"

        lines.append(_scoped(standing.scope, value))

    if page.topics:
        named = (_called(link.subject_id, link.subject) for link in page.topics)
        lines.append("Topics: " + ", ".join(named))

    if page.backlinks:
        named = (
            f"{_called(link.subject_id, link.subject)} ({link.scope})" for link in page.backlinks
        )
        lines.append("Linked from: " + ", ".join(named))

    if page.members:
        named = (_called(link.subject_id, link.subject) for link in page.members)
        lines.append("Members: " + ", ".join(named))

    return "\n".join(lines)


__all__ = [
    "MAX_TOPIC_DEPTH",
    "PageLink",
    "ReachedSubject",
    "SubjectPage",
    "page_of",
    "reached_members",
    "reached_topics",
    "render_summary",
    "visible_subject",
]
