"""Tests for how far a reader may trust a claim (ADR 0170).

A claim's veracity says how it stands, accepted, under review or ended, the
named weigher's weight of it for the reader's view, the kinds of evidence
the reader may see that it rests on and how often each was seen, naming no
one, when that evidence was last given, and whether its lifetime ran out.
"""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest

from azathoth.wiki import (
    ClaimStanding,
    EvidenceKindSeen,
    InMemoryWikiRepository,
    Reader,
    RecordedEvidence,
    SQLiteWikiRepository,
    Submission,
    SubmissionKind,
    SubmissionRecord,
    Veracity,
    WikiJudging,
    WikiRepository,
    evidence_digest,
)
from tests.wiki.test_wiki_judging import FILED, WEIGHER, accepting
from tests.wiki.test_wiki_shapes import GIVEN, JUDGE, claim, evidence, short_lived
from tests.wiki.test_wiki_storage import ROUTE, accepted, submitted

LATER = GIVEN + timedelta(hours=1)


@pytest.fixture(params=["memory", "sqlite"])
def wiki(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[WikiRepository]:
    """Return a wiki in memory and in SQLite in turn, knowing the route."""

    kept: WikiRepository = (
        InMemoryWikiRepository()
        if request.param == "memory"
        else SQLiteWikiRepository(tmp_path / "azathoth.db")
    )
    kept.add_subject(ROUTE)

    yield kept


def two_kinds(
    wiki: WikiRepository,
) -> SubmissionRecord:
    """Keep a submission resting on a document the caller attests, a report and another.

    The second report is filed where only some readers may see it.
    """

    items = (
        evidence(source_is_caller=True),
        evidence(kind="report", content={"said": "Neptune Ave is quick."}),
        evidence(
            kind="report",
            content={"said": "Ask Ada."},
            compartments=("compartment-b",),
        ),
    )
    recorded = tuple(
        RecordedEvidence.first(item, recorded_at=GIVEN, attested=item.source_is_caller)
        for item in items
    )

    return wiki.record_submission(
        SubmissionRecord(
            submission=Submission(claims=(claim(),), evidence=items),
            evidence=recorded,
            submitted_at=GIVEN,
        )
    )


def test_an_accepted_claim_says_what_kinds_of_evidence_it_rests_on_naming_no_one(
    wiki: WikiRepository,
) -> None:
    made = accepted(wiki, two_kinds(wiki))

    assert WikiJudging(wiki).veracity(made.id, at=LATER) == Veracity(
        claim_id=made.id,
        standing=ClaimStanding.ACCEPTED,
        evidence=(
            EvidenceKindSeen(kind="document", attested=True, items=1, times_seen=1),
            EvidenceKindSeen(kind="report", attested=False, items=2, times_seen=2),
        ),
        accepted_at=GIVEN,
        last_seen=GIVEN,
    )
    assert "source" not in Veracity.model_fields
    assert "source" not in EvidenceKindSeen.model_fields


def test_a_reader_is_told_only_of_the_evidence_it_may_see(
    wiki: WikiRepository,
) -> None:
    made = accepted(wiki, two_kinds(wiki))

    shown = WikiJudging(wiki).veracity(made.id, at=LATER, reader=FILED)

    assert shown.evidence == (
        EvidenceKindSeen(kind="document", attested=True, items=1, times_seen=1),
        EvidenceKindSeen(kind="report", attested=False, items=1, times_seen=1),
    )
    assert WikiJudging(wiki).veracity(made.id, at=LATER, reader=Reader()).evidence == ()


def test_its_confidence_is_the_named_weighers_weight_for_the_readers_view(
    wiki: WikiRepository,
) -> None:
    made = accepted(wiki, submitted(wiki))
    judging = WikiJudging(wiki)
    judging.record_weight(
        made.id,
        {"trust": 0.8},
        weigher=WEIGHER,
        evidence=evidence_digest(judging.claim_evidence(made.id)),
    )

    weighed = judging.veracity(made.id, at=LATER, weigher=WEIGHER)
    other = WEIGHER.model_copy(update={"revision": WEIGHER.revision + 1})

    assert (weighed.confidence, weighed.weighed_by) == ({"trust": 0.8}, WEIGHER)
    assert judging.veracity(made.id, at=LATER).confidence is None
    assert judging.veracity(made.id, at=LATER, weigher=other).weighed_by is None
    assert judging.veracity(made.id, at=LATER, weigher=WEIGHER, reader=FILED).confidence is None


def test_a_claim_whose_verdict_is_broken_is_under_review(
    wiki: WikiRepository,
) -> None:
    base = accepted(wiki, submitted(wiki))
    leaning = submitted(wiki, Submission(claims=(claim(scope="winter"),), evidence=(evidence(),)))
    judging = WikiJudging(wiki)
    judging.record_verdict(leaning.id, accepting(rests_on=(base.id,)), judge=JUDGE, now=GIVEN)
    (old,) = [entry.record.id for entry in wiki.history(ROUTE.id) if entry.record.id != base.id]
    correction = submitted(
        wiki,
        Submission(
            claims=(claim(),), evidence=(evidence(content={"said": "Neptune Ave is closed."}),)
        ),
    )
    judging.record_verdict(
        correction.id, accepting(SubmissionKind.CORRECTION), judge=JUDGE, now=LATER
    )

    assert judging.veracity(old, at=LATER).standing == ClaimStanding.UNDER_REVIEW
    assert judging.veracity(base.id, at=LATER).standing == ClaimStanding.ENDED


def test_a_claim_whose_lifetime_ran_out_says_so(
    wiki: WikiRepository,
) -> None:
    detour = accepted(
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
    judging = WikiJudging(wiki)

    live = judging.veracity(detour.id, at=LATER)
    lapsed = judging.veracity(detour.id, at=GIVEN + timedelta(hours=3))

    assert (live.standing, live.lapsed, live.lifetime_ends) == (
        ClaimStanding.ACCEPTED,
        False,
        GIVEN + timedelta(hours=2),
    )
    assert (lapsed.standing, lapsed.lapsed) == (ClaimStanding.ENDED, True)
