"""Asking the wiki what it knows of something, as a reader may see it (ADR 0170).

A recall asks by a name or a description. Each subject whose name or one
of whose aliases is what was asked, letters' case and spacing aside, is a
match, topics among them, since a topic is a subject. When nothing is named
so, what was asked is taken as a description, and matched against what the
reader is shown of each subject: its name, its aliases and its page's
summary. With an embedding model, descriptions are compared by their
vectors, each kept once per model; otherwise by the words they share. The
answer says which.

A subject is matched only when something of it is visible to the reader, a
submission of it or a claim on its page, so a reader learns nothing of a
subject it may not see, not even that it is kept. Each match brings the
subject's page, as the reader is shown it, and how far each claim on it may
be trusted. An answer says how it searched and what, the wiki's revision it
read, and whether it is complete, holding every match, or best effort, cut
at its limit. Nothing found is an answer too.
"""

import re
from datetime import datetime
from enum import StrEnum
from typing import Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from azathoth.providers import cosine_similarity
from azathoth.wiki.compartments import Reader
from azathoth.wiki.embeddings import Embedder, WikiEmbeddings, embedded, text_digest
from azathoth.wiki.judging import Veracity, WikiJudging
from azathoth.wiki.pages import SubjectPage, page_of, render_summary, visible_subject
from azathoth.wiki.shapes import Subject, WorkflowRevision
from azathoth.wiki.storage import WikiRepository

MAX_RECALLED: Final = 50
"""The most subjects one recall answers with."""

MAX_ASKED_LENGTH: Final = 1000
"""The most characters a recall may ask by."""

MIN_SIMILARITY: Final = 0.3
"""How alike a description's vector and a subject's must be for the subject to match."""

_WORD: Final = re.compile(r"\w+")

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")


class RecallMethod(StrEnum):
    """How a recall searched the wiki."""

    NAME = "name"
    """By subject names and aliases."""

    TEXT = "text"
    """By the words a description shares with what is shown of each subject."""

    EMBEDDINGS = "embeddings"
    """By how alike an embedding model finds a description and what is shown of each subject."""


class Matched(StrEnum):
    """What of a subject a recall matched."""

    NAME = "name"
    ALIAS = "alias"
    DESCRIPTION = "description"


