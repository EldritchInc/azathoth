"""Tests for who a run writes to the wiki as, and where its submissions go (ADR 0165)."""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from azathoth.context import (
    RUN_CALLER_EVENT_TYPE,
    Caller,
    Context,
    LineageRun,
    LineageStep,
    RunCallerError,
    StepLineage,
    child_lineage,
    create_lineage_event,
    create_run_caller_event,
    decode_step_lineage,
    encode_step_lineage,
    run_caller,
    run_lineage,
    started_for_production,
)
from azathoth.wiki import (
    InMemoryRunMemory,
    InMemoryWikiRepository,
    ReceiptState,
    RunMemory,
    SQLiteRunMemory,
    SQLiteWikiRepository,
    Submission,
    WikiAccess,
    WikiConflictError,
    WikiRepository,
    WikiSubmissionError,
    submission_key,
)
from azathoth.workflows.production_invocation import create_production_invocation
from tests.wiki.test_wiki_shapes import GIVEN, OTHER_SUBJECT, SUBJECT, claim, evidence
from tests.wiki.test_wiki_storage import PARK, ROUTE

WORKFLOW = UUID("c1650000-0000-4000-8000-000000000401")

CHILD_WORKFLOW = UUID("c1650000-0000-4000-8000-000000000402")

ROOT_RUN = UUID("c1650000-0000-4000-8000-000000000403")

OTHER_ROOT_RUN = UUID("c1650000-0000-4000-8000-000000000404")

STEP = UUID("c1650000-0000-4000-8000-000000000405")

ERIS = Caller(principal="Eris Discordia", authenticated=True)


def step(
    *,
    production: bool,
    caller: Caller | None = ERIS,
    root: UUID = ROOT_RUN,
    attempt: int = 1,
) -> StepLineage:
    """Return an attempt of a step of a root run, production or not."""

    return StepLineage(
        step=LineageStep(workflow_id=WORKFLOW, run_id=root, step_id=STEP, attempt=attempt),
        depth=0,
        root=LineageRun(workflow_id=WORKFLOW, run_id=root),
        production=production,
        caller=caller,
    )


def submission(
    **changes: Any,
) -> Submission:
    """Return a submission of the route, on evidence changed as asked."""

    return Submission(claims=(claim(),), evidence=(evidence(**changes),))


