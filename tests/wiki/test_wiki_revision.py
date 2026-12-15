"""Tests for the wiki's revision, raised by every change to what a reading returns (ADR 0170).

The revision is 0 until something is kept. A subject kept, a submission
kept or folded into one kept, a decision, a submission made again, a weight
kept and the ends of lapsed lifetimes each raise it once, in the write that
made them. A write that keeps nothing new, such as a submission made again
under its key or a weight already kept, leaves it as it was.
"""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest

from azathoth.wiki import (
    InMemoryWikiRepository,
    SQLiteWikiRepository,
    Submission,
    SubmissionKind,
    WikiJudging,
    WikiRepository,
    evidence_digest,
)
from tests.wiki.test_wiki_judging import WEIGHER, accepting
from tests.wiki.test_wiki_shapes import GIVEN, JUDGE, claim, evidence, short_lived
from tests.wiki.test_wiki_storage import ROUTE, accepted, submitted


@pytest.fixture(params=["memory", "sqlite"])
def wiki(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[WikiRepository]:
    """Return an empty wiki in memory and in SQLite in turn."""

    yield (
        InMemoryWikiRepository()
        if request.param == "memory"
        else SQLiteWikiRepository(tmp_path / "azathoth.db")
    )


def test_an_empty_wiki_is_at_revision_0(
    wiki: WikiRepository,
) -> None:
    assert wiki.revision() == 0


def test_keeping_a_subject_and_a_submission_each_raise_it_once(
    wiki: WikiRepository,
) -> None:
    wiki.add_subject(ROUTE)

    assert wiki.revision() == 1

    submitted(wiki)

    assert wiki.revision() == 2


def test_a_submission_under_its_key_again_leaves_it_and_one_folded_raises_it(
    wiki: WikiRepository,
) -> None:
    wiki.add_subject(ROUTE)
    first = submitted(wiki, key="route-1")
    at = wiki.revision()

    submitted(wiki, first.submission, key="route-1")

    assert wiki.revision() == at

    submitted(wiki, first.submission, at=GIVEN + timedelta(minutes=1))

    assert wiki.revision() == at + 1


def test_a_decision_and_a_submission_made_again_each_raise_it_once(
    wiki: WikiRepository,
) -> None:
    wiki.add_subject(ROUTE)
    record = submitted(wiki)
    base = accepted(wiki, record)
    leaning = submitted(wiki, Submission(claims=(claim(scope="winter"),), evidence=(evidence(),)))
    judging = WikiJudging(wiki)
    judging.record_verdict(leaning.id, accepting(rests_on=(base.id,)), judge=JUDGE, now=GIVEN)
    correction = submitted(
        wiki,
        Submission(
            claims=(claim(),),
            evidence=(evidence(content={"said": "Neptune Ave is closed."}),),
        ),
    )
    at = wiki.revision()
    judging.record_verdict(
        correction.id,
        accepting(SubmissionKind.CORRECTION),
        judge=JUDGE,
        now=GIVEN + timedelta(hours=1),
    )

    assert wiki.revision() == at + 1

    judging.queue_rejudging(GIVEN + timedelta(hours=2))

    assert wiki.revision() == at + 2


def test_a_weight_raises_it_once_and_the_same_weight_again_leaves_it(
    wiki: WikiRepository,
) -> None:
    wiki.add_subject(ROUTE)
    made = accepted(wiki, submitted(wiki))
    judging = WikiJudging(wiki)
    digest = evidence_digest(judging.claim_evidence(made.id))
    at = wiki.revision()

    judging.record_weight(made.id, 0.7, weigher=WEIGHER, evidence=digest)

    assert wiki.revision() == at + 1

    judging.record_weight(made.id, 0.9, weigher=WEIGHER, evidence=digest)

    assert wiki.revision() == at + 1


def test_lapsed_lifetimes_raise_it_once_and_none_lapsing_leaves_it(
    wiki: WikiRepository,
) -> None:
    wiki.add_subject(ROUTE)
    accepted(
        wiki,
        submitted(
            wiki,
            Submission(
                claims=(claim(lifetime=short_lived(hours=2)),),
                evidence=(evidence(),),
                kind=SubmissionKind.OVERLAY,
            ),
        ),
        SubmissionKind.OVERLAY,
    )
    at = wiki.revision()

    wiki.record_expiries(GIVEN + timedelta(hours=1))

    assert wiki.revision() == at

    wiki.record_expiries(GIVEN + timedelta(days=1))

    assert wiki.revision() == at + 1


def test_the_revision_outlives_the_store_that_raised_it(
    tmp_path: Path,
) -> None:
    kept = SQLiteWikiRepository(tmp_path / "azathoth.db")
    kept.add_subject(ROUTE)
    submitted(kept)

    assert SQLiteWikiRepository(tmp_path / "azathoth.db").revision() == 2
