"""Contract tests that `runs.run` replays as it is told (ADR 0153).

`replay` is `slots` by default, replaying as each step says; `latest` gives
every step that asks a model the latest answer found; `off` asks every
model and still records what it answers. A job carries it to a remote.
"""

from typing import Any
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from azathoth.remote.calling import job_signature
from azathoth.strategies import ReplayOrigin
from tests.api.test_check import ANSWER_STEP_ID, WORKFLOW_ID, answer_step, document
from tests.api.test_restricted_runs import authorized, served

__all__ = ["authorized", "served"]


def replaying(slots: int) -> dict[str, JsonValue]:
    """Return the workflow whose one prompt step replays with the slots given."""

    step = answer_step()
    step["replay"] = {"slots": slots}

    return document(step)


def origin(location: str, run_id: UUID) -> ReplayOrigin | None:
    """Return where the kept run's one step's answer was replayed from, if it was."""

    run = open_repositories(location).runs.get(run_id)

    assert run is not None

    execution = run.steps[0].execution

    assert execution is not None
    assert execution.metrics is not None

    return execution.metrics.replayed_from


def test_a_run_replays_as_it_is_told(
    authorized: api.Azathoth,
    location: str,
) -> None:
    authorized.workflows.import_document(replaying(0))

    asked = authorized.runs.run(WORKFLOW_ID)
    latest = authorized.runs.run(WORKFLOW_ID, replay=api.ReplayMode.LATEST)
    fresh = authorized.runs.run(WORKFLOW_ID, replay=api.ReplayMode.OFF)
    again = authorized.runs.run(WORKFLOW_ID, replay=api.ReplayMode.LATEST)

    assert [run.succeeded for run in (asked, latest, fresh, again)] == [True] * 4
    assert latest.result == asked.result
    assert origin(location, asked.run_id) is None
    assert origin(location, latest.run_id) == ReplayOrigin(
        run_id=asked.run_id, step_id=ANSWER_STEP_ID
    )
    assert origin(location, fresh.run_id) is None
    assert origin(location, again.run_id) == ReplayOrigin(
        run_id=fresh.run_id, step_id=ANSWER_STEP_ID
    )


def test_a_replay_mode_is_taken_by_its_name(
    authorized: api.Azathoth,
    location: str,
) -> None:
    authorized.workflows.import_document(replaying(0))

    asked = authorized.runs.run(WORKFLOW_ID)
    replay: Any = "latest"
    latest = authorized.runs.run(WORKFLOW_ID, replay=replay)

    assert origin(location, latest.run_id) == ReplayOrigin(
        run_id=asked.run_id, step_id=ANSWER_STEP_ID
    )


def test_a_replay_mode_that_is_none_is_refused_before_anything_runs(
    authorized: api.Azathoth,
    location: str,
) -> None:
    authorized.workflows.import_document(replaying(9))
    replay: Any = "always"

    with pytest.raises(api.InvalidArgumentError) as refused:
        authorized.runs.run(WORKFLOW_ID, replay=replay)

    assert str(refused.value) == "replay must be one of slots, latest, off, not 'always'."
    assert open_repositories(location).runs.runs_for_workflow(WORKFLOW_ID) == ()


def test_a_jobs_replay_travels_to_the_remote() -> None:
    signature = job_signature("runs.run")
    body = signature.write_arguments(workflow_id=WORKFLOW_ID, replay=api.ReplayMode.LATEST)

    unsaid = signature.read_arguments(signature.write_arguments(workflow_id=WORKFLOW_ID))

    assert signature.read_arguments(body)["replay"] is api.ReplayMode.LATEST
    assert unsaid["replay"] is api.ReplayMode.SLOTS
