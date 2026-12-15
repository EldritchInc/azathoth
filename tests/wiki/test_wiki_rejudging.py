"""Tests for judging a submission again once a claim its verdict rests on ends (ADR 0169).

A verdict rests on claims. When one stops standing other than by running
out its lifetime, and not by that verdict's own decision, the verdict is
broken, and `queue_rejudging` makes its submission again as a new
submission naming the verdict and the end that broke it. A verdict resting
on a standing claim of a submission that is broken, or waits to be judged
again, waits for it, so re-judging runs down in dependency order. Deciding
a submission made again ends the standing claims of the one it judges
again, unless its evidence is found insufficient. While a decided submission
waits to be made again or judged again, or once it is judged again and
found short of evidence, it is under review, with why.
"""

import itertools
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from azathoth.wiki import (
    ClaimEnd,
    ClaimEndKind,
    InMemoryWikiRepository,
    Lifetime,
    Rejudging,
    ReviewState,
    RoleModels,
    SQLiteWikiRepository,
    Submission,
    SubmissionKind,
    SubmissionRecord,
    UnderReview,
    Verdict,
    VerdictDecision,
    WikiConflictError,
    WikiJudging,
    WikiRepository,
    judge_input,
)
from tests.wiki.test_wiki_judging import LATER, accepting
from tests.wiki.test_wiki_shapes import GIVEN, JUDGE, SUBJECT, claim, evidence, short_lived
from tests.wiki.test_wiki_storage import ROUTE, submitted

LATEST = LATER + timedelta(hours=1)

MODELS = RoleModels(judge_models=("provider/language",), decision_models=("provider/decision",))

_TOLD = itertools.count()
"""Tells each submission apart, so none is the same submission made again (ADR 0166)."""


