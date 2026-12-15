"""Tests for recalling what the wiki knows by a name, as a reader may see it (ADR 0170).

A subject whose name or alias is what was asked, case and spacing aside,
is a match, those named so first, topics among them. A subject the reader
may see nothing of is never matched. Each match brings its page and each
claim's veracity; an answer says how and what it searched, the revision
it read, and whether it was cut at its limit. Nothing found is an answer.
"""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.wiki import (
    Claim,
    ClaimStanding,
    InMemoryWikiEmbeddings,
    InMemoryWikiRepository,
    Matched,
    Reader,
    RecallMethod,
    SQLiteWikiRepository,
    Subject,
    Submission,
    Vector,
    WikiRepository,
    recall,
    topic_scope,
    would_embed,
)
from tests.wiki.test_wiki_shapes import GIVEN, claim, evidence
from tests.wiki.test_wiki_storage import accepted, submitted

LATER = GIVEN + timedelta(hours=1)

ROUTE = Subject(
    id=UUID("c1700000-0000-4000-8000-000000000301"),
    name="The way home",
    aliases=("NetCost route",),
)

DETOUR = Subject(
    id=UUID("c1700000-0000-4000-8000-000000000302"),
    name="Netcost  ROUTE",
)

COMMUTES = Subject(id=UUID("c1700000-0000-4000-8000-000000000303"), name="Commutes")