@pytest.fixture(params=["memory", "sqlite"])
def stores(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[tuple[WikiRepository, RunMemory]]:
    """Return the wiki and the trees' own memory, in memory and in SQLite in turn."""

    if request.param == "memory":
        wiki: WikiRepository = InMemoryWikiRepository()
        memory: RunMemory = InMemoryRunMemory()
    else:
        wiki = SQLiteWikiRepository(tmp_path / "azathoth.db")
        memory = SQLiteRunMemory(tmp_path / "azathoth.db")

    wiki.add_subject(ROUTE)

    yield wiki, memory


# Where a tree came from


def test_a_root_invocation_is_production_and_a_plain_run_is_not() -> None:
    invoked = create_production_invocation(workflow_id=WORKFLOW, payload="text").initial_context

    assert started_for_production(invoked)
    assert run_lineage(invoked, workflow_id=WORKFLOW, run_id=ROOT_RUN).production
    assert not run_lineage(Context(), workflow_id=WORKFLOW, run_id=ROOT_RUN).production


def test_a_child_is_production_only_when_its_root_was() -> None:
    for production in (False, True):
        lineage = child_lineage(step(production=production), workflow_id=CHILD_WORKFLOW)
        context = create_production_invocation(
            workflow_id=CHILD_WORKFLOW, payload="text", lineage=lineage
        ).initial_context
        child = run_lineage(context, workflow_id=CHILD_WORKFLOW, run_id=OTHER_ROOT_RUN)

        assert started_for_production(context)
        assert child.production is production
        assert child.step(step_id=STEP, attempt=1).production is production


def test_a_root_records_its_caller_and_its_tree_carries_it_across_a_process() -> None:
    context = Context(events=(create_run_caller_event(ERIS, producer="test", occurred_at=GIVEN),))
    root = run_lineage(context, workflow_id=WORKFLOW, run_id=ROOT_RUN)
    crossed = decode_step_lineage(encode_step_lineage(root.step(step_id=STEP, attempt=1)))
    child = run_lineage(
        Context(events=(create_lineage_event(child_lineage(crossed, workflow_id=CHILD_WORKFLOW)),)),
        workflow_id=CHILD_WORKFLOW,
        run_id=OTHER_ROOT_RUN,
    )

    assert run_caller(context) == root.caller == crossed.caller == child.caller == ERIS
    assert run_caller(Context()) is None


def test_a_context_records_one_caller() -> None:
    event = create_run_caller_event(ERIS, producer="test", occurred_at=GIVEN)

    with pytest.raises(RunCallerError, match="once"):
        run_caller(Context(events=(event, event)))

    with pytest.raises(RunCallerError, match="no caller"):
        run_caller(Context(events=(event.model_copy(update={"payload": {"principal": ""}}),)))

    assert event.event_type == RUN_CALLER_EVENT_TYPE == "workflow.run.caller"


def test_lineage_of_a_tree_neither_production_nor_called_dumps_as_it_always_did() -> None:
    plain = step(production=False, caller=None).model_dump(mode="json")
    full = step(production=True).model_dump(mode="json")

    assert "production" not in plain and "caller" not in plain
    assert (full["production"], full["caller"]) == (
        True,
        {"principal": "Eris Discordia", "authenticated": True},
    )


# Where submissions go


def test_a_production_step_submits_to_the_wiki_once_per_attempt_and_position(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, memory = stores
    access = WikiAccess(wiki, memory)
    production = step(production=True)

    first = access.submit(submission(), step=production, now=GIVEN)
    again = access.submit(submission(), step=production, now=GIVEN + timedelta(minutes=5))
    second = access.submit(
        Submission(claims=(claim(scope="by car"),), evidence=(evidence(),)),
        step=production,
        position=1,
        now=GIVEN,
    )
    kept = {record.key: record.run_id for record in wiki.submissions(SUBJECT)}

    assert first == again
    assert (first.state, first.submitted_at) == (ReceiptState.WAITING, GIVEN)
    assert second.submission_id != first.submission_id
    assert kept == {
        submission_key(production, 0): ROOT_RUN,
        f"azathoth:{ROOT_RUN}:{STEP}:1:wiki:1": ROOT_RUN,
    }
    assert memory.submissions(ROOT_RUN) == ()


def test_another_attempt_writes_a_submission_of_its_own(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, memory = stores
    access = WikiAccess(wiki, memory)

    access.submit(submission(), step=step(production=True, attempt=1), now=GIVEN)
    access.submit(
        Submission(claims=(claim(scope="on foot"),), evidence=(evidence(),)),
        step=step(production=True, attempt=2),
        now=GIVEN,
    )

    assert len(wiki.submissions(SUBJECT)) == 2

    with pytest.raises(WikiConflictError, match="Another submission"):
        access.submit(
            Submission(claims=(claim(scope="by car"),), evidence=(evidence(),)),
            step=step(production=True, attempt=2),
        )


def test_a_tree_not_started_for_production_keeps_its_submissions_to_itself(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, memory = stores
    access = WikiAccess(wiki, memory)
    trial = step(production=False)

    receipt = access.submit(submission(), step=trial, now=GIVEN)
    again = access.submit(submission(), step=trial, now=GIVEN + timedelta(minutes=5))
    (own,) = memory.submissions(ROOT_RUN, SUBJECT)

    assert receipt == again
    assert wiki.submissions(SUBJECT) == ()
    assert own.id == receipt.submission_id
    assert access.receipt(receipt.submission_id, step=trial) == receipt
    assert (
        access.receipt(receipt.submission_id, step=step(production=False, root=OTHER_ROOT_RUN))
        is None
    )
    assert access.receipt(receipt.submission_id, step=step(production=True)) is None
    assert access.read(SUBJECT, step=trial, at=GIVEN).own == (own,)
    assert (
        access.read(SUBJECT, step=step(production=False, root=OTHER_ROOT_RUN), at=GIVEN).own == ()
    )


def test_outside_any_run_a_submission_goes_to_the_wiki_unkeyed(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, memory = stores
    receipt = WikiAccess(wiki, memory).submit(submission(), step=None, now=GIVEN)
    (kept,) = wiki.submissions(SUBJECT)

    assert (kept.id, kept.key, kept.run_id) == (receipt.submission_id, None, None)


def test_a_read_gives_what_stands_its_history_and_the_submissions_on_it(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, memory = stores
    access = WikiAccess(wiki, memory)
    access.submit(submission(compartments=("everyone",)), step=step(production=True), now=GIVEN)

    reading = access.read(SUBJECT, step=step(production=True), at=GIVEN)

    assert reading.subject == ROUTE
    assert (reading.scope, reading.standing.claim, reading.history) == ("", None, ())
    assert [record.key for record in reading.submissions] == [
        submission_key(step(production=True), 0)
    ]
    assert reading.own == ()


# What a submission may name


def test_a_claim_names_a_kept_subject_or_one_its_submission_introduces(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    access = WikiAccess(*stores)

    with pytest.raises(WikiSubmissionError, match="not kept"):
        access.submit(
            Submission(claims=(claim(subject=OTHER_SUBJECT),), evidence=(evidence(),)), step=None
        )

    receipt = access.submit(
        Submission(
            subjects=(PARK,), claims=(claim(subject=OTHER_SUBJECT),), evidence=(evidence(),)
        ),
        step=None,
    )

    assert receipt.state == ReceiptState.WAITING

    with pytest.raises(WikiSubmissionError, match="already kept as"):
        access.submit(
            Submission(
                subjects=(ROUTE.model_copy(update={"name": "Another way home"}),),
                claims=(claim(),),
                evidence=(evidence(),),
            ),
            step=None,
        )

    named_again = access.submit(
        Submission(subjects=(ROUTE,), claims=(claim(),), evidence=(evidence(),)), step=None
    )

    assert named_again.state == ReceiptState.WAITING


def test_a_submission_introduces_each_subject_once() -> None:
    with pytest.raises(ValueError, match="once"):
        Submission(
            subjects=(PARK, PARK), claims=(claim(subject=OTHER_SUBJECT),), evidence=(evidence(),)
        )


# Whose word evidence is


def test_evidence_from_an_authenticated_caller_is_attested(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, memory = stores
    access = WikiAccess(wiki, memory)

    access.submit(
        submission(source="Eris Discordia", source_is_caller=True), step=step(production=True)
    )
    access.submit(
        submission(source="Eris Discordia", source_is_caller=True),
        step=step(production=True, caller=Caller(principal="Eris Discordia"), attempt=2),
    )
    access.submit(
        submission(source="someone the workflow met"), step=step(production=True, attempt=3)
    )

    attested = [record.evidence[0].attested for record in wiki.submissions(SUBJECT)]

    assert sorted(attested) == [False, False, True]


@pytest.mark.parametrize(
    ("caller", "message"),
    [
        (None, "no caller is recorded"),
        (Caller(principal="QQ", authenticated=True), "names 'Eris Discordia'"),
    ],
)
def test_evidence_says_its_source_is_the_caller_only_when_it_is(
    stores: tuple[WikiRepository, RunMemory],
    caller: Caller | None,
    message: str,
) -> None:
    wiki, memory = stores

    with pytest.raises(WikiSubmissionError, match=message):
        WikiAccess(wiki, memory).submit(
            submission(source="Eris Discordia", source_is_caller=True),
            step=step(production=True, caller=caller),
        )

    assert wiki.submissions(SUBJECT) == ()


def test_outside_any_run_the_caller_is_who_submits(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, memory = stores
    WikiAccess(wiki, memory).submit(
        submission(source="Eris Discordia", source_is_caller=True), step=None, caller=ERIS
    )

    (record,) = wiki.submissions(SUBJECT)

    assert record.evidence[0].attested


def test_a_submissions_position_is_0_or_more() -> None:
    with pytest.raises(ValueError, match="0 or more"):
        submission_key(step(production=True), -1)
