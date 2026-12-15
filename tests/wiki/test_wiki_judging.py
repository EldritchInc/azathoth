"""Tests for the seams the judging and weighing workflows reach the wiki through (ADR 0165)."""

import itertools
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from azathoth.wiki import (
    Claim,
    InMemoryRunMemory,
    InMemoryWikiRepository,
    Reader,
    ReceiptState,
    RunMemory,
    SQLiteRunMemory,
    SQLiteWikiRepository,
    Submission,
    SubmissionKind,
    Verdict,
    VerdictDecision,
    WikiAccess,
    WikiJudging,
    WikiJudgingError,
    WikiRepository,
    WorkflowRevision,
    evidence_digest,
    times_seen,
)
from tests.wiki.test_wiki_access import step
from tests.wiki.test_wiki_shapes import (
    GIVEN,
    JUDGE,
    OTHER_SUBJECT,
    SUBJECT,
    claim,
    evidence,
    short_lived,
)
from tests.wiki.test_wiki_storage import PARK, ROUTE

LATER = GIVEN + timedelta(hours=1)

FILED = Reader(compartments=frozenset({"everyone", "compartment-a"}))
"""A reader that holds the compartment the test evidence is filed in."""

WEIGHER = WorkflowRevision(workflow_id=UUID("c1650000-0000-4000-8000-000000000601"), revision=2)


