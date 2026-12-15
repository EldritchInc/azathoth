"""Tests for the submissions waiting on a judge, and the judge's and weigher's attempts (ADR 0169).

Waiting submissions are the wiki's submissions with no verdict, oldest
first. A judge run that failed, gave an answer that is no verdict, or was
refused is kept as an attempt of that submission by that judge revision,
in the order they were made; a weigher run that came to no weight is kept
the same way, as an attempt of that claim by that weigher revision.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.wiki import (
    InMemoryWikiJudgingAttempts,
    InMemoryWikiRepository,
    InMemoryWikiWeighingAttempts,
    JudgeRevision,
    JudgingAttempt,
    JudgingAttemptOutcome,
    SQLiteWikiJudgingAttempts,
    SQLiteWikiRepository,
    SQLiteWikiWeighingAttempts,
    WeighingAttempt,
    WikiJudging,
    WikiJudgingAttempts,
    WikiRepository,
    WikiWeighingAttempts,
    WorkflowRevision,
)
from tests.wiki.test_wiki_shapes import GIVEN, JUDGE, verdict
from tests.wiki.test_wiki_storage import ROUTE, submitted

SUBMISSION = UUID("c1680000-0000-4000-8000-000000000401")

OTHER = UUID("c1680000-0000-4000-8000-000000000402")

AT = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

CLAIM = UUID("c1680000-0000-4000-8000-000000000403")

WEIGHER = WorkflowRevision(workflow_id=UUID("c1680000-0000-4000-8000-000000000404"), revision=1)


def attempt(
    number: int = 1,
    *,
    submission_id: UUID = SUBMISSION,
    outcome: JudgingAttemptOutcome = JudgingAttemptOutcome.FAILED,
    judge: JudgeRevision = JUDGE,
) -> JudgingAttempt:
    return JudgingAttempt(
        submission_id=submission_id,
        judge=judge,
        attempt=number,
        outcome=outcome,
        message="Production workflow execution failed.",
        invocation_id=UUID(int=number),
        run_id=None,
        at=AT + timedelta(minutes=number),
    )


@pytest.fixture(params=["memory", "sqlite"])
def attempts(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[WikiJudgingAttempts]:
    yield (
        InMemoryWikiJudgingAttempts()
        if request.param == "memory"
        else SQLiteWikiJudgingAttempts(tmp_path / "azathoth.db")
    )


def weighing_attempt(
    number: int = 1,
    *,
    claim_id: UUID = CLAIM,
    outcome: JudgingAttemptOutcome = JudgingAttemptOutcome.FAILED,
) -> WeighingAttempt:
    return WeighingAttempt(
        claim_id=claim_id,
        weigher=WEIGHER,
        attempt=number,
        outcome=outcome,
        message="Production workflow execution failed.",
        invocation_id=UUID(int=number),
        run_id=None,
        at=AT + timedelta(minutes=number),
    )


@pytest.fixture(params=["memory", "sqlite"])
def weighing_attempts(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[WikiWeighingAttempts]:
    yield (
        InMemoryWikiWeighingAttempts()
        if request.param == "memory"
        else SQLiteWikiWeighingAttempts(tmp_path / "azathoth.db")
    )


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


# Waiting


def test_submissions_with_no_verdict_wait_oldest_first(
    wiki: WikiRepository,
) -> None:
    late = submitted(wiki, at=GIVEN + timedelta(hours=2))
    early = submitted(wiki, at=GIVEN)
    decided = submitted(wiki, at=GIVEN + timedelta(hours=1))
    WikiJudging(wiki).record_verdict(decided.id, verdict(), judge=JUDGE)

    assert [record.id for record in wiki.waiting()] == [early.id, late.id]


def test_nothing_waits_in_an_empty_wiki(
    wiki: WikiRepository,
) -> None:
    assert wiki.waiting() == ()


# Attempts


def test_an_attempt_is_kept_with_its_submission_in_the_order_made(
    attempts: WikiJudgingAttempts,
) -> None:
    first = attempts.record(attempt(1))
    other = attempts.record(attempt(1, submission_id=OTHER))
    second = attempts.record(attempt(2, outcome=JudgingAttemptOutcome.UNFIT))

    assert attempts.attempts(SUBMISSION) == (first, second)
    assert attempts.attempts(OTHER) == (other,)
    assert attempts.attempts(UUID(int=99)) == ()


def test_an_attempt_counts_from_1(
    attempts: WikiJudgingAttempts,
) -> None:
    with pytest.raises(ValueError, match="greater than or equal to 1"):
        attempt(0)

    assert attempts.attempts(SUBMISSION) == ()


def test_attempts_outlive_the_store_that_kept_them(
    tmp_path: Path,
) -> None:
    kept = SQLiteWikiJudgingAttempts(tmp_path / "azathoth.db").record(attempt())

    assert SQLiteWikiJudgingAttempts(tmp_path / "azathoth.db").attempts(SUBMISSION) == (kept,)


def test_an_attempt_blocks_its_judge_revision_unless_it_was_refused() -> None:
    assert attempt(outcome=JudgingAttemptOutcome.FAILED).blocks(JUDGE)
    assert attempt(outcome=JudgingAttemptOutcome.UNFIT).blocks(JUDGE)
    assert not attempt(outcome=JudgingAttemptOutcome.REFUSED).blocks(JUDGE)
    assert not attempt().blocks(JudgeRevision(workflow_id=JUDGE.workflow_id, revision=2))


# Weighing attempts


def test_a_weighing_attempt_is_kept_with_its_claim_in_the_order_made(
    weighing_attempts: WikiWeighingAttempts,
) -> None:
    first = weighing_attempts.record(weighing_attempt(1))
    other = weighing_attempts.record(weighing_attempt(1, claim_id=OTHER))
    second = weighing_attempts.record(weighing_attempt(2, outcome=JudgingAttemptOutcome.UNFIT))

    assert weighing_attempts.attempts(CLAIM) == (first, second)
    assert weighing_attempts.attempts(OTHER) == (other,)
    assert weighing_attempts.attempts(UUID(int=99)) == ()


def test_weighing_attempts_outlive_the_store_that_kept_them(
    tmp_path: Path,
) -> None:
    kept = SQLiteWikiWeighingAttempts(tmp_path / "azathoth.db").record(weighing_attempt())

    assert SQLiteWikiWeighingAttempts(tmp_path / "azathoth.db").attempts(CLAIM) == (kept,)


def test_a_weighing_attempt_blocks_its_weigher_revision_unless_it_was_refused() -> None:
    assert weighing_attempt(outcome=JudgingAttemptOutcome.FAILED).blocks(WEIGHER)
    assert not weighing_attempt(outcome=JudgingAttemptOutcome.REFUSED).blocks(WEIGHER)
    assert not weighing_attempt().blocks(
        WorkflowRevision(workflow_id=WEIGHER.workflow_id, revision=2)
    )
