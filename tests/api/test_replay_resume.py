"""Contract tests that a resumed run replays in the mode it started in (ADR 0156).

A run journals the replay mode it was told when it starts, and `runs.resume`
replays in that mode: a run started with `latest` resumes giving the latest
answers, one started with `off` resumes asking. A journal written before the
mode was journaled names none, and resumes as each step says.
"""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from azathoth import api
from azathoth.context import Context
from azathoth.persistence.repositories import open_repositories
from azathoth.strategies import ReplayOrigin
from azathoth.workflows import (
    JournalRunStarted,
    RunJournalEntry,
    WorkflowMetadata,
)
from tests.api.test_check import ANSWER_STEP_ID, WORKFLOW_ID
from tests.api.test_replay_runs import origin, replaying
from tests.api.test_restricted_runs import authorized, served

__all__ = ["authorized", "served"]

INTERRUPTED_RUN_ID = UUID("d5600000-0000-4000-8000-000000000001")


def started(
    instance: api.Azathoth,
    **mode: Any,
) -> JournalRunStarted:
    """Return the event that starts a run of the workflow, in the mode given, if one is."""

    metadata = instance.workflows.get(WORKFLOW_ID).document["metadata"]

    return JournalRunStarted(
        workflow=WorkflowMetadata.model_validate(metadata),
        workflow_revision=1,
        initial_context=Context(),
        started_at=datetime.now(UTC),
        **mode,
    )


def interrupt(
    location: str,
    event: JournalRunStarted,
) -> UUID:
    """Journal a run that started and recorded nothing more, as one stopped before its step."""

    open_repositories(location).run_journal.append(
        RunJournalEntry(
            run_id=INTERRUPTED_RUN_ID,
            position=1,
            workflow_id=WORKFLOW_ID,
            recorded_at=datetime.now(UTC),
            event=event,
        )
    )

    return INTERRUPTED_RUN_ID


def journaled_mode(
    location: str,
    run_id: UUID,
) -> api.ReplayMode:
    """Return the replay mode a run's journal says it started in."""

    first = open_repositories(location).run_journal.entries(run_id)[0].event

    assert isinstance(first, JournalRunStarted)

    return first.replay_mode


def test_a_run_journals_the_replay_mode_it_was_told(
    authorized: api.Azathoth,
    location: str,
) -> None:
    authorized.workflows.import_document(replaying(0))

    plain = authorized.runs.run(WORKFLOW_ID)
    latest = authorized.runs.run(WORKFLOW_ID, replay=api.ReplayMode.LATEST)
    fresh = authorized.runs.run(WORKFLOW_ID, replay=api.ReplayMode.OFF)

    assert journaled_mode(location, plain.run_id) is api.ReplayMode.SLOTS
    assert journaled_mode(location, latest.run_id) is api.ReplayMode.LATEST
    assert journaled_mode(location, fresh.run_id) is api.ReplayMode.OFF


def test_a_run_started_with_latest_resumes_giving_the_latest_answer(
    authorized: api.Azathoth,
    location: str,
) -> None:
    authorized.workflows.import_document(replaying(0))
    asked = authorized.runs.run(WORKFLOW_ID)

    run_id = interrupt(location, started(authorized, replay_mode=api.ReplayMode.LATEST))
    resumed = authorized.runs.resume(run_id)

    assert resumed.succeeded
    assert resumed.result == asked.result
    assert origin(location, run_id) == ReplayOrigin(run_id=asked.run_id, step_id=ANSWER_STEP_ID)


def test_a_run_started_with_off_resumes_asking_its_model(
    authorized: api.Azathoth,
    location: str,
) -> None:
    authorized.workflows.import_document(replaying(999))
    authorized.runs.run(WORKFLOW_ID)

    run_id = interrupt(location, started(authorized, replay_mode=api.ReplayMode.OFF))

    assert authorized.runs.resume(run_id).succeeded
    assert origin(location, run_id) is None


def test_a_journal_that_names_no_mode_resumes_as_each_step_says(
    authorized: api.Azathoth,
    location: str,
) -> None:
    authorized.workflows.import_document(replaying(0))
    authorized.runs.run(WORKFLOW_ID)
    unnamed = started(authorized).model_dump(mode="json", exclude={"replay_mode"})

    run_id = interrupt(location, JournalRunStarted.model_validate(unnamed))

    assert journaled_mode(location, run_id) is api.ReplayMode.SLOTS
    assert authorized.runs.resume(run_id).succeeded
    assert origin(location, run_id) is None
