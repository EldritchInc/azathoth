"""Tests for the shapes the wiki keeps: checked for shape, never for meaning (ADR 0165)."""

from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.revisions import json_digest
from azathoth.wiki import (
    Claim,
    Evidence,
    JudgeRevision,
    Lifetime,
    LifetimeBasis,
    LifetimeKind,
    Receipt,
    ReceiptState,
    RecordedEvidence,
    Subject,
    Submission,
    SubmissionKind,
    Verdict,
    VerdictDecision,
    shape_digest,
)

SUBJECT = UUID("c1650000-0000-4000-8000-000000000201")

OTHER_SUBJECT = UUID("c1650000-0000-4000-8000-000000000202")

JUDGE = JudgeRevision(workflow_id=UUID("c1650000-0000-4000-8000-000000000203"), revision=3)

SUBMISSION_ID = UUID("c1650000-0000-4000-8000-000000000204")

GIVEN = datetime(2026, 12, 8, 13, 0, tzinfo=UTC)

TIMELESS = Lifetime(kind=LifetimeKind.TIMELESS, basis=LifetimeBasis.STATED)


def short_lived(
    hours: int = 6,
) -> Lifetime:
    """Return a lifetime that ends some hours after GIVEN, as its source stated."""

    return Lifetime(
        kind=LifetimeKind.SHORT_LIVED,
        basis=LifetimeBasis.STATED,
        until=GIVEN + timedelta(hours=hours),
    )


def claim(
    subject: UUID = SUBJECT,
    scope: str = "",
    lifetime: Lifetime = TIMELESS,
) -> Claim:
    """Return a claim about a subject."""

    return Claim(subject_id=subject, scope=scope, value={"route": "Neptune Ave"}, lifetime=lifetime)


def evidence(
    **changes: Any,
) -> Evidence:
    """Return one item of evidence, changed as asked."""

    fields: dict[str, Any] = {
        "source": "source-17",
        "compartments": ("compartment-a",),
        "kind": "document",
        "content": {"said": "Take Neptune Ave."},
        "given_at": GIVEN,
    }
    fields.update(changes)

    return Evidence.model_validate(fields)


def verdict(
    **changes: Any,
) -> Verdict:
    """Return an accepting verdict, changed as asked."""

    fields: dict[str, Any] = {
        "decision": VerdictDecision.ACCEPT,
        "kind": SubmissionKind.NEW_FACT,
        "judge": JUDGE,
    }
    fields.update(changes)

    return Verdict.model_validate(fields)


# Subjects


def test_a_subject_has_a_name_and_aliases_in_their_composed_form() -> None:
    subject = Subject(id=SUBJECT, name="Café Mila", aliases=("Mila's",))

    assert subject.name == "Café Mila"
    assert subject.aliases == ("Mila's",)