@pytest.fixture(params=["memory", "sqlite"])
def wiki(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[WikiRepository]:
    kept: WikiRepository = (
        InMemoryWikiRepository()
        if request.param == "memory"
        else SQLiteWikiRepository(tmp_path / "azathoth.db")
    )
    kept.add_subject(ROUTE)

    yield kept


def claim_of(
    wiki: WikiRepository,
    submission_id: UUID,
) -> UUID:
    """Return the one claim a submission's acceptance kept."""

    (made,) = [
        history.record.id
        for history in wiki.history(SUBJECT)
        if history.record.submission_id == submission_id
    ]

    return made


def end_of(
    wiki: WikiRepository,
    claim_id: UUID,
) -> ClaimEnd | None:
    """Return a kept claim's end, or None while it has none."""

    kept = wiki.claim(claim_id)

    assert kept is not None

    return kept.end


def kept(
    wiki: WikiRepository,
    submission_id: UUID,
) -> SubmissionRecord:
    """Return a kept submission."""

    record = wiki.submission(submission_id)

    assert record is not None

    return record


def accepted(
    wiki: WikiRepository,
    scope: str = "",
    *,
    kind: SubmissionKind = SubmissionKind.NEW_FACT,
    rests_on: tuple[UUID, ...] = (),
    at: datetime = GIVEN,
) -> tuple[UUID, UUID]:
    """Submit a claim in a scope and accept it, resting on claims; return it and its claim."""

    record = submitted(wiki, _submission(scope))
    WikiJudging(wiki).record_verdict(
        record.id, accepting(kind, rests_on=rests_on), judge=JUDGE, now=at
    )

    return record.id, claim_of(wiki, record.id)


def _submission(
    scope: str,
    lifetime: Lifetime | None = None,
) -> Submission:
    """Return a submission of a claim of the route in a scope, told apart from every other."""

    made = claim(scope=scope) if lifetime is None else claim(scope=scope, lifetime=lifetime)

    return Submission(claims=(made,), evidence=(evidence(content={"rejudging": next(_TOLD)}),))


def corrected(
    wiki: WikiRepository,
    rests_on: tuple[UUID, ...] = (),
    *,
    scope: str = "",
    at: datetime = LATER,
) -> UUID:
    """Accept a correction of the route in a scope, later; return its claim."""

    record = submitted(wiki, _submission(scope), at=at)
    WikiJudging(wiki).record_verdict(
        record.id,
        accepting(SubmissionKind.CORRECTION, rests_on=rests_on),
        judge=JUDGE,
        now=at,
    )

    return claim_of(wiki, record.id)


# What breaks a verdict


def test_a_verdict_resting_on_a_claim_superseded_is_made_again_to_be_judged_again(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    leaning, _ = accepted(wiki, "winter", rests_on=(base,))
    correction = corrected(wiki)

    (again,) = WikiJudging(wiki).queue_rejudging(LATEST)
    made = wiki.submission(again.submission_id)
    original = wiki.submission(leaning)

    assert again.rejudges == leaning
    assert again.verdict == wiki.verdict(leaning)
    assert (again.broken_by.claim_id, again.broken_by.kind) == (base, ClaimEndKind.SUPERSEDED)
    assert again.broken_by.by == correction
    assert again.at == LATEST
    assert made is not None and original is not None
    assert made.submission == original.submission
    assert made.evidence == original.evidence
    assert (made.submitted_at, made.key, made.resubmitted) == (LATEST, None, None)
    assert [record.id for record in wiki.waiting()] == [again.submission_id]
    assert wiki.rejudging(again.submission_id) == again
    assert wiki.rejudged(leaning) == again
    assert wiki.rejudged(again.submission_id) is None


def test_a_submission_is_made_again_once(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    accepted(wiki, "winter", rests_on=(base,))
    corrected(wiki)
    judging = WikiJudging(wiki)
    (again,) = judging.queue_rejudging(LATEST)

    assert judging.queue_rejudging(LATEST) == ()

    record = SubmissionRecord(
        submission=kept(wiki, again.submission_id).submission,
        evidence=kept(wiki, again.submission_id).evidence,
        submitted_at=LATEST,
    )

    with pytest.raises(WikiConflictError, match="already judged again"):
        wiki.record_rejudging(record, again.model_copy(update={"submission_id": record.id}))


def test_a_rejection_resting_on_a_claim_superseded_is_judged_again_too(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    rumour = submitted(wiki, _submission("winter"))
    WikiJudging(wiki).record_verdict(
        rumour.id,
        Verdict(
            decision=VerdictDecision.REJECT, reason="It contradicts.", judge=JUDGE, rests_on=(base,)
        ),
        judge=JUDGE,
        now=GIVEN,
    )
    corrected(wiki)

    assert [again.rejudges for again in WikiJudging(wiki).queue_rejudging(LATEST)] == [rumour.id]


def test_a_correction_resting_on_the_claim_it_supersedes_is_not_broken_by_it(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    corrected(wiki, rests_on=(base,))

    assert WikiJudging(wiki).queue_rejudging(LATEST) == ()


def test_a_claim_running_out_its_lifetime_breaks_nothing(
    wiki: WikiRepository,
) -> None:
    lasting = submitted(wiki, _submission(""))
    WikiJudging(wiki).record_verdict(lasting.id, accepting(), judge=JUDGE, now=GIVEN)
    overlay = submitted(wiki, _submission("", short_lived(1)))
    WikiJudging(wiki).record_verdict(
        overlay.id, accepting(SubmissionKind.OVERLAY), judge=JUDGE, now=GIVEN
    )
    accepted(wiki, "winter", rests_on=(claim_of(wiki, overlay.id),))
    wiki.record_expiries(LATER)

    assert WikiJudging(wiki).queue_rejudging(LATEST) == ()


def test_an_acceptance_none_of_whose_claims_stands_is_not_judged_again(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    _, leaning = accepted(wiki, "winter", rests_on=(base,))
    winter = submitted(wiki, _submission("winter"), at=GIVEN + timedelta(minutes=1))
    WikiJudging(wiki).record_verdict(
        winter.id,
        accepting(SubmissionKind.CORRECTION),
        judge=JUDGE,
        now=GIVEN + timedelta(minutes=1),
    )
    corrected(wiki)

    assert end_of(wiki, leaning) is not None
    assert WikiJudging(wiki).queue_rejudging(LATEST) == ()


# Deciding a submission made again


def test_accepting_it_again_ends_the_claims_judged_again_and_keeps_its_own(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    leaning, old = accepted(wiki, "winter", rests_on=(base,))
    corrected(wiki)
    judging = WikiJudging(wiki)
    (again,) = judging.queue_rejudging(LATEST)

    judging.record_verdict(again.submission_id, accepting(), judge=JUDGE, now=LATEST)

    ended = wiki.claim(old)

    assert ended is not None and ended.end is not None
    assert (ended.end.kind, ended.end.by, ended.end.ended_at) == (
        ClaimEndKind.REJUDGED,
        again.submission_id,
        LATEST,
    )
    stood = wiki.standing(SUBJECT, "winter", LATEST).base

    assert stood is not None and stood.submission_id == again.submission_id
    assert wiki.verdict(leaning) is not None


def test_rejecting_it_again_ends_the_claims_judged_again(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    _, old = accepted(wiki, "winter", rests_on=(base,))
    corrected(wiki)
    judging = WikiJudging(wiki)
    (again,) = judging.queue_rejudging(LATEST)

    judging.record_verdict(
        again.submission_id,
        Verdict(decision=VerdictDecision.REJECT, reason="Neptune Ave is closed.", judge=JUDGE),
        judge=JUDGE,
        now=LATEST,
    )

    ended = end_of(wiki, old)

    assert ended is not None and ended.kind == ClaimEndKind.REJUDGED
    assert wiki.standing(SUBJECT, "winter", LATEST).base is None


def test_finding_its_evidence_insufficient_leaves_the_claims_standing(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    _, old = accepted(wiki, "winter", rests_on=(base,))
    corrected(wiki)
    judging = WikiJudging(wiki)
    (again,) = judging.queue_rejudging(LATEST)

    judging.record_verdict(
        again.submission_id,
        Verdict(decision=VerdictDecision.INSUFFICIENT, missing=("A second source.",), judge=JUDGE),
        judge=JUDGE,
        now=LATEST,
    )

    assert end_of(wiki, old) is None
    assert judging.queue_rejudging(LATEST) == ()


# Running down


def test_what_rests_on_a_submission_waiting_to_be_judged_again_waits_for_it(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    middle, middle_claim = accepted(wiki, "winter", rests_on=(base,))
    below, _ = accepted(wiki, "spring", rests_on=(base, middle_claim))
    corrected(wiki)
    judging = WikiJudging(wiki)

    (first,) = judging.queue_rejudging(LATEST)

    assert first.rejudges == middle
    assert judging.queue_rejudging(LATEST) == ()

    judging.record_verdict(first.submission_id, accepting(), judge=JUDGE, now=LATEST)
    (second,) = judging.queue_rejudging(LATEST + timedelta(minutes=1))

    assert second.rejudges == below
    assert second.broken_by.kind in {ClaimEndKind.SUPERSEDED, ClaimEndKind.REJUDGED}


def test_a_verdict_broken_only_by_a_claim_judged_again_is_judged_again_after_it(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    middle, middle_claim = accepted(wiki, "winter", rests_on=(base,))
    below, _ = accepted(wiki, "spring", rests_on=(middle_claim,))
    corrected(wiki)
    judging = WikiJudging(wiki)
    (first,) = judging.queue_rejudging(LATEST)
    judging.record_verdict(first.submission_id, accepting(), judge=JUDGE, now=LATEST)

    (second,) = judging.queue_rejudging(LATEST)

    assert second.rejudges == below
    assert (second.broken_by.claim_id, second.broken_by.kind, second.broken_by.by) == (
        middle_claim,
        ClaimEndKind.REJUDGED,
        first.submission_id,
    )
    assert middle != below


# What the judge is given, and what is refused


def test_the_judge_of_a_submission_made_again_is_told_what_broke(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    leaning, _ = accepted(wiki, "winter", rests_on=(base,))
    corrected(wiki)
    (again,) = WikiJudging(wiki).queue_rejudging(LATEST)

    assert judge_input(wiki, again.submission_id, MODELS, at=LATEST).rejudges == again
    assert judge_input(wiki, leaning, MODELS, at=LATEST).rejudges is None


def test_only_a_decided_submission_is_made_again(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    waiting = submitted(wiki, _submission("winter"))
    decided, _ = accepted(wiki, "spring", rests_on=(base,))
    corrected(wiki)
    verdict = wiki.verdict(decided)
    broken = wiki.claim(base)

    assert verdict is not None and broken is not None and broken.end is not None

    record = SubmissionRecord(
        submission=waiting.submission, evidence=waiting.evidence, submitted_at=LATEST
    )

    with pytest.raises(WikiConflictError, match="not kept or not decided"):
        wiki.record_rejudging(
            record,
            Rejudging(
                submission_id=record.id,
                rejudges=waiting.id,
                verdict=verdict.model_copy(update={"submission_id": waiting.id}),
                broken_by=broken.end,
                at=LATEST,
            ),
        )


def test_a_rejudging_names_the_verdict_of_what_it_judges_again_and_a_claim_it_rested_on(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    leaning, _ = accepted(wiki, "winter", rests_on=(base,))
    corrected(wiki)
    verdict = wiki.verdict(leaning)
    broken_by = end_of(wiki, base)

    assert verdict is not None and broken_by is not None

    with pytest.raises(ValueError, match="verdict of the submission it judges again"):
        Rejudging(
            submission_id=uuid4(), rejudges=uuid4(), verdict=verdict, broken_by=broken_by, at=LATEST
        )

    with pytest.raises(ValueError, match="a claim it rests on"):
        Rejudging(
            submission_id=uuid4(),
            rejudges=leaning,
            verdict=verdict,
            broken_by=broken_by.model_copy(update={"claim_id": uuid4()}),
            at=LATEST,
        )


# Under review


def short_of_evidence(
    rests_on: tuple[UUID, ...] = (),
) -> Verdict:
    """Return the judge's finding that a submission is short of a second source."""

    return Verdict(
        decision=VerdictDecision.INSUFFICIENT,
        missing=("A second source.",),
        judge=JUDGE,
        rests_on=rests_on,
    )


def test_a_broken_verdict_is_under_review_until_it_is_judged_again(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    leaning, old = accepted(wiki, "winter", rests_on=(base,))
    judging = WikiJudging(wiki)

    assert judging.review(leaning, LATER) is None

    corrected(wiki)
    broken_by = end_of(wiki, base)

    assert broken_by is not None
    assert judging.review(leaning, LATER) == UnderReview(
        submission_id=leaning, claims=(old,), state=ReviewState.BROKEN, broken_by=broken_by
    )

    (again,) = judging.queue_rejudging(LATEST)

    assert judging.review(leaning, LATEST) == UnderReview(
        submission_id=leaning,
        claims=(old,),
        state=ReviewState.REJUDGING,
        broken_by=broken_by,
        rejudging=again.submission_id,
    )
    earlier = judging.review(leaning, LATER)

    assert earlier is not None and earlier.state == ReviewState.BROKEN

    judging.record_verdict(again.submission_id, accepting(), judge=JUDGE, now=LATEST)

    assert judging.review(leaning, LATEST) is None
    assert judging.review(again.submission_id, LATEST) is None


def test_found_short_of_evidence_when_judged_again_it_stays_under_review(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    leaning, old = accepted(wiki, "winter", rests_on=(base,))
    corrected(wiki)
    judging = WikiJudging(wiki)
    (again,) = judging.queue_rejudging(LATEST)

    judging.record_verdict(again.submission_id, short_of_evidence(), judge=JUDGE, now=LATEST)
    review = judging.review(leaning, LATEST)

    assert review is not None
    assert (review.state, review.claims, review.rejudging, review.missing) == (
        ReviewState.INSUFFICIENT,
        (old,),
        again.submission_id,
        ("A second source.",),
    )
    assert (review.withheld().broken_by, review.withheld().missing) == (None, ())
    assert review.withheld().state == ReviewState.INSUFFICIENT


def test_a_submission_made_again_of_one_made_again_ends_the_claims_first_made(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    leaning, old = accepted(wiki, "winter", rests_on=(base,))
    _, spring = accepted(wiki, "spring")
    corrected(wiki)
    judging = WikiJudging(wiki)
    (first,) = judging.queue_rejudging(LATEST)
    judging.record_verdict(
        first.submission_id, short_of_evidence(rests_on=(spring,)), judge=JUDGE, now=LATEST
    )
    corrected(wiki, scope="spring", at=LATEST)

    (second,) = judging.queue_rejudging(LATEST + timedelta(minutes=1))

    assert second.rejudges == first.submission_id
    assert judging.review(leaning, LATEST + timedelta(minutes=1)) == UnderReview(
        submission_id=leaning,
        claims=(old,),
        state=ReviewState.REJUDGING,
        broken_by=first.broken_by,
        rejudging=second.submission_id,
    )

    judging.record_verdict(
        second.submission_id, accepting(), judge=JUDGE, now=LATEST + timedelta(minutes=2)
    )
    ended = end_of(wiki, old)

    assert ended is not None and (ended.kind, ended.by) == (
        ClaimEndKind.REJUDGED,
        second.submission_id,
    )
    assert judging.review(leaning, LATEST + timedelta(minutes=2)) is None


def test_a_broken_rejection_is_under_review_with_no_claims(
    wiki: WikiRepository,
) -> None:
    _, base = accepted(wiki)
    rumour = submitted(wiki, _submission("winter"))
    WikiJudging(wiki).record_verdict(
        rumour.id,
        Verdict(decision=VerdictDecision.REJECT, reason="No.", judge=JUDGE, rests_on=(base,)),
        judge=JUDGE,
        now=GIVEN,
    )
    corrected(wiki)

    review = WikiJudging(wiki).review(rumour.id, LATER)

    assert review is not None and (review.state, review.claims) == (ReviewState.BROKEN, ())


def test_a_submission_waiting_for_its_first_verdict_is_not_under_review(
    wiki: WikiRepository,
) -> None:
    waiting = submitted(wiki, _submission("winter"))

    assert WikiJudging(wiki).review(waiting.id, LATER) is None
