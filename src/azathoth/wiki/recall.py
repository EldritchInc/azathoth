"""Asking the wiki what it knows of something, as a reader may see it (ADR 0170).

A recall asks by a name: each subject whose name or one of whose aliases
is that name, letters' case and spacing aside, is a match, topics among
them, since a topic is a subject. A subject is matched only when something
of it is visible to the reader, a submission of it or a claim on its page,
so a reader learns nothing of a subject it may not see, not even that it
is kept. Each match brings the subject's
page, as the reader is shown it, and how far each claim on it may be
trusted. An answer says how it searched and what, the wiki's revision it
read, and whether it is complete, holding every match, or best effort,
cut at its limit. Nothing found is an answer too.
"""

from datetime import datetime
from enum import StrEnum
from typing import Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from azathoth.wiki.compartments import Reader
from azathoth.wiki.judging import Veracity, WikiJudging
from azathoth.wiki.pages import SubjectPage, page_of, visible_subject
from azathoth.wiki.shapes import Subject, WorkflowRevision
from azathoth.wiki.storage import WikiRepository

MAX_RECALLED: Final = 50
"""The most subjects one recall answers with."""

MAX_ASKED_LENGTH: Final = 1000
"""The most characters a recall may ask by."""

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")


class RecallMethod(StrEnum):
    """How a recall searched the wiki."""

    NAME = "name"
    """By subject names and aliases."""


class NameMatched(StrEnum):
    """Which of a subject's names a recall by name matched."""

    NAME = "name"
    ALIAS = "alias"


class RecallMatch(BaseModel):
    """A subject a recall found: its page as the reader is shown it, and each claim's veracity."""

    model_config = _FROZEN

    subject: Subject
    matched: NameMatched
    page: SubjectPage
    veracity: tuple[Veracity, ...] = Field(
        description="How far each claim on the page may be trusted, each once."
    )


class RecallAnswer(BaseModel):
    """What the wiki knows of what was asked, as a reader may see it (ADR 0170).

    `searched` says what was searched, so an answer of nothing found says
    where nothing was. `complete` is False when the answer was cut at its
    limit, and it is best effort.
    """

    model_config = _FROZEN

    asked: str
    method: RecallMethod
    searched: tuple[str, ...]
    matches: tuple[RecallMatch, ...]
    complete: bool
    revision: int = Field(ge=0)
    at: AwareDatetime


def recall(
    wiki: WikiRepository,
    asked: str,
    *,
    reader: Reader,
    at: datetime,
    weigher: WorkflowRevision | None = None,
    limit: int = 10,
) -> RecallAnswer:
    """Return the subjects named as asked that the reader may see, best match first.

    Subjects named so come before those with an alias so, each by name.
    Each claim's confidence is `weigher`'s weight of it, when one is named.

    Raises:
        ValueError: `asked` is empty or longer than `MAX_ASKED_LENGTH`, or
            `limit` is below 1 or above `MAX_RECALLED`.
    """

    wanted = _folded(asked)

    if not wanted or len(asked) > MAX_ASKED_LENGTH:
        raise ValueError(f"A recall asks by 1 to {MAX_ASKED_LENGTH} characters.")

    if not 1 <= limit <= MAX_RECALLED:
        raise ValueError(f"A recall answers with 1 to {MAX_RECALLED} subjects, not {limit}.")

    revision = wiki.revision()
    found: list[tuple[NameMatched, Subject, SubjectPage]] = []

    for subject in wiki.subjects():
        if _folded(subject.name) == wanted:
            matched = NameMatched.NAME
        elif any(_folded(alias) == wanted for alias in subject.aliases):
            matched = NameMatched.ALIAS
        else:
            continue

        page = page_of(wiki, subject.id, reader=reader, at=at)
        seen = page.claims or page.links or page.backlinks or page.topics or page.members

        if visible_subject(wiki, reader, subject.id) is not None or seen:
            found.append((matched, subject, page))

    found.sort(key=lambda each: (each[0] != NameMatched.NAME, each[1].name, str(each[1].id)))
    judging = WikiJudging(wiki)
    matches = []

    for matched, subject, page in found[:limit]:
        claims = dict.fromkeys(
            claim.id
            for claim in (
                *(standing.claim for standing in page.claims if standing.claim is not None),
                *(link.claim for link in (*page.links, *page.topics, *page.members)),
            )
        )
        matches.append(
            RecallMatch(
                subject=subject,
                matched=matched,
                page=page,
                veracity=tuple(
                    judging.veracity(claim_id, at=at, weigher=weigher, reader=reader)
                    for claim_id in claims
                ),
            )
        )

    return RecallAnswer(
        asked=asked,
        method=RecallMethod.NAME,
        searched=("subject names", "aliases"),
        matches=tuple(matches),
        complete=len(found) <= limit,
        revision=revision,
        at=at,
    )


def _folded(
    text: str,
) -> str:
    """Return text as a name is compared: letters' case and runs of spacing aside."""

    return " ".join(text.casefold().split())


__all__ = [
    "MAX_ASKED_LENGTH",
    "MAX_RECALLED",
    "NameMatched",
    "RecallAnswer",
    "RecallMatch",
    "RecallMethod",
    "recall",
]