@pytest.mark.parametrize(
    "fields",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "two\nlines"},
        {"name": "x" * 201},
        {"name": "Mila", "aliases": ("mila",)},
        {"name": "Mila", "aliases": ("Café", "CAFÉ")},
    ],
)
def test_a_subject_is_named_once_by_each_name(
    fields: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        Subject.model_validate(fields)


# Lifetimes


def test_a_short_lived_lifetime_ends_at_its_time_in_utc() -> None:
    eastern = timezone(timedelta(hours=-5))
    lifetime = Lifetime(
        kind=LifetimeKind.SHORT_LIVED,
        basis=LifetimeBasis.GUESSED,
        until=datetime(2026, 12, 8, 13, 0, tzinfo=eastern),
    )

    assert lifetime.until == datetime(2026, 12, 8, 18, 0, tzinfo=UTC)
    assert lifetime.live_at(datetime(2026, 12, 8, 17, 59, tzinfo=UTC))
    assert not lifetime.live_at(datetime(2026, 12, 8, 18, 0, tzinfo=UTC))


def test_a_durable_lifetime_may_hint_when_to_recheck_and_lives_on() -> None:
    lifetime = Lifetime(
        kind=LifetimeKind.DURABLE, basis=LifetimeBasis.GUESSED, recheck_after_seconds=86_400
    )

    assert lifetime.live_at(GIVEN + timedelta(days=3650))
    assert TIMELESS.live_at(GIVEN)


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "short_lived", "basis": "stated"},
        {
            "kind": "short_lived",
            "basis": "stated",
            "until": "2026-12-08T18:00:00Z",
            "recheck_after_seconds": 60,
        },
        {"kind": "durable", "basis": "stated", "until": "2026-12-08T18:00:00Z"},
        {"kind": "timeless", "basis": "stated", "recheck_after_seconds": 60},
        {"kind": "durable", "basis": "stated", "recheck_after_seconds": 0},
        {"kind": "short_lived", "basis": "stated", "until": "2026-12-08T18:00:00"},
        {"kind": "forever", "basis": "stated"},
        {"kind": "timeless", "basis": "hoped"},
    ],
)
def test_a_lifetime_says_only_what_its_kind_holds(
    fields: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        Lifetime.model_validate(fields)


# Claims


def test_a_claim_states_a_value_of_a_subject_in_a_scope() -> None:
    scoped = claim(scope="by car")

    assert (scoped.subject_id, scoped.scope, scoped.value) == (
        SUBJECT,
        "by car",
        {"route": "Neptune Ave"},
    )
    assert claim().scope == ""


@pytest.mark.parametrize(
    "changes", [{"value": None}, {"scope": "rush\thour"}, {"scope": "s" * 201}]
)
def test_a_claim_states_something_in_a_scope_it_can_name(
    changes: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        Claim.model_validate({**claim().model_dump(), **changes})


# Evidence


def test_evidence_is_filed_in_its_compartments_in_one_order() -> None:
    filed = evidence(compartments=("zeta", "alpha"))

    assert filed.compartments == ("alpha", "zeta")
    assert filed.source_is_caller is False


@pytest.mark.parametrize(
    "changes",
    [
        {"source": ""},
        {"compartments": ()},
        {"compartments": ("a", "a")},
        {"compartments": ("",)},
        {"compartments": tuple(f"c{index}" for index in range(51))},
        {"kind": ""},
        {"kind": "k" * 101},
        {"content": None},
        {"given_at": datetime(2026, 12, 8, 13, 0)},
    ],
)
def test_evidence_names_its_source_compartments_kind_content_and_time(
    changes: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        evidence(**changes)


def test_the_kind_of_evidence_is_any_name_a_workflow_gives_it() -> None:
    assert evidence(kind="said about someone else").kind == "said about someone else"


def test_only_evidence_its_source_says_is_the_caller_can_be_attested() -> None:
    recorded = RecordedEvidence(
        id=UUID(int=1),
        evidence=evidence(source_is_caller=True),
        recorded_at=GIVEN,
        run_id=UUID(int=2),
        attested=True,
    )

    assert recorded.attested

    with pytest.raises(ValidationError, match="attested"):
        RecordedEvidence(id=UUID(int=1), evidence=evidence(), recorded_at=GIVEN, attested=True)


# Submissions


def test_a_submission_may_leave_its_kind_to_the_judge() -> None:
    submission = Submission(claims=(claim(),), evidence=(evidence(),))

    assert submission.kind is None


def test_an_overlay_lives_a_while() -> None:
    assert (
        Submission(
            claims=(claim(lifetime=short_lived()),),
            evidence=(evidence(),),
            kind=SubmissionKind.OVERLAY,
        ).kind
        == SubmissionKind.OVERLAY
    )

    with pytest.raises(ValidationError, match="short-lived"):
        Submission(claims=(claim(),), evidence=(evidence(),), kind=SubmissionKind.OVERLAY)


@pytest.mark.parametrize(
    "fields",
    [
        {"claims": (), "evidence": (evidence(),)},
        {"claims": (claim(),), "evidence": ()},
        {"claims": (claim(), claim()), "evidence": (evidence(),)},
    ],
)
def test_a_submission_says_one_thing_per_subject_and_scope_on_evidence(
    fields: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        Submission.model_validate(fields)


def test_a_submission_may_say_things_of_several_subjects_and_scopes() -> None:
    submission = Submission(
        claims=(claim(), claim(scope="by car"), claim(subject=OTHER_SUBJECT)),
        evidence=(evidence(),),
        kind=SubmissionKind.NEW_FACT,
    )

    assert len(submission.claims) == 3


# Verdicts


def test_an_acceptance_names_the_kind_it_accepts_and_its_judge() -> None:
    accepted = verdict(rests_on=(UUID(int=7),))

    assert (accepted.kind, accepted.judge, accepted.rests_on) == (
        SubmissionKind.NEW_FACT,
        JUDGE,
        (UUID(int=7),),
    )


def test_a_rejection_says_why_and_a_short_one_says_what_is_missing() -> None:
    rejected = verdict(
        decision=VerdictDecision.REJECT, kind=None, reason="No source names the road."
    )
    short = verdict(
        decision=VerdictDecision.INSUFFICIENT,
        kind=None,
        missing=("Who said the road is closed?",),
    )

    assert rejected.reason == "No source names the road."
    assert short.missing == ("Who said the road is closed?",)


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": None},
        {"missing": ("Anything else?",)},
        {"decision": VerdictDecision.REJECT, "kind": None},
        {"decision": VerdictDecision.REJECT, "kind": None, "reason": "   "},
        {"decision": VerdictDecision.INSUFFICIENT, "kind": None},
        {"decision": VerdictDecision.INSUFFICIENT, "kind": None, "missing": ("",)},
        {"rests_on": (UUID(int=7), UUID(int=7))},
        {"judge": {"workflow_id": str(SUBJECT), "revision": 0}},
    ],
)
def test_a_verdict_carries_what_its_decision_needs_and_no_more(
    changes: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        verdict(**changes)


# Receipts


def test_a_receipt_waits_until_its_submission_is_decided() -> None:
    waiting = Receipt.waiting(SUBMISSION_ID, GIVEN)
    decided = Receipt.decided(waiting, verdict(), GIVEN + timedelta(minutes=1))

    assert (waiting.state, waiting.verdict, waiting.decided_at) == (
        ReceiptState.WAITING,
        None,
        None,
    )
    assert (decided.state, decided.submission_id, decided.submitted_at) == (
        ReceiptState.ACCEPTED,
        SUBMISSION_ID,
        GIVEN,
    )
    assert (
        Receipt.decided(
            waiting,
            verdict(decision=VerdictDecision.INSUFFICIENT, kind=None, missing=("Which day?",)),
            GIVEN,
        ).state
        == ReceiptState.INSUFFICIENT
    )


@pytest.mark.parametrize(
    "fields",
    [
        {"state": "waiting", "verdict": verdict(), "decided_at": GIVEN},
        {"state": "accepted"},
        {"state": "rejected", "verdict": verdict(), "decided_at": GIVEN},
        {"state": "accepted", "verdict": verdict(), "decided_at": GIVEN - timedelta(seconds=1)},
    ],
)
def test_a_receipts_state_is_its_verdicts(
    fields: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        Receipt.model_validate({"submission_id": SUBMISSION_ID, "submitted_at": GIVEN, **fields})


# Digests


def test_a_shape_is_digested_from_its_canonical_json_without_what_it_leaves_unset() -> None:
    submission = Submission(claims=(claim(),), evidence=(evidence(),))

    assert shape_digest(submission) == json_digest(
        submission.model_dump(mode="json", exclude_none=True)
    )
    assert "kind" not in submission.model_dump(mode="json", exclude_none=True)
    assert shape_digest(evidence(compartments=("b", "a"))) == shape_digest(
        evidence(compartments=("a", "b"))
    )
    assert shape_digest(claim()) != shape_digest(claim(scope="by car"))
