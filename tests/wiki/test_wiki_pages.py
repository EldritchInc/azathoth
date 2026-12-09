"""Tests that a subject's page is worked out from the claims a reader may see (ADR 0167).

A page holds what stands for its subject in each scope, the subjects it
links to, the subjects that link to it, its topics and, for a topic, its
members. Each is worked out from claims whose evidence the reader may see,
and a subject at the other end of a link is named only when something of
it is visible to the reader too.
"""

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from azathoth.context import Caller
from azathoth.wiki import (
    EVERYONE_COMPARTMENT,
    MAX_TOPIC_DEPTH,
    Claim,
    InMemoryRunMemory,
    InMemoryWikiRepository,
    Reader,
    RunMemory,
    SQLiteRunMemory,
    SQLiteWikiRepository,
    Subject,
    Submission,
    SubmissionKind,
    Verdict,
    VerdictDecision,
    WikiAccess,
    WikiJudging,
    WikiRepository,
    caller_compartment,
    page_of,
    reached_members,
    reached_topics,
    render_summary,
    run_reader,
    topic_scope,
)
from tests.wiki.test_wiki_shapes import GIVEN, JUDGE, SUBJECT, TIMELESS, evidence
from tests.wiki.test_wiki_storage import PARK, ROUTE

COMMUTES = Subject(id=UUID("c1670000-0000-4000-8000-000000000201"), name="Commutes")

TRAVEL = Subject(id=UUID("c1670000-0000-4000-8000-000000000202"), name="Travel")

ALICE = Caller(principal="Alice", authenticated=True)

LATER = GIVEN + timedelta(hours=1)

NOW = GIVEN + timedelta(days=1)


