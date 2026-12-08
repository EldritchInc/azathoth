"""Tests that the wiki keeps all it is given and decides, changing and removing none of it."""

import itertools
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from azathoth.persistence.repositories import open_repositories
from azathoth.wiki import (
    ClaimEnd,
    ClaimEndKind,
    ClaimRecord,
    InMemoryWikiRepository,
    ReceiptState,
    RecordedEvidence,
    SQLiteWikiRepository,
    Subject,
    Submission,
    SubmissionKind,
    SubmissionRecord,
    Verdict,
    VerdictDecision,
    VerdictRecord,
    WikiConflictError,
    WikiRepository,
)
from tests.wiki.test_wiki_shapes import (
    GIVEN,
    JUDGE,
    OTHER_SUBJECT,
    SUBJECT,
    claim,
    evidence,
    short_lived,
)

ROUTE = Subject(id=SUBJECT, name="The way home from NetCost")

PARK = Subject(id=OTHER_SUBJECT, name="Asser Levy Park", aliases=("the park",))

LATER = GIVEN + timedelta(hours=1)


@pytest.fixture(params=["memory", "sqlite"])
def wiki(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[WikiRepository]:
    """Return a wiki in memory and in SQLite in turn, knowing the route and the park."""

    kept: WikiRepository = (
        InMemoryWikiRepository()
        if request.param == "memory"
        else SQLiteWikiRepository(tmp_path / "azathoth.db")
    )
    kept.add_subject(ROUTE)
    kept.add_subject(PARK)

    yield kept


_TOLD = itertools.count()
"""Tells each submission of the route apart."""


def submitted(
    wiki: WikiRepository,
    submission: Submission | None = None,
    *,
    at: datetime = GIVEN,
    key: str | None = None,
) -> SubmissionRecord:
    """Keep a submission of the route, with its evidence recorded as given.

    Each submission of the route is told apart by what its evidence says,
    so none is the same submission made again (ADR 0166).
    """

    submission = submission or Submission(
        claims=(claim(),),
        evidence=(evidence(content={"said": "Take Neptune Ave.", "told": next(_TOLD)}),),
    )

    return wiki.record_submission(
        SubmissionRecord(
            submission=submission,
            evidence=tuple(
                RecordedEvidence.first(item, recorded_at=at) for item in submission.evidence
            ),
            submitted_at=at,
            run_id=UUID(int=9),
            key=key,
        )
    )


def accepted(
    wiki: WikiRepository,
    record: SubmissionRecord,
    kind: SubmissionKind = SubmissionKind.NEW_FACT,
    *,
    at: datetime = GIVEN,
    covers: UUID | None = None,
    ends: tuple[ClaimEnd, ...] = (),
) -> ClaimRecord:
    """Accept a submission's one claim, ending what the decision ends; return the claim kept."""

    (proposed,) = record.submission.claims
    kept = ClaimRecord(
        claim=proposed, submission_id=record.id, kind=kind, accepted_at=at, covers=covers
    )
    wiki.record_decision(
        VerdictRecord(
            submission_id=record.id,
            verdict=Verdict(decision=VerdictDecision.ACCEPT, kind=kind, judge=JUDGE),
            decided_at=at,
        ),
        (kept,),
        ends,
    )

    return kept


# Subjects


def test_subjects_are_kept_and_listed_by_name(
    wiki: WikiRepository,
) -> None:
    assert wiki.subject(SUBJECT) == ROUTE
    assert wiki.subject(uuid4()) is None
    assert wiki.subjects() == (PARK, ROUTE)

    with pytest.raises(WikiConflictError, match="already kept"):
        wiki.add_subject(ROUTE)


# Submissions and receipts


def test_a_submission_is_kept_as_given_and_waits(
    wiki: WikiRepository,
) -> None:
    record = submitted(wiki)
    receipt = wiki.receipt(record.id)

    assert wiki.submission(record.id) == record
    assert wiki.submissions(SUBJECT) == (record,)
    assert wiki.submissions(OTHER_SUBJECT) == ()
    assert receipt is not None
    assert (receipt.state, receipt.submitted_at) == (ReceiptState.WAITING, GIVEN)
    assert wiki.receipt(uuid4()) is None


def test_a_submission_under_a_key_is_kept_once(
    wiki: WikiRepository,
) -> None:
    route = Submission(claims=(claim(),), evidence=(evidence(),))
    first = submitted(wiki, route, key="azathoth:run:step:1:0")
    again = submitted(wiki, route, key="azathoth:run:step:1:0", at=LATER)

    assert again == first
    assert wiki.submissions(SUBJECT) == (first,)

    with pytest.raises(WikiConflictError, match="Another submission"):
        submitted(
            wiki,
            Submission(claims=(claim(scope="by car"),), evidence=(evidence(),)),
            key="azathoth:run:step:1:0",
        )


def test_a_submission_is_found_by_every_subject_it_speaks_of_oldest_first(
    wiki: WikiRepository,
) -> None:
    both = submitted(
        wiki,
        Submission(claims=(claim(), claim(subject=OTHER_SUBJECT)), evidence=(evidence(),)),
        at=LATER,
    )
    route = submitted(wiki)

    assert [record.id for record in wiki.submissions(SUBJECT)] == [route.id, both.id]
    assert [record.id for record in wiki.submissions(OTHER_SUBJECT)] == [both.id]


def test_a_rejection_and_a_short_submission_are_kept_with_why(
    wiki: WikiRepository,
) -> None:
    rejected = submitted(wiki)
    short = submitted(wiki, at=LATER)
    wiki.record_decision(
        VerdictRecord(
            submission_id=rejected.id,
            verdict=Verdict(
                decision=VerdictDecision.REJECT, reason="No one named the road.", judge=JUDGE
            ),
            decided_at=LATER,
        )
    )
    wiki.record_decision(
        VerdictRecord(
            submission_id=short.id,
            verdict=Verdict(
                decision=VerdictDecision.INSUFFICIENT, missing=("Which entrance?",), judge=JUDGE
            ),
            decided_at=LATER,
        )
    )

    refused = wiki.receipt(rejected.id)
    missing = wiki.receipt(short.id)

    assert refused is not None and refused.verdict is not None
    assert (refused.state, refused.verdict.reason) == (
        ReceiptState.REJECTED,
        "No one named the road.",
    )
    assert missing is not None and missing.verdict is not None
    assert (missing.state, missing.verdict.missing) == (
        ReceiptState.INSUFFICIENT,
        ("Which entrance?",),
    )
    assert wiki.history(SUBJECT) == ()


def test_a_submission_is_decided_once(
    wiki: WikiRepository,
) -> None:
    record = submitted(wiki)
    accepted(wiki, record)

    with pytest.raises(WikiConflictError, match="already decided"):
        accepted(wiki, record)

    with pytest.raises(WikiConflictError, match="not kept"):
        wiki.record_decision(
            VerdictRecord(
                submission_id=uuid4(),
                verdict=Verdict(decision=VerdictDecision.REJECT, reason="Unknown.", judge=JUDGE),
                decided_at=GIVEN,
            )
        )


def test_a_decision_keeps_only_its_own_submissions_claims(
    wiki: WikiRepository,
) -> None:
    record = submitted(wiki)
    stray = ClaimRecord(
        claim=claim(), submission_id=uuid4(), kind=SubmissionKind.NEW_FACT, accepted_at=GIVEN
    )

    with pytest.raises(WikiConflictError, match="only claims of the submission"):
        wiki.record_decision(
            VerdictRecord(
                submission_id=record.id,
                verdict=Verdict(
                    decision=VerdictDecision.ACCEPT, kind=SubmissionKind.NEW_FACT, judge=JUDGE
                ),
                decided_at=GIVEN,
            ),
            (stray,),
        )

    assert wiki.verdict(record.id) is None


# Claims and what stands


def test_an_accepted_claim_stands_from_when_it_was_accepted(
    wiki: WikiRepository,
) -> None:
    kept = accepted(wiki, submitted(wiki))

    assert wiki.standing(SUBJECT, "", GIVEN - timedelta(seconds=1)).claim is None
    assert wiki.standing(SUBJECT, "", GIVEN).claim == kept
    assert wiki.standing(SUBJECT, "by car", GIVEN).claim is None
    assert wiki.standing(OTHER_SUBJECT, "", GIVEN).claim is None


def test_a_correction_supersedes_the_claim_and_keeps_it(
    wiki: WikiRepository,
) -> None:
    first = accepted(wiki, submitted(wiki))
    corrected = submitted(
        wiki,
        Submission(claims=(claim(),), evidence=(evidence(kind="said by the driver"),)),
        at=LATER,
    )
    second = ClaimRecord(
        claim=corrected.submission.claims[0],
        submission_id=corrected.id,
        kind=SubmissionKind.CORRECTION,
        accepted_at=LATER,
        covers=first.id,
    )
    wiki.record_decision(
        VerdictRecord(
            submission_id=corrected.id,
            verdict=Verdict(
                decision=VerdictDecision.ACCEPT, kind=SubmissionKind.CORRECTION, judge=JUDGE
            ),
            decided_at=LATER,
        ),
        (second,),
        (ClaimEnd(claim_id=first.id, kind=ClaimEndKind.SUPERSEDED, ended_at=LATER, by=second.id),),
    )

    history = wiki.history(SUBJECT)

    assert [entry.record for entry in history] == [first, second]
    assert history[0].end is not None and history[0].end.by == second.id
    assert wiki.standing(SUBJECT, "", GIVEN).claim == first
    assert wiki.standing(SUBJECT, "", LATER).claim == second


def test_an_overlay_stands_in_place_while_it_lives_and_the_base_returns(
    wiki: WikiRepository,
) -> None:
    base = accepted(wiki, submitted(wiki))
    detour = accepted(
        wiki,
        submitted(
            wiki,
            Submission(
                claims=(claim(lifetime=short_lived(hours=6)),),
                evidence=(evidence(),),
                kind=SubmissionKind.OVERLAY,
            ),
            at=LATER,
        ),
        SubmissionKind.OVERLAY,
        at=LATER,
        covers=base.id,
    )

    during = wiki.standing(SUBJECT, "", LATER)
    after = wiki.standing(SUBJECT, "", GIVEN + timedelta(hours=6))

    assert (during.claim, during.base, during.overlay) == (detour, base, detour)
    assert (after.claim, after.overlay) == (base, None)


def test_an_expiry_is_kept_once_so_a_reader_can_count_them(
    wiki: WikiRepository,
) -> None:
    accepted(wiki, submitted(wiki))
    detour = accepted(
        wiki,
        submitted(
            wiki,
            Submission(
                claims=(claim(lifetime=short_lived(hours=2)),),
                evidence=(evidence(),),
                kind=SubmissionKind.OVERLAY,
            ),
            at=LATER,
        ),
        SubmissionKind.OVERLAY,
        at=LATER,
    )

    assert wiki.record_expiries(GIVEN + timedelta(hours=1)) == ()

    (expired,) = wiki.record_expiries(GIVEN + timedelta(days=1))

    assert (expired.claim_id, expired.kind, expired.ended_at) == (
        detour.id,
        ClaimEndKind.EXPIRED,
        GIVEN + timedelta(hours=2),
    )
    assert wiki.record_expiries(GIVEN + timedelta(days=2)) == ()
    assert [entry.end for entry in wiki.history(SUBJECT)] == [None, expired]


def test_a_retired_claim_stops_standing_and_stays_in_history(
    wiki: WikiRepository,
) -> None:
    kept = accepted(wiki, submitted(wiki))
    closing = submitted(wiki, at=LATER)
    wiki.record_decision(
        VerdictRecord(
            submission_id=closing.id,
            verdict=Verdict(
                decision=VerdictDecision.ACCEPT,
                kind=SubmissionKind.CORRECTION,
                judge=JUDGE,
                rests_on=(kept.id,),
            ),
            decided_at=LATER,
        ),
        (),
        (
            ClaimEnd(
                claim_id=kept.id,
                kind=ClaimEndKind.RETIRED,
                ended_at=LATER,
                by=closing.id,
                reason="The street is closed for good.",
            ),
        ),
    )

    (entry,) = wiki.history(SUBJECT)

    assert entry.end is not None and entry.end.reason == "The street is closed for good."
    assert wiki.standing(SUBJECT, "", LATER).claim is None
    assert wiki.standing(SUBJECT, "", GIVEN).claim == kept


def test_a_claim_ends_once(
    wiki: WikiRepository,
) -> None:
    kept = accepted(wiki, submitted(wiki))
    retired = ClaimEnd(
        claim_id=kept.id, kind=ClaimEndKind.RETIRED, ended_at=LATER, reason="Closed."
    )
    accepted(wiki, submitted(wiki, at=LATER), at=LATER, ends=(retired,))

    with pytest.raises(WikiConflictError, match="already ended"):
        accepted(wiki, submitted(wiki, at=LATER), at=LATER, ends=(retired,))

    with pytest.raises(WikiConflictError, match="not kept"):
        accepted(
            wiki,
            submitted(wiki, at=LATER),
            at=LATER,
            ends=(
                ClaimEnd(claim_id=uuid4(), kind=ClaimEndKind.RETIRED, ended_at=LATER, reason="?"),
            ),
        )


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "superseded"},
        {"kind": "retired"},
        {"kind": "retired", "reason": "  "},
    ],
)
def test_an_end_names_what_replaced_a_claim_or_why_it_was_retired(
    fields: dict[str, str],
) -> None:
    with pytest.raises(ValueError):
        ClaimEnd.model_validate({"claim_id": str(uuid4()), "ended_at": GIVEN, **fields})


# One database, many processes


def test_another_process_reads_what_one_kept(
    tmp_path: Path,
) -> None:
    path = tmp_path / "azathoth.db"
    path.touch()
    writer = open_repositories(path).wiki
    writer.add_subject(ROUTE)
    kept = accepted(writer, submitted(writer))

    reader = open_repositories(path).wiki

    assert reader.subject(SUBJECT) == ROUTE
    assert reader.standing(SUBJECT, "", datetime.now(UTC)).claim == kept