class RecallMatch(BaseModel):
    """A subject a recall found: its page as the reader is shown it, and each claim's veracity.

    `score` says how well a description matched it: the share of the
    description's words it holds, or how alike their vectors are; a name
    or alias matched has none.
    """

    model_config = _FROZEN

    subject: Subject
    matched: Matched
    score: float | None = None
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
    embedder: Embedder | None = None,
    cache: WikiEmbeddings | None = None,
) -> RecallAnswer:
    """Return the subjects named or described as asked that the reader may see, best first.

    Subjects named so come before those with an alias so, each by name.
    When none is, a description's best matches come first: by `embedder`,
    its vectors kept in `cache`, when both are given, or by shared words.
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
    shown = _shown(wiki, reader, at)
    named = _named_so(shown, wanted)
    found: list[tuple[Matched, float | None, Subject, SubjectPage]]

    if named:
        method = RecallMethod.NAME
        searched: tuple[str, ...] = ("subject names", "aliases")
        found = [(matched, None, subject, page) for matched, subject, page in named]
    else:
        texts = tuple(_described(subject, page) for subject, page in shown)

        if embedder is not None and cache is not None:
            method = RecallMethod.EMBEDDINGS
            searched = ("subject names", "aliases", "page summaries", f"by {embedder.model}")
            scores = _alike(embedder, cache, asked, texts)
        else:
            method = RecallMethod.TEXT
            searched = ("subject names", "aliases", "page summaries")
            scores = _shared(asked, texts)

        found = sorted(
            (
                (Matched.DESCRIPTION, score, subject, page)
                for (subject, page), score in zip(shown, scores, strict=True)
                if score is not None
            ),
            key=lambda each: (-(each[1] or 0.0), each[2].name, str(each[2].id)),
        )

    judging = WikiJudging(wiki)
    matches = []

    for matched, score, subject, page in found[:limit]:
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
                score=score,
                page=page,
                veracity=tuple(
                    judging.veracity(claim_id, at=at, weigher=weigher, reader=reader)
                    for claim_id in claims
                ),
            )
        )

    return RecallAnswer(
        asked=asked,
        method=method,
        searched=searched,
        matches=tuple(matches),
        complete=len(found) <= limit,
        revision=revision,
        at=at,
    )


def would_embed(
    wiki: WikiRepository,
    asked: str,
    *,
    reader: Reader,
    at: datetime,
    model: str,
    cache: WikiEmbeddings,
) -> bool:
    """Return whether a recall would ask an embedding model, embedding nothing to tell.

    It would when nothing the reader may see is named or aliased as asked,
    and a text it would compare, what was asked or what is shown of a
    subject, has no vector kept for the model. What cannot be recalled at
    all, asked by nothing or by too much, would embed nothing.
    """

    wanted = _folded(asked)

    if not wanted or len(asked) > MAX_ASKED_LENGTH:
        return False

    shown = _shown(wiki, reader, at)

    if _named_so(shown, wanted):
        return False

    texts = (asked, *(_described(subject, page) for subject, page in shown))
    digests = tuple(dict.fromkeys(text_digest(text) for text in texts))

    return len(cache.vectors(model, digests)) < len(digests)


def _shown(
    wiki: WikiRepository,
    reader: Reader,
    at: datetime,
) -> list[tuple[Subject, SubjectPage]]:
    """Return each subject something of which the reader may see, with its page."""

    shown: list[tuple[Subject, SubjectPage]] = []

    for subject in wiki.subjects():
        page = page_of(wiki, subject.id, reader=reader, at=at)
        seen = page.claims or page.links or page.backlinks or page.topics or page.members

        if visible_subject(wiki, reader, subject.id) is not None or seen:
            shown.append((subject, page))

    return shown


def _named_so(
    shown: list[tuple[Subject, SubjectPage]],
    wanted: str,
) -> list[tuple[Matched, Subject, SubjectPage]]:
    """Return the subjects shown named or aliased as asked, those named so first, by name."""

    return sorted(
        (
            (matched, subject, page)
            for subject, page in shown
            if (matched := _named(subject, wanted)) is not None
        ),
        key=lambda each: (each[0] != Matched.NAME, each[1].name, str(each[1].id)),
    )


def _named(
    subject: Subject,
    wanted: str,
) -> Matched | None:
    """Return whether a subject's name, or else an alias, is what was asked, folded."""

    if _folded(subject.name) == wanted:
        return Matched.NAME

    if any(_folded(alias) == wanted for alias in subject.aliases):
        return Matched.ALIAS

    return None


def _described(
    subject: Subject,
    page: SubjectPage,
) -> str:
    """Return what a description is matched against: a subject's names and page summary."""

    return "\n".join((subject.name, *subject.aliases, render_summary(page)))


def _shared(
    asked: str,
    texts: tuple[str, ...],
) -> list[float | None]:
    """Return for each text the share of the description's words it holds, or None for none."""

    words = set(_WORD.findall(asked.casefold()))
    scores: list[float | None] = []

    for text in texts:
        held = words & set(_WORD.findall(text.casefold()))
        scores.append(len(held) / len(words) if held else None)

    return scores


def _alike(
    embedder: Embedder,
    cache: WikiEmbeddings,
    asked: str,
    texts: tuple[str, ...],
) -> list[float | None]:
    """Return how alike each text's vector and the description's are, or None if too unlike."""

    if not texts:
        return []

    asked_vector, *vectors = embedded(embedder, cache, (asked, *texts))
    scores: list[float | None] = []

    for vector in vectors:
        try:
            similarity = cosine_similarity(asked_vector, vector)
        except ValueError:
            similarity = 0.0

        scores.append(similarity if similarity >= MIN_SIMILARITY else None)

    return scores


def _folded(
    text: str,
) -> str:
    """Return text as a name is compared: letters' case and runs of spacing aside."""

    return " ".join(text.casefold().split())


__all__ = [
    "MAX_ASKED_LENGTH",
    "MAX_RECALLED",
    "MIN_SIMILARITY",
    "Matched",
    "RecallAnswer",
    "RecallMatch",
    "RecallMethod",
    "recall",
    "would_embed",
]
