"""Tests for what makes evidence, and a submission, the same one seen again (ADR 0166).

Evidence is the same when it says the same thing from the same source, in
the same compartments, of the same kind, attested alike and under the same
label: when it was given, when it was recorded and which run sent it are
counted in its sighting instead. A submission is the same when it is
written to the same place and proposes the same claims on the same
evidence.
"""

from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.context import Caller
from azathoth.sensitivity import Sensitivity
from azathoth.wiki import (
    EvidenceSighting,
    RecordedEvidence,
    Submission,
    SubmissionKind,
    evidence_identity,
    record_evidence,
    submission_identity,
)
from tests.wiki.test_wiki_shapes import GIVEN, OTHER_SUBJECT, claim, evidence
from tests.wiki.test_wiki_storage import PARK, ROUTE

LATER = GIVEN + timedelta(hours=1)

EARLIER = GIVEN - timedelta(hours=1)

RUN = UUID("c1660000-0000-4000-8000-000000000101")

OTHER_RUN = UUID("c1660000-0000-4000-8000-000000000102")

TREE = UUID("c1660000-0000-4000-8000-000000000103")


# What makes evidence the same


def test_evidence_given_again_later_is_the_same_evidence() -> None:
    assert evidence_identity(evidence()) == evidence_identity(evidence(given_at=LATER))
    assert evidence_identity(evidence(compartments=("b", "a"))) == evidence_identity(
        evidence(compartments=("a", "b"))
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"source": "source-18"},
        {"compartments": ("compartment-b",)},
        {"compartments": ("compartment-a", "compartment-b")},
        {"kind": "photo"},
        {"content": {"said": "Take Surf Ave."}},
        {"source_is_caller": True},
    ],
)
def test_evidence_that_says_anything_else_is_other_evidence(
    changes: dict[str, Any],
) -> None:
    assert evidence_identity(evidence(**changes)) != evidence_identity(evidence())


def test_attested_and_more_sensitive_evidence_is_other_evidence() -> None:
    said = evidence(source="Ada", source_is_caller=True)

    assert evidence_identity(said, attested=True) != evidence_identity(said)
    assert evidence_identity(said, sensitivity=Sensitivity.RESTRICTED) != evidence_identity(said)
    assert evidence_identity(said, sensitivity=Sensitivity.PUBLIC) != evidence_identity(said)
    assert evidence_identity(said, sensitivity=Sensitivity.INTERNAL) == evidence_identity(said)


def test_an_identity_is_a_digest() -> None:
    assert re_digest(evidence_identity(evidence()))


def re_digest(
    value: str,
) -> bool:
    return len(value) == 64 and all(character in "0123456789abcdef" for character in value)


# Recorded evidence is named by its identity


def test_recorded_evidence_is_named_by_its_identity_and_first_sighting() -> None:
    recorded = RecordedEvidence.first(
        evidence(), recorded_at=LATER, run_id=RUN, sensitivity=Sensitivity.RESTRICTED
    )

    assert recorded.id == evidence_identity(evidence(), sensitivity=Sensitivity.RESTRICTED)
    assert recorded.seen == EvidenceSighting(
        times=1,
        first_given_at=GIVEN,
        last_given_at=GIVEN,
        first_recorded_at=LATER,
        last_recorded_at=LATER,
        first_run_id=RUN,
        last_run_id=RUN,
    )


def test_recorded_evidence_named_otherwise_is_refused() -> None:
    recorded = RecordedEvidence.first(evidence(), recorded_at=GIVEN)

    with pytest.raises(ValidationError, match="named by its identity"):
        RecordedEvidence.model_validate({**recorded.model_dump(mode="json"), "id": "0" * 64})


def test_the_same_evidence_submitted_twice_is_recorded_under_one_name() -> None:
    submission = Submission(claims=(claim(),), evidence=(evidence(),))
    again = Submission(claims=(claim(),), evidence=(evidence(given_at=LATER),))

    (first,) = record_evidence(submission, caller=None, run_id=RUN, now=GIVEN)
    (second,) = record_evidence(again, caller=None, run_id=OTHER_RUN, now=LATER)

    assert first.id == second.id
    assert (first.seen.first_run_id, second.seen.first_run_id) == (RUN, OTHER_RUN)


