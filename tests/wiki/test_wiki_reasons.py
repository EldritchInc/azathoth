"""Tests that a verdict's reasons are shown only to who may see what its judge was given (ADR 0169).

A judge reads every compartment: the submission, what stands where it
claims, and the earlier submissions of its subjects it refused. Its
reasons are worked out from all of that, so a reader who may not see every
item of it is shown the decision, in the receipt's state, and when it was
made, with the verdict withheld.
"""

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.sensitivity import Sensitivity
from azathoth.wiki import (
    EVERYONE_COMPARTMENT,
    CompartmentGrants,
    InMemoryCompartmentGrants,
    InMemoryRunMemory,
    InMemoryWikiRepository,
    Receipt,
    ReceiptState,
    RunMemory,
    SQLiteCompartmentGrants,
    SQLiteRunMemory,
    SQLiteWikiRepository,
    Verdict,
    VerdictDecision,
    WikiAccess,
    WikiJudging,
    WikiRepository,
    caller_compartment,
    judged_records,
    shown_receipt,
)
from tests.wiki.test_wiki_compartments import ALICE, BOB, LATER, PERSON, accept, says, step
from tests.wiki.test_wiki_shapes import GIVEN, JUDGE

LATEST = LATER + timedelta(hours=1)

REASON = "Brian lives in Brooklyn, as Alice says."