@pytest.fixture(params=["memory", "sqlite"])
def stores(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[tuple[WikiRepository, RunMemory]]:
    """Return an empty wiki, in memory and in SQLite."""

    if request.param == "memory":
        yield InMemoryWikiRepository(), InMemoryRunMemory()
    else:
        yield SQLiteWikiRepository(tmp_path / "azathoth.db"), SQLiteRunMemory(tmp_path / "a.db")


def claim(
    subject: UUID,
    scope: str = "",
    value: Any = True,
    to: UUID | None = None,
) -> Claim:
    return Claim(subject_id=subject, scope=scope, value=value, lifetime=TIMELESS, links_to=to)


def accepted(
    stores: tuple[WikiRepository, RunMemory],
    *claims: Claim,
    subjects: tuple[Subject, ...] = (),
    compartment: str = EVERYONE_COMPARTMENT,
    kind: SubmissionKind = SubmissionKind.NEW_FACT,
    at: datetime = GIVEN,
) -> UUID:
    """Submit claims on evidence filed in one compartment, and accept them."""

    wiki, _ = stores
    receipt = WikiAccess(*stores).submit(
        Submission(
            subjects=subjects,
            claims=claims,
            evidence=(evidence(compartments=(compartment,), content={"said": str(at)}),),
        ),
        step=None,
        now=at,
    )
    WikiJudging(wiki).record_verdict(
        receipt.submission_id,
        Verdict(decision=VerdictDecision.ACCEPT, kind=kind, judge=JUDGE),
        judge=JUDGE,
        now=at,
    )

    return receipt.submission_id


@pytest.fixture
def routes(
    stores: tuple[WikiRepository, RunMemory],
) -> tuple[WikiRepository, RunMemory]:
    """Keep the route, which passes the park and is in Commutes, itself in Travel."""

    accepted(
        stores,
        claim(SUBJECT, value={"route": "Neptune Ave"}),
        claim(SUBJECT, "passes", {"side": "north"}, PARK.id),
        claim(SUBJECT, topic_scope(COMMUTES.id), True, COMMUTES.id),
        subjects=(ROUTE, PARK, COMMUTES),
    )
    accepted(
        stores,
        claim(COMMUTES.id, topic_scope(TRAVEL.id), True, TRAVEL.id),
        subjects=(TRAVEL,),
    )

    return stores


EVERYTHING = Reader.anyone()


# What a page holds


def test_a_page_holds_what_stands_in_each_scope_its_links_and_its_topics(
    routes: tuple[WikiRepository, RunMemory],
) -> None:
    page = page_of(routes[0], SUBJECT, reader=EVERYTHING, at=NOW)

    assert page.subject == ROUTE
    assert [standing.scope for standing in page.claims] == sorted(
        ["", "passes", topic_scope(COMMUTES.id)]
    )
    assert [(link.scope, link.subject_id, link.subject) for link in page.links] == [
        ("passes", PARK.id, PARK)
    ]
    assert [(topic.subject_id, topic.subject) for topic in page.topics] == [(COMMUTES.id, COMMUTES)]
    assert (page.backlinks, page.members) == ((), ())


def test_a_linked_subjects_page_holds_its_backlinks_and_a_topics_its_members(
    routes: tuple[WikiRepository, RunMemory],
) -> None:
    park = page_of(routes[0], PARK.id, reader=EVERYTHING, at=NOW)
    commutes = page_of(routes[0], COMMUTES.id, reader=EVERYTHING, at=NOW)

    assert [(link.scope, link.subject_id, link.subject) for link in park.backlinks] == [
        ("passes", SUBJECT, ROUTE)
    ]
    assert [(member.subject_id, member.subject) for member in commutes.members] == [
        (SUBJECT, ROUTE)
    ]
    assert [topic.subject_id for topic in commutes.topics] == [TRAVEL.id]
    assert [link.claim.claim.value for link in park.backlinks] == [{"side": "north"}]


def test_a_link_corrected_away_is_no_longer_a_backlink(
    routes: tuple[WikiRepository, RunMemory],
) -> None:
    accepted(
        routes,
        claim(SUBJECT, "passes", {"side": "south"}, COMMUTES.id),
        kind=SubmissionKind.CORRECTION,
        at=LATER,
    )

    assert page_of(routes[0], PARK.id, reader=EVERYTHING, at=NOW).backlinks == ()
    assert page_of(routes[0], PARK.id, reader=EVERYTHING, at=GIVEN).backlinks != ()


# Topics, nested


def test_topics_and_members_are_reached_level_by_level_as_deep_as_asked(
    routes: tuple[WikiRepository, RunMemory],
) -> None:
    wiki = routes[0]

    assert [
        (reached.subject_id, reached.depth)
        for reached in reached_topics(wiki, SUBJECT, reader=EVERYTHING, at=NOW, depth=2)
    ] == [(COMMUTES.id, 1), (TRAVEL.id, 2)]
    assert [
        reached.subject_id
        for reached in reached_topics(wiki, SUBJECT, reader=EVERYTHING, at=NOW, depth=1)
    ] == [COMMUTES.id]
    assert [
        (reached.subject_id, reached.depth, reached.subject)
        for reached in reached_members(wiki, TRAVEL.id, reader=EVERYTHING, at=NOW, depth=2)
    ] == [(COMMUTES.id, 1, COMMUTES), (SUBJECT, 2, ROUTE)]


def test_a_topic_in_itself_by_way_of_another_is_reached_once(
    routes: tuple[WikiRepository, RunMemory],
) -> None:
    accepted(routes, claim(TRAVEL.id, topic_scope(COMMUTES.id), True, COMMUTES.id), at=LATER)

    reached = reached_topics(routes[0], SUBJECT, reader=EVERYTHING, at=NOW, depth=MAX_TOPIC_DEPTH)

    assert [topic.subject_id for topic in reached] == [COMMUTES.id, TRAVEL.id]


@pytest.mark.parametrize("depth", [0, MAX_TOPIC_DEPTH + 1])
def test_topics_are_reached_at_least_one_level_and_at_most_the_most_there_are(
    routes: tuple[WikiRepository, RunMemory],
    depth: int,
) -> None:
    with pytest.raises(ValueError, match="depth"):
        reached_topics(routes[0], SUBJECT, reader=EVERYTHING, at=NOW, depth=depth)


# What a reader may see


def test_a_page_shows_only_what_its_reader_may_see_and_names_only_what_is_visible(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki = stores[0]
    accepted(stores, claim(SUBJECT, value={"route": "Neptune Ave"}), subjects=(ROUTE,))
    accepted(
        stores,
        claim(PARK.id, value={"open": "dawn to dusk"}),
        subjects=(PARK,),
        compartment=caller_compartment(ALICE),
    )
    accepted(stores, claim(SUBJECT, "passes", True, PARK.id), at=LATER)

    alice = run_reader(ALICE, frozenset(), None)
    anyone_else = Reader()

    (hers,) = page_of(wiki, SUBJECT, reader=alice, at=NOW).links
    (theirs,) = page_of(wiki, SUBJECT, reader=anyone_else, at=NOW).links
    park = page_of(wiki, PARK.id, reader=anyone_else, at=NOW)

    assert (hers.subject_id, hers.subject) == (PARK.id, PARK)
    assert (theirs.subject_id, theirs.subject) == (PARK.id, None)
    assert (park.subject, park.claims) == (None, ())
    assert [link.subject for link in park.backlinks] == [ROUTE]


def test_a_backlink_whose_evidence_a_reader_may_not_see_is_not_shown(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    accepted(stores, claim(PARK.id, value={"open": "dawn to dusk"}), subjects=(PARK,))
    accepted(
        stores,
        claim(SUBJECT, "passes", True, PARK.id),
        subjects=(ROUTE,),
        compartment=caller_compartment(ALICE),
        at=LATER,
    )

    hidden = page_of(stores[0], PARK.id, reader=Reader(), at=NOW)
    shown = page_of(stores[0], PARK.id, reader=run_reader(ALICE, frozenset(), None), at=NOW)

    assert hidden.backlinks == ()
    assert [link.subject for link in shown.backlinks] == [ROUTE]


# Summaries


def test_a_summary_is_written_from_the_claims_on_the_page_alone(
    routes: tuple[WikiRepository, RunMemory],
) -> None:
    route = page_of(routes[0], SUBJECT, reader=EVERYTHING, at=NOW)
    commutes = page_of(routes[0], COMMUTES.id, reader=EVERYTHING, at=NOW)
    park = page_of(routes[0], PARK.id, reader=EVERYTHING, at=NOW)

    assert render_summary(route) == (
        "The way home from NetCost\n"
        '  {"route": "Neptune Ave"}\n'
        '  passes: {"side": "north"} -> Asser Levy Park\n'
        "Topics: Commutes"
    )
    assert render_summary(commutes) == (
        "Commutes\nTopics: Travel\nMembers: The way home from NetCost"
    )
    assert (
        render_summary(park) == "Asser Levy Park\nLinked from: The way home from NetCost (passes)"
    )


def test_a_summary_names_by_id_what_its_reader_may_not_see(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    accepted(
        stores,
        claim(PARK.id, value={"open": "dawn to dusk"}),
        subjects=(PARK,),
        compartment=caller_compartment(ALICE),
    )
    accepted(stores, claim(SUBJECT, "passes", True, PARK.id), subjects=(ROUTE,), at=LATER)

    assert render_summary(page_of(stores[0], SUBJECT, reader=Reader(), at=NOW)) == (
        f"The way home from NetCost\n  passes: true -> {PARK.id}"
    )
    assert render_summary(page_of(stores[0], PARK.id, reader=Reader(), at=NOW)) == (
        f"Subject {PARK.id}\nLinked from: The way home from NetCost (passes)"
    )
