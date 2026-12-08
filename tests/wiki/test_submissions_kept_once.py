"""Tests that a submission made again is kept once, and counted (ADR 0166).

The same submission made again, to the same place, folds into the one kept
while that one waits, was rejected or found insufficient, or was accepted
and every claim it made still stands. Once one of its claims has ended, the
same submission says something again that the wiki stopped holding, and is
kept as a new one, for the judge to decide.
"""

import sqlite3
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.wiki import (
    InMemoryRunMemory,
    InMemoryWikiRepository,
    ReceiptState,
    RunMemory,
    SQLiteRunMemory,
    SQLiteWikiRepository,
    Submission,
    SubmissionKind,
    SubmissionRecord,
    Verdict,
    VerdictDecision,
    WikiAccess,
    WikiConflictError,
    WikiJudging,
    WikiRepository,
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

FIRST_RUN = UUID("c1660000-0000-4000-8000-000000000301")

SECOND_RUN = UUID("c1660000-0000-4000-8000-000000000302")

OTHER_TREE = UUID("c1660000-0000-4000-8000-000000000303")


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


def route(
    **changes: object,
) -> Submission:
    """Return a claim of the route on one item of evidence, changed as asked."""

    fields: dict[str, object] = {"claims": (claim(),), "evidence": (evidence(),)}
    fields.update(changes)

    return Submission.model_validate(fields)


def submit(
    stores: tuple[WikiRepository, RunMemory],
    submission: Submission,
    *,
    root: UUID | None = None,
    production: bool = True,
    attempt: int = 1,
    at: datetime = GIVEN,
) -> UUID:
    """Submit as an attempt of a step of a tree's root, or outside any run; return its id."""

    attempted = None if root is None else step(production=production, root=root, attempt=attempt)

    return WikiAccess(*stores).submit(submission, step=attempted, now=at).submission_id


def kept(
    wiki: WikiRepository,
    submission_id: UUID,
) -> SubmissionRecord:
    record = wiki.submission(submission_id)

    assert record is not None

    return record


def decide(
    wiki: WikiRepository,
    submission_id: UUID,
    decision: VerdictDecision,
    *,
    kind: SubmissionKind | None = SubmissionKind.NEW_FACT,
    at: datetime = LATER,
) -> None:
    WikiJudging(wiki).record_verdict(
        submission_id,
        Verdict(
            decision=decision,
            kind=kind if decision == VerdictDecision.ACCEPT else None,
            reason="No one named the road." if decision == VerdictDecision.REJECT else "",
            missing=("Which day?",) if decision == VerdictDecision.INSUFFICIENT else (),
            judge=JUDGE,
        ),
        judge=JUDGE,
        now=at,
    )


# Folding


def test_a_waiting_submission_made_again_is_kept_once_and_counted(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    first = submit(stores, route(), root=FIRST_RUN, at=GIVEN)
    again = submit(stores, route(evidence=(evidence(given_at=LATER),)), root=SECOND_RUN, at=LATER)
    record = kept(wiki, first)

    assert again == first
    assert (record.times_submitted, record.last_submitted_at) == (2, LATER)
    assert record.submitted_at == GIVEN
    assert record.resubmitted is not None and record.resubmitted.last_run_id == SECOND_RUN
    assert record.evidence[0].seen.times == 2
    assert [found.id for found in wiki.submissions(SUBJECT)] == [first]


def test_the_same_submission_in_another_order_is_the_same_submission(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    both = route(
        claims=(claim(), claim(subject=OTHER_SUBJECT)),
        evidence=(evidence(), evidence(source="source-18")),
    )
    reordered = route(
        claims=(claim(subject=OTHER_SUBJECT), claim()),
        evidence=(evidence(source="source-18"), evidence()),
    )
    stores[0].add_subject(PARK)

    assert submit(stores, both) == submit(stores, reordered, at=LATER)


@pytest.mark.parametrize("decision", [VerdictDecision.REJECT, VerdictDecision.INSUFFICIENT])
def test_a_refused_submission_made_again_keeps_its_verdict(
    stores: tuple[WikiRepository, RunMemory],
    decision: VerdictDecision,
) -> None:
    wiki, _ = stores
    first = submit(stores, route())
    decide(wiki, first, decision)
    again = submit(stores, route(), at=LATER + timedelta(hours=1))
    receipt = wiki.receipt(again)

    assert again == first
    assert receipt is not None and receipt.state != ReceiptState.WAITING
    assert kept(wiki, first).times_submitted == 2


def test_an_accepted_submission_made_again_while_its_claims_stand_is_kept_once(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    first = submit(stores, route())
    decide(wiki, first, VerdictDecision.ACCEPT)

    assert submit(stores, route(), at=LATER + timedelta(hours=1)) == first
    assert len(wiki.history(SUBJECT)) == 1


def test_a_submission_made_again_after_its_claim_was_corrected_is_a_new_one(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    first = submit(stores, route())
    decide(wiki, first, VerdictDecision.ACCEPT)
    correction = submit(stores, route(evidence=(evidence(source="source-18"),)), at=LATER)
    decide(
        wiki,
        correction,
        VerdictDecision.ACCEPT,
        kind=SubmissionKind.CORRECTION,
        at=LATER + timedelta(minutes=1),
    )

    again = submit(stores, route(), at=LATER + timedelta(hours=1))
    receipt = wiki.receipt(again)

    assert again != first
    assert receipt is not None and receipt.state == ReceiptState.WAITING
    assert kept(wiki, first).times_submitted == 1
    assert kept(wiki, again).evidence[0].seen.times == 2


def test_a_submission_made_again_after_its_claim_lived_out_is_a_new_one(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    brief = route(claims=(claim(lifetime=short_lived(hours=6)),))
    first = submit(stores, brief)
    decide(wiki, first, VerdictDecision.ACCEPT)

    assert submit(stores, brief, at=GIVEN + timedelta(hours=2)) == first
    assert submit(stores, brief, at=GIVEN + timedelta(hours=7)) != first


# Keys


def test_each_attempt_that_made_it_again_answers_with_the_submission_kept(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    first = submit(stores, route(), root=FIRST_RUN)
    again = submit(stores, route(), root=SECOND_RUN, at=LATER)
    replayed = submit(stores, route(), root=SECOND_RUN, at=LATER)

    assert first == again == replayed
    assert kept(wiki, first).times_submitted == 2
    assert kept(wiki, first).evidence[0].seen.times == 2


def test_another_submission_under_an_attempts_key_is_refused(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    submit(stores, route(), root=FIRST_RUN)

    with pytest.raises(WikiConflictError, match="Another submission"):
        submit(stores, route(claims=(claim(scope="winter"),)), root=FIRST_RUN)


# A tree's own memory


def test_a_tree_keeps_a_submission_made_again_once_apart_from_every_other_tree(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    _, memory = stores
    first = submit(stores, route(), root=FIRST_RUN, production=False)
    again = submit(stores, route(), root=FIRST_RUN, production=False, attempt=2, at=LATER)
    other = submit(stores, route(), root=OTHER_TREE, production=False)

    (kept_once,) = memory.submissions(FIRST_RUN)

    assert first == again != other
    assert kept_once.times_submitted == 2
    assert memory.submissions(OTHER_TREE)[0].times_submitted == 1


# What the database holds


def test_a_thousand_submissions_made_again_are_kept_as_one(
    tmp_path: Path,
) -> None:
    path = tmp_path / "azathoth.db"
    stores = (SQLiteWikiRepository(path), SQLiteRunMemory(path))
    stores[0].add_subject(ROUTE)

    for minute in range(1_000):
        submit(stores, route(), at=GIVEN + timedelta(minutes=minute))

    with sqlite3.connect(path) as connection:
        counts = [
            connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("wiki_submissions", "wiki_evidence", "wiki_submission_subjects")
        ]

    (record,) = stores[0].submissions(SUBJECT)

    assert counts == [1, 1, 1]
    assert (record.times_submitted, record.evidence[0].seen.times) == (1_000, 1_000)