@pytest.fixture(params=["memory", "sqlite"])
def stores(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[tuple[WikiRepository, RunMemory, CompartmentGrants]]:
    """Return a wiki that knows the person, the trees' memory and the grants."""

    if request.param == "memory":
        kept: tuple[WikiRepository, RunMemory, CompartmentGrants] = (
            InMemoryWikiRepository(),
            InMemoryRunMemory(),
            InMemoryCompartmentGrants(),
        )
    else:
        path = tmp_path / "azathoth.db"
        kept = (SQLiteWikiRepository(path), SQLiteRunMemory(path), SQLiteCompartmentGrants(path))

    kept[0].add_subject(PERSON)

    yield kept


def reject(
    wiki: WikiRepository,
    submission_id: UUID,
    at: datetime = LATER,
) -> None:
    """Reject a submission as the instance's judge, giving a reason."""

    WikiJudging(wiki).record_verdict(
        submission_id,
        Verdict(decision=VerdictDecision.REJECT, reason=REASON, judge=JUDGE),
        judge=JUDGE,
        now=at,
    )


def rejected_on_alices_word(
    access: WikiAccess,
    wiki: WikiRepository,
) -> tuple[UUID, UUID]:
    """Accept what Alice says in her compartment, then reject what anyone may read against it.

    Return Alice's submission and the rejected one.
    """

    alices = access.submit(says("Brooklyn", caller_compartment(ALICE)), step=None, now=GIVEN)
    accept(wiki, alices.submission_id)
    open_word = access.submit(says("Queens", EVERYONE_COMPARTMENT), step=None, now=LATER)
    reject(wiki, open_word.submission_id, at=LATER + timedelta(minutes=1))

    return alices.submission_id, open_word.submission_id


# What the judge was given


def test_the_judge_was_given_the_submission_and_what_stood_where_it_claims(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    alices, rejected = rejected_on_alices_word(access, wiki)

    assert [record.id for record in judged_records(wiki, rejected)] == [rejected, alices]
    assert [record.id for record in judged_records(wiki, alices)] == [alices]


def test_what_was_refused_before_is_what_the_judge_was_given_too(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    refused = access.submit(says("Bronx", caller_compartment(BOB)), step=None, now=GIVEN)
    reject(wiki, refused.submission_id, at=GIVEN + timedelta(minutes=1))
    later = access.submit(says("Queens", EVERYONE_COMPARTMENT), step=None, now=LATER)
    reject(wiki, later.submission_id, at=LATEST)

    assert [record.id for record in judged_records(wiki, later.submission_id)] == [
        later.submission_id,
        refused.submission_id,
    ]
    assert [record.id for record in judged_records(wiki, refused.submission_id)] == [
        refused.submission_id
    ]


def test_an_undecided_submissions_judge_was_given_nothing_yet(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    waiting = WikiAccess(wiki, memory, grants).submit(
        says("Queens", EVERYONE_COMPARTMENT), step=None, now=GIVEN
    )

    assert judged_records(wiki, waiting.submission_id) == ()


# Who is shown the reasons


def test_a_reader_who_may_not_see_what_the_judge_was_given_is_shown_the_decision_only(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    _, rejected = rejected_on_alices_word(access, wiki)

    bobs = access.receipt(rejected, step=step(BOB, run=2))
    alices = access.receipt(rejected, step=step(ALICE))
    everyone = access.receipt(rejected, step=None)

    assert bobs is not None
    assert (bobs.state, bobs.verdict, bobs.withheld) == (ReceiptState.REJECTED, None, True)
    assert bobs.decided_at == LATER + timedelta(minutes=1)
    assert alices is not None and alices.verdict is not None
    assert (alices.verdict.reason, alices.withheld) == (REASON, False)
    assert everyone == alices


def test_a_reader_whose_label_is_below_what_the_judge_was_given_is_shown_the_decision_only(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    restricted = access.submit(
        says("Brooklyn", EVERYONE_COMPARTMENT),
        step=step(ALICE, label=Sensitivity.RESTRICTED),
        now=GIVEN,
    )
    accept(wiki, restricted.submission_id)
    open_word = access.submit(says("Queens", EVERYONE_COMPARTMENT), step=None, now=LATER)
    reject(wiki, open_word.submission_id, at=LATEST)

    internal = access.receipt(open_word.submission_id, step=step(ALICE, label=Sensitivity.INTERNAL))
    cleared = access.receipt(
        open_word.submission_id, step=step(ALICE, label=Sensitivity.RESTRICTED)
    )

    assert internal is not None and internal.withheld
    assert cleared is not None and not cleared.withheld


def test_a_receipt_withheld_from_a_reader_is_the_same_whoever_asks_after_it_again(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    _, rejected = rejected_on_alices_word(access, wiki)
    receipt = wiki.receipt(rejected)

    assert receipt is not None

    shown = shown_receipt(wiki, receipt, access.reader(step(BOB, run=2)))

    assert shown == receipt.without_verdict()
    assert shown_receipt(wiki, shown, access.reader(step(ALICE))) == shown
    assert Receipt.model_validate_json(shown.model_dump_json()) == shown


def test_a_step_that_submits_again_is_shown_only_the_decision_it_may(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    alices = access.submit(says("Brooklyn", caller_compartment(ALICE)), step=None, now=GIVEN)
    accept(wiki, alices.submission_id)
    first = access.submit(says("Queens", EVERYONE_COMPARTMENT), step=step(BOB, run=2), now=LATER)
    reject(wiki, first.submission_id, at=LATEST)

    again = access.submit(says("Queens", EVERYONE_COMPARTMENT), step=step(BOB, run=3), now=LATEST)

    assert again.submission_id == first.submission_id
    assert (again.state, again.withheld) == (ReceiptState.REJECTED, True)


# A withheld receipt


def test_a_withheld_verdict_is_carried_by_no_receipt() -> None:
    decided = Receipt(
        submission_id=PERSON.id,
        state=ReceiptState.REJECTED,
        submitted_at=GIVEN,
        verdict=Verdict(decision=VerdictDecision.REJECT, reason=REASON, judge=JUDGE),
        decided_at=LATER,
    )
    withheld = decided.without_verdict()

    assert (withheld.verdict, withheld.withheld, withheld.decided_at) == (None, True, LATER)
    assert Receipt.waiting(PERSON.id, GIVEN).without_verdict() == Receipt.waiting(PERSON.id, GIVEN)

    with pytest.raises(ValidationError, match="does not carry it"):
        Receipt.model_validate({**decided.model_dump(), "withheld": True})

    with pytest.raises(ValidationError, match="waiting receipt has no verdict"):
        Receipt.model_validate({**Receipt.waiting(PERSON.id, GIVEN).model_dump(), "withheld": True})

    with pytest.raises(ValidationError, match="carries when it was decided"):
        Receipt.model_validate({**withheld.model_dump(), "decided_at": None})
