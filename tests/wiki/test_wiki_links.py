"""Tests that links and topics are claims (ADR 0167).

A claim may link its subject to another: its scope says how, its value
what is said of the link, and `links_to` which subject. A topic is a
subject like any other, and a subject is in it by a claim in the topic's
own scope, `topic:<topic id>`, linking to the topic, so a subject may be in
as many topics as it needs, one claim each.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.wiki import (
    TOPIC_SCOPE_PREFIX,
    Claim,
    InMemoryRunMemory,
    InMemoryWikiRepository,
    RunMemory,
    SQLiteRunMemory,
    SQLiteWikiRepository,
    Subject,
    Submission,
    WikiAccess,
    WikiRepository,
    WikiSubmissionError,
    shape_digest,
    topic_of,
    topic_scope,
)
from tests.wiki.test_wiki_shapes import OTHER_SUBJECT, SUBJECT, TIMELESS, evidence
from tests.wiki.test_wiki_storage import PARK, ROUTE

COMMUTES = Subject(id=UUID("c1670000-0000-4000-8000-000000000101"), name="Commutes")

TRAVEL = Subject(id=UUID("c1670000-0000-4000-8000-000000000102"), name="Travel")


def link(
    subject: UUID = SUBJECT,
    to: UUID = OTHER_SUBJECT,
    scope: str = "passes",
    value: Any = True,
) -> Claim:
    """Return a claim linking one subject to another."""

    return Claim(subject_id=subject, scope=scope, value=value, lifetime=TIMELESS, links_to=to)


def in_topic(
    subject: UUID,
    topic: UUID,
) -> Claim:
    """Return a claim putting a subject in a topic."""

    return link(subject, topic, topic_scope(topic))


# Links


def test_a_claim_may_link_its_subject_to_another() -> None:
    passes = link()

    assert passes.links_to == OTHER_SUBJECT
    assert passes.scope == "passes"


def test_a_claim_that_links_nowhere_keeps_its_digest() -> None:
    unlinked = Claim(subject_id=SUBJECT, value={"route": "Neptune Ave"}, lifetime=TIMELESS)

    assert "links_to" not in unlinked.model_dump(mode="json", exclude_none=True)
    assert shape_digest(unlinked) == shape_digest(
        Claim.model_validate(unlinked.model_dump(mode="json", exclude_none=True))
    )


def test_a_claim_never_links_its_subject_to_itself() -> None:
    with pytest.raises(ValidationError, match="never its own"):
        link(SUBJECT, SUBJECT)


# Topics


def test_a_topic_has_a_scope_of_its_own() -> None:
    scope = topic_scope(COMMUTES.id)

    assert scope == f"{TOPIC_SCOPE_PREFIX}{COMMUTES.id}"
    assert topic_of(scope) == COMMUTES.id
    assert topic_of("passes") is None
    assert in_topic(SUBJECT, COMMUTES.id).links_to == COMMUTES.id


@pytest.mark.parametrize(
    "claim",
    [
        {"scope": "topic:", "links_to": str(UUID(int=7))},
        {"scope": "topic:commutes", "links_to": str(UUID(int=7))},
        {"scope": f"topic:{UUID(int=7)}"},
        {"scope": f"topic:{UUID(int=7)}", "links_to": str(UUID(int=8))},
    ],
)
def test_a_claim_in_a_topics_scope_links_to_that_topic(
    claim: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError, match="topic"):
        Claim.model_validate(
            {
                "subject_id": str(SUBJECT),
                "value": True,
                "lifetime": TIMELESS.model_dump(mode="json"),
                **claim,
            }
        )


def test_a_subject_may_be_in_many_topics_and_a_topic_in_a_topic() -> None:
    submission = Submission(
        claims=(
            in_topic(SUBJECT, COMMUTES.id),
            in_topic(SUBJECT, TRAVEL.id),
            in_topic(COMMUTES.id, TRAVEL.id),
        ),
        evidence=(evidence(),),
    )

    assert [claim.links_to for claim in submission.claims] == [COMMUTES.id, TRAVEL.id, TRAVEL.id]


# What a submission may link to


@pytest.fixture(params=["memory", "sqlite"])
def stores(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[tuple[WikiRepository, RunMemory]]:
    """Return a wiki that knows the route, in memory and in SQLite."""

    if request.param == "memory":
        wiki: WikiRepository = InMemoryWikiRepository()
        memory: RunMemory = InMemoryRunMemory()
    else:
        wiki = SQLiteWikiRepository(tmp_path / "azathoth.db")
        memory = SQLiteRunMemory(tmp_path / "azathoth.db")

    wiki.add_subject(ROUTE)

    yield wiki, memory


def test_a_claim_links_to_a_kept_subject_or_one_its_submission_introduces(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    access = WikiAccess(*stores)

    with pytest.raises(WikiSubmissionError, match="links to is not kept"):
        access.submit(Submission(claims=(link(),), evidence=(evidence(),)), step=None)

    introduced = access.submit(
        Submission(subjects=(PARK,), claims=(link(),), evidence=(evidence(),)), step=None
    )
    stores[0].add_subject(COMMUTES)
    kept = access.submit(
        Submission(claims=(in_topic(SUBJECT, COMMUTES.id),), evidence=(evidence(),)), step=None
    )

    assert introduced.submission_id != kept.submission_id