@pytest.fixture(params=["memory", "sqlite"])
def wiki(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[WikiRepository]:
    """Return a wiki in memory and in SQLite in turn, knowing the route, a detour and Commutes.

    The route is in Commutes; the detour's evidence is filed in compartment-b.
    """

    kept: WikiRepository = (
        InMemoryWikiRepository()
        if request.param == "memory"
        else SQLiteWikiRepository(tmp_path / "azathoth.db")
    )

    for subject in (ROUTE, DETOUR, COMMUTES):
        kept.add_subject(subject)

    accepted(
        kept,
        submitted(
            kept,
            Submission(
                claims=(
                    Claim(
                        subject_id=ROUTE.id,
                        scope=topic_scope(COMMUTES.id),
                        value=True,
                        lifetime=claim().lifetime,
                        links_to=COMMUTES.id,
                    ),
                ),
                evidence=(evidence(),),
            ),
        ),
    )
    accepted(
        kept,
        submitted(
            kept,
            Submission(
                claims=(claim(subject=DETOUR.id),),
                evidence=(evidence(compartments=("compartment-b",)),),
            ),
        ),
    )

    yield kept


def test_a_name_matches_a_subject_named_so_before_one_with_that_alias(
    wiki: WikiRepository,
) -> None:
    answer = recall(wiki, "  netcost   Route ", reader=Reader.anyone(), at=LATER)

    assert [(match.subject.id, match.matched) for match in answer.matches] == [
        (DETOUR.id, Matched.NAME),
        (ROUTE.id, Matched.ALIAS),
    ]
    assert (answer.method, answer.searched, answer.complete) == (
        RecallMethod.NAME,
        ("subject names", "aliases"),
        True,
    )
    assert (answer.revision, answer.at) == (wiki.revision(), LATER)


def test_each_match_brings_its_page_and_each_claims_veracity(
    wiki: WikiRepository,
) -> None:
    (match,) = recall(wiki, "the way home", reader=Reader.anyone(), at=LATER).matches

    assert [topic.subject_id for topic in match.page.topics] == [COMMUTES.id]
    assert [veracity.standing for veracity in match.veracity] == [ClaimStanding.ACCEPTED]
    assert match.veracity[0].claim_id == match.page.topics[0].claim.id


def test_a_topic_is_recalled_by_its_name_with_its_members(
    wiki: WikiRepository,
) -> None:
    (match,) = recall(wiki, "commutes", reader=Reader.anyone(), at=LATER).matches

    assert [member.subject_id for member in match.page.members] == [ROUTE.id]


def test_a_subject_the_reader_may_see_nothing_of_is_never_matched(
    wiki: WikiRepository,
) -> None:
    shown = recall(
        wiki,
        "netcost route",
        reader=Reader(compartments=frozenset({"everyone", "compartment-a"})),
        at=LATER,
    )

    assert [match.subject.id for match in shown.matches] == [ROUTE.id]
    assert shown.complete


def test_an_answer_cut_at_its_limit_is_best_effort(
    wiki: WikiRepository,
) -> None:
    answer = recall(wiki, "netcost route", reader=Reader.anyone(), at=LATER, limit=1)

    assert [match.subject.id for match in answer.matches] == [DETOUR.id]
    assert not answer.complete


def test_nothing_found_is_an_answer_saying_what_was_searched(
    wiki: WikiRepository,
) -> None:
    answer = recall(wiki, "Coney Island", reader=Reader.anyone(), at=LATER)

    assert (answer.matches, answer.complete, answer.method, answer.searched) == (
        (),
        True,
        RecallMethod.TEXT,
        ("subject names", "aliases", "page summaries"),
    )


def test_a_recall_asks_by_something_and_answers_with_1_to_50_subjects(
    wiki: WikiRepository,
) -> None:
    with pytest.raises(ValueError, match="1 to 1000 characters"):
        recall(wiki, "  ", reader=Reader.anyone(), at=LATER)

    with pytest.raises(ValueError, match="1 to 1000 characters"):
        recall(wiki, "x" * 1001, reader=Reader.anyone(), at=LATER)

    with pytest.raises(ValueError, match="1 to 50 subjects, not 51"):
        recall(wiki, "commutes", reader=Reader.anyone(), at=LATER, limit=51)


# Recalling a description


VOCABULARY = ("home", "route", "netcost", "commutes", "park", "winter")


class Words:
    """An embedding model whose vector counts a few words, so alike texts lie close."""

    model = "provider/words"

    def __init__(self) -> None:
        self.asked: list[tuple[str, ...]] = []

    def embed(
        self,
        texts: tuple[str, ...],
    ) -> tuple[Vector, ...]:
        """Return a vector per text, counting each word of the vocabulary, and one more."""

        self.asked.append(texts)

        return tuple(
            (*(float(text.casefold().count(word)) for word in VOCABULARY), 0.01) for text in texts
        )


def test_what_names_nothing_is_a_description_matched_by_shared_words(
    wiki: WikiRepository,
) -> None:
    answer = recall(wiki, "my route home", reader=Reader.anyone(), at=LATER)

    assert answer.method == RecallMethod.TEXT
    assert [(match.subject.id, match.matched) for match in answer.matches] == [
        (ROUTE.id, Matched.DESCRIPTION),
        (COMMUTES.id, Matched.DESCRIPTION),
        (DETOUR.id, Matched.DESCRIPTION),
    ]
    assert [match.score for match in answer.matches] == [2 / 3, 1 / 3, 1 / 3]


def test_a_description_is_matched_only_against_what_the_reader_is_shown(
    wiki: WikiRepository,
) -> None:
    answer = recall(
        wiki,
        "my route home",
        reader=Reader(compartments=frozenset({"everyone", "compartment-a"})),
        at=LATER,
    )

    assert [match.subject.id for match in answer.matches] == [ROUTE.id, COMMUTES.id]


def test_with_an_embedding_model_a_description_is_matched_by_how_alike_their_vectors_are(
    wiki: WikiRepository,
) -> None:
    words = Words()
    cache = InMemoryWikiEmbeddings()

    answer = recall(
        wiki, "my way back home", reader=Reader.anyone(), at=LATER, embedder=words, cache=cache
    )

    assert answer.matches[0].subject.id == ROUTE.id
    assert answer.method == RecallMethod.EMBEDDINGS
    assert answer.searched[-1] == "by provider/words"
    assert all(match.score is not None and match.score >= 0.3 for match in answer.matches)

    recall(wiki, "my way back home", reader=Reader.anyone(), at=LATER, embedder=words, cache=cache)

    assert len(words.asked) == 1


def test_a_name_is_matched_before_any_description_is_embedded(
    wiki: WikiRepository,
) -> None:
    words = Words()

    answer = recall(
        wiki,
        "commutes",
        reader=Reader.anyone(),
        at=LATER,
        embedder=words,
        cache=InMemoryWikiEmbeddings(),
    )

    assert (answer.method, words.asked) == (RecallMethod.NAME, [])


def test_a_recall_would_embed_only_a_description_whose_texts_are_not_all_kept(
    wiki: WikiRepository,
) -> None:
    cache = InMemoryWikiEmbeddings()

    def would(
        asked: str,
    ) -> bool:
        return would_embed(
            wiki, asked, reader=Reader.anyone(), at=LATER, model=Words.model, cache=cache
        )

    assert not would("commutes")
    assert not would("  ")
    assert would("my way back home")

    recall(
        wiki, "my way back home", reader=Reader.anyone(), at=LATER, embedder=Words(), cache=cache
    )

    assert not would("my way back home")
    assert would("another way")