@pytest.fixture(params=["memory", "sqlite"])
def stores(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[tuple[WikiRepository, RunMemory]]:
    """Return a wiki that knows the route, and the trees' memory, in memory and in SQLite."""

    if request.param == "memory":
        wiki: WikiRepository = InMemoryWikiRepository()
        memory: RunMemory = InMemoryRunMemory()
    else:
        wiki = SQLiteWikiRepository(tmp_path / "azathoth.db")
        memory = SQLiteRunMemory(tmp_path / "azathoth.db")

    wiki.add_subject(ROUTE)

    yield wiki, memory


_TOLD = itertools.count()
"""Tells each submission apart, so none is the same submission made again (ADR 0166)."""


def submit(
    stores: tuple[WikiRepository, RunMemory],
    *claims: Claim,
    kind: SubmissionKind | None = None,
    at: datetime = GIVEN,
    **fields: Any,
) -> UUID:
    """Submit claims of the route outside any run; return the submission's id."""

    return (
        WikiAccess(*stores)
        .submit(
            Submission(
                claims=claims or (claim(),),
                evidence=(evidence(content={"told": next(_TOLD)}),),
                kind=kind,
                **fields,
            ),
            step=None,
            now=at,
        )
        .submission_id
    )


def accepting(
    kind: SubmissionKind = SubmissionKind.NEW_FACT,
    **fields: Any,
) -> Verdict:
    """Return the judge's acceptance of a kind."""

    return Verdict(decision=VerdictDecision.ACCEPT, kind=kind, judge=JUDGE, **fields)


# Who may decide


def test_only_a_verdict_of_the_instances_judge_is_kept(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    submission = submit(stores)
    other = WorkflowRevision(workflow_id=JUDGE.workflow_id, revision=JUDGE.revision + 1)

    with pytest.raises(WikiJudgingError, match="this instance's judge is"):
        WikiJudging(wiki).record_verdict(submission, accepting(), judge=other, now=GIVEN)

    assert wiki.verdict(submission) is None


def test_a_trees_own_memory_is_never_judged(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, memory = stores
    receipt = WikiAccess(wiki, memory).submit(
        Submission(claims=(claim(),), evidence=(evidence(),)), step=step(production=False)
    )

    with pytest.raises(WikiJudgingError, match="never judged"):
        WikiJudging(wiki).record_verdict(receipt.submission_id, accepting(), judge=JUDGE)


def test_a_submission_is_decided_once(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    submission = submit(stores)
    judging = WikiJudging(wiki)
    judging.record_verdict(submission, accepting(), judge=JUDGE, now=GIVEN)

    with pytest.raises(WikiJudgingError, match="already decided"):
        judging.record_verdict(submission, accepting(), judge=JUDGE, now=LATER)


# What a verdict does


def test_a_rejection_and_a_short_submission_change_nothing_that_stands(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    judging = WikiJudging(wiki)
    rejected = judging.record_verdict(
        submit(stores),
        Verdict(decision=VerdictDecision.REJECT, reason="No one named the road.", judge=JUDGE),
        judge=JUDGE,
        run_id=UUID(int=5),
        now=LATER,
    )
    short = judging.record_verdict(
        submit(stores),
        Verdict(decision=VerdictDecision.INSUFFICIENT, missing=("Which day?",), judge=JUDGE),
        judge=JUDGE,
        now=LATER,
    )

    assert (rejected.state, short.state) == (ReceiptState.REJECTED, ReceiptState.INSUFFICIENT)
    assert wiki.history(SUBJECT) == ()
    assert wiki.verdict(rejected.submission_id) is not None


def test_an_accepted_new_fact_stands_with_the_subject_it_introduced(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    submission = submit(stores, claim(subject=OTHER_SUBJECT), subjects=(PARK,))
    receipt = WikiJudging(wiki).record_verdict(submission, accepting(), judge=JUDGE, now=GIVEN)
    standing = wiki.standing(OTHER_SUBJECT, "", GIVEN).claim

    assert receipt.state == ReceiptState.ACCEPTED
    assert wiki.subject(OTHER_SUBJECT) == PARK
    assert standing is not None
    assert (standing.submission_id, standing.kind, standing.covers) == (
        submission,
        SubmissionKind.NEW_FACT,
        None,
    )


def test_a_new_fact_stands_only_where_no_claim_does(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    judging = WikiJudging(wiki)
    judging.record_verdict(submit(stores), accepting(), judge=JUDGE, now=GIVEN)
    again = submit(stores, at=LATER)

    with pytest.raises(WikiJudgingError, match="accept it as a correction"):
        judging.record_verdict(again, accepting(), judge=JUDGE, now=LATER)

    receipt = wiki.receipt(again)

    assert receipt is not None and receipt.state == ReceiptState.WAITING


def test_an_accepted_correction_supersedes_the_claim_standing(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    judging = WikiJudging(wiki)
    judging.record_verdict(submit(stores), accepting(), judge=JUDGE, now=GIVEN)
    first = wiki.standing(SUBJECT, "", GIVEN).claim
    judging.record_verdict(
        submit(stores, at=LATER), accepting(SubmissionKind.CORRECTION), judge=JUDGE, now=LATER
    )
    second = wiki.standing(SUBJECT, "", LATER).claim

    assert first is not None and second is not None
    assert second.covers == first.id
    assert [entry.end.by if entry.end else None for entry in wiki.history(SUBJECT)] == [
        second.id,
        None,
    ]


def test_a_correction_replaces_a_claim_that_stands(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    with pytest.raises(WikiJudgingError, match="accept it as a new fact"):
        WikiJudging(stores[0]).record_verdict(
            submit(stores), accepting(SubmissionKind.CORRECTION), judge=JUDGE, now=GIVEN
        )


def test_an_accepted_overlay_covers_the_claim_while_it_lives(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    judging = WikiJudging(wiki)
    judging.record_verdict(submit(stores), accepting(), judge=JUDGE, now=GIVEN)
    base = wiki.standing(SUBJECT, "", GIVEN).base
    judging.record_verdict(
        submit(stores, claim(lifetime=short_lived(hours=6)), at=LATER),
        accepting(SubmissionKind.OVERLAY),
        judge=JUDGE,
        now=LATER,
    )

    during = wiki.standing(SUBJECT, "", LATER)
    after = wiki.standing(SUBJECT, "", GIVEN + timedelta(hours=6))

    assert base is not None and during.overlay is not None
    assert (during.base, during.overlay.covers, after.claim) == (base, base.id, base)


def test_a_judge_accepts_as_the_kind_declared_and_an_overlay_only_if_it_ends(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    judging = WikiJudging(stores[0])

    with pytest.raises(WikiJudgingError, match="submitted as new_fact"):
        judging.record_verdict(
            submit(stores, kind=SubmissionKind.NEW_FACT),
            accepting(SubmissionKind.OVERLAY),
            judge=JUDGE,
        )

    with pytest.raises(WikiJudgingError, match="short-lived; the claim"):
        judging.record_verdict(submit(stores), accepting(SubmissionKind.OVERLAY), judge=JUDGE)


def test_a_verdict_rests_only_on_claims_kept(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    with pytest.raises(WikiJudgingError, match="not kept"):
        WikiJudging(stores[0]).record_verdict(
            submit(stores), accepting(rests_on=(uuid4(),)), judge=JUDGE
        )


# Weights


def test_a_weight_answers_for_a_claim_while_its_evidence_is_the_one_weighed(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    judging = WikiJudging(wiki)
    judging.record_verdict(submit(stores), accepting(), judge=JUDGE, now=GIVEN)
    claim_id = wiki.history(SUBJECT)[0].record.id
    digest = evidence_digest(judging.claim_evidence(claim_id))

    kept = judging.record_weight(
        claim_id, {"confidence": 0.8}, weigher=WEIGHER, evidence=digest, now=LATER
    )
    again = judging.record_weight(
        claim_id, {"confidence": 0.1}, weigher=WEIGHER, evidence=digest, now=LATER
    )
    narrower = judging.record_weight(
        claim_id, {"confidence": 0.4}, weigher=WEIGHER, evidence=digest, reader=FILED
    )

    assert again == kept
    assert judging.weight(claim_id, weigher=WEIGHER) == kept
    assert judging.weight(claim_id, weigher=WEIGHER, reader=FILED) == narrower
    assert narrower.view == FILED.view != ""
    assert (
        judging.weight(
            claim_id, weigher=WorkflowRevision(workflow_id=WEIGHER.workflow_id, revision=3)
        )
        is None
    )


def test_a_weight_of_evidence_no_longer_the_claims_is_refused(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    judging = WikiJudging(wiki)
    judging.record_verdict(submit(stores), accepting(), judge=JUDGE, now=GIVEN)
    claim_id = wiki.history(SUBJECT)[0].record.id

    with pytest.raises(WikiJudgingError, match="weigh it again"):
        judging.record_weight(claim_id, 0.5, weigher=WEIGHER, evidence="0" * 64)

    with pytest.raises(WikiJudgingError, match="not kept"):
        judging.record_weight(uuid4(), 0.5, weigher=WEIGHER, evidence="0" * 64)


def test_a_weight_answers_however_often_its_evidence_is_seen_again(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, memory = stores
    access = WikiAccess(wiki, memory)
    judging = WikiJudging(wiki)
    first = access.submit(
        Submission(claims=(claim(),), evidence=(evidence(),)), step=None, now=GIVEN
    ).submission_id
    judging.record_verdict(first, accepting(), judge=JUDGE, now=GIVEN)
    claim_id = wiki.history(SUBJECT)[0].record.id
    digest = evidence_digest(judging.claim_evidence(claim_id))
    kept = judging.record_weight(claim_id, 0.7, weigher=WEIGHER, evidence=digest, now=LATER)

    access.submit(
        Submission(claims=(claim(scope="winter"),), evidence=(evidence(given_at=LATER),)),
        step=None,
        now=LATER,
    )

    (seen,) = judging.claim_evidence(claim_id)

    assert seen.seen.times == 2
    assert evidence_digest(judging.claim_evidence(claim_id)) == digest
    assert judging.weight(claim_id, weigher=WEIGHER) == kept


def test_a_weight_of_evidence_seen_more_often_is_kept_beside_the_earlier_and_answers(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, memory = stores
    access = WikiAccess(wiki, memory)
    judging = WikiJudging(wiki)
    first = access.submit(
        Submission(claims=(claim(),), evidence=(evidence(),)), step=None, now=GIVEN
    ).submission_id
    judging.record_verdict(first, accepting(), judge=JUDGE, now=GIVEN)
    claim_id = wiki.history(SUBJECT)[0].record.id
    digest = evidence_digest(judging.claim_evidence(claim_id))
    once = judging.record_weight(claim_id, 0.7, weigher=WEIGHER, evidence=digest, now=GIVEN, seen=1)

    access.submit(
        Submission(claims=(claim(scope="winter"),), evidence=(evidence(given_at=LATER),)),
        step=None,
        now=LATER,
    )
    seen = times_seen(judging.claim_evidence(claim_id))
    twice = judging.record_weight(
        claim_id, 0.9, weigher=WEIGHER, evidence=digest, now=LATER, seen=seen
    )

    assert (once.seen, twice.seen) == (1, 2)
    assert wiki.weights(claim_id) == (once, twice)
    assert judging.weight(claim_id, weigher=WEIGHER) == twice
    assert judging.record_weight(claim_id, 0.1, weigher=WEIGHER, evidence=digest, seen=2) == twice