def test_attested_evidence_is_named_apart_from_unattested() -> None:
    submission = Submission(
        claims=(claim(),), evidence=(evidence(source="Ada", source_is_caller=True),)
    )

    (attested,) = record_evidence(
        submission, caller=Caller(principal="Ada", authenticated=True), run_id=None, now=GIVEN
    )
    (unattested,) = record_evidence(
        submission, caller=Caller(principal="Ada"), run_id=None, now=GIVEN
    )

    assert attested.attested and not unattested.attested
    assert attested.id != unattested.id


def test_a_submission_gives_each_item_of_evidence_once() -> None:
    with pytest.raises(ValidationError, match="gives each item of evidence once"):
        Submission(claims=(claim(),), evidence=(evidence(), evidence(given_at=LATER)))


# Sightings


def test_a_sighting_counts_each_time_and_keeps_the_first_and_last() -> None:
    first = EvidenceSighting.first(given_at=GIVEN, recorded_at=GIVEN, run_id=RUN)
    again = first.seen_again(given_at=EARLIER, recorded_at=LATER, run_id=OTHER_RUN)
    late = again.seen_again(given_at=LATER, recorded_at=LATER + timedelta(minutes=1), run_id=None)

    assert (again.times, again.first_given_at, again.last_given_at) == (2, EARLIER, GIVEN)
    assert (again.first_run_id, again.last_run_id) == (RUN, OTHER_RUN)
    assert (late.times, late.last_given_at, late.last_run_id) == (3, LATER, None)
    assert late.first_recorded_at == GIVEN
    assert first.times == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"times": 0},
        {"first_given_at": LATER},
        {"first_recorded_at": LATER},
    ],
)
def test_a_sighting_is_seen_at_least_once_and_first_before_last(
    changes: dict[str, Any],
) -> None:
    fields = EvidenceSighting.first(given_at=GIVEN, recorded_at=GIVEN, run_id=None).model_dump()

    with pytest.raises(ValidationError):
        EvidenceSighting.model_validate({**fields, **changes})


# What makes a submission the same


def recorded(
    submission: Submission,
) -> tuple[RecordedEvidence, ...]:
    return record_evidence(submission, caller=None, run_id=None, now=GIVEN)


def identity(
    submission: Submission,
    root_run_id: UUID | None = None,
) -> str:
    return submission_identity(submission, recorded(submission), root_run_id=root_run_id)


def test_a_submission_given_again_in_another_order_is_the_same_submission() -> None:
    both = Submission(
        subjects=(ROUTE, PARK),
        claims=(claim(), claim(subject=OTHER_SUBJECT)),
        evidence=(evidence(), evidence(source="source-18")),
    )
    reordered = Submission(
        subjects=(PARK, ROUTE),
        claims=(claim(subject=OTHER_SUBJECT), claim()),
        evidence=(evidence(source="source-18", given_at=LATER), evidence(given_at=LATER)),
    )

    assert identity(both) == identity(reordered)


@pytest.mark.parametrize(
    "other",
    [
        Submission(claims=(claim(scope="winter"),), evidence=(evidence(),)),
        Submission(claims=(claim(),), evidence=(evidence(source="source-18"),)),
        Submission(claims=(claim(),), evidence=(evidence(),), kind=SubmissionKind.NEW_FACT),
        Submission(subjects=(ROUTE,), claims=(claim(),), evidence=(evidence(),)),
    ],
)
def test_a_submission_proposing_anything_else_is_another_submission(
    other: Submission,
) -> None:
    assert identity(other) != identity(Submission(claims=(claim(),), evidence=(evidence(),)))


def test_a_submission_written_elsewhere_is_another_submission() -> None:
    submission = Submission(claims=(claim(),), evidence=(evidence(),))

    assert identity(submission) != identity(submission, TREE)
    assert identity(submission, TREE) == identity(submission, TREE)
