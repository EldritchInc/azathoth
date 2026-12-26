"""Contract tests for the report of how a workflow's steps were answered (ADR 0153).

Each step that asked a model says how many answers were asked and how many
replayed, what the asked cost and the replayed saved, with those of
unknown cost counted apart, and how often its model agreed with itself.
Only configured and production runs are read.
"""

from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth import api
from azathoth.api.models import RunSource
from azathoth.api.replays import replay_report
from azathoth.context import Context
from azathoth.prompting import ReplayScope, ReplaySettings
from azathoth.strategies import StrategyOutcome
from azathoth.workflows import WorkflowRun, WorkflowSpecification, WorkflowStepSpecification
from tests.api.test_check import ANSWER_STEP_ID, WORKFLOW_ID, answer_step, document
from tests.api.test_restricted_runs import authorized, served
from tests.prompting.test_candidates import create_specification
from tests.workflows.test_replaying import (
    KEY,
    NEVER,
    OTHER_KEY,
    STEP_ID,
    Asking,
    Replays,
    candidate,
)
from tests.workflows.test_replaying import (
    WORKFLOW_ID as ASKING_WORKFLOW_ID,
)

__all__ = ["authorized", "served"]

OTHER_STEP_ID = UUID("a1530000-0000-4000-8000-000000000009")


class Unpriced(Asking):
    """A step asking a model whose cost is unknown."""

    async def run(self, context: Context) -> StrategyOutcome:
        """Ask, and know nothing of the cost."""

        outcome = await super().run(context)
        metrics = outcome.metrics

        assert metrics is not None

        return outcome.model_copy(
            update={
                "metrics": metrics.model_copy(
                    update={"estimated_cost_usd": None, "cost_basis": None}
                )
            }
        )


def specification(slots: int = 9) -> WorkflowSpecification:
    """Return the latest revision of the asking workflow, its one step replaying."""

    return WorkflowSpecification(
        metadata=candidate(Asking()).metadata,
        steps=(
            WorkflowStepSpecification(
                id=STEP_ID,
                specification=create_specification(),
                replay=ReplaySettings(slots=slots, scope=ReplayScope.STEP),
            ),
        ),
    )


def report(
    replays: Replays,
    runs: list[WorkflowRun],
    *,
    sources: dict[UUID, RunSource] | None = None,
    latest: WorkflowSpecification | None = None,
) -> api.ReplayReport:
    """Return the report of the runs given, their sources kept by the replays."""

    return replay_report(
        ASKING_WORKFLOW_ID,
        runs,
        sources=sources or {},
        specification=latest,
        kept=replays.runs.get,
    )


def test_a_step_says_what_was_asked_what_was_replayed_and_what_it_saved() -> None:
    replays = Replays()
    runs = [replays.run(candidate(Asking("yes")), draw=NEVER)]
    runs += [replays.run(candidate(Asking("yes"))) for _ in range(3)]
    (step,) = report(replays, runs, latest=specification()).steps

    assert step == api.ReplayedStep(
        step_id=STEP_ID,
        replay_slots=9,
        replay_scope="step",
        asked=1,
        replayed=3,
        spent_usd=0.25,
        unpriced_asked=0,
        saved_usd=0.75,
        unpriced_replayed=0,
        compared=0,
        agreeing=0,
        saved_seconds=step.saved_seconds,
    )
    assert step.kind == "model"
    assert step.saved_seconds >= 0.0


def test_stability_counts_the_answers_that_agree_with_their_keys_most_common() -> None:
    replays = Replays()
    asked: tuple[tuple[JsonValue, str], ...] = (
        ("yes", KEY),
        ("yes", KEY),
        ("no", KEY),
        ({"b": 1, "a": 2}, OTHER_KEY),
        ({"a": 2, "b": 1}, OTHER_KEY),
    )
    runs = [replays.run(candidate(Asking(output, key=key)), draw=NEVER) for output, key in asked]
    runs.append(replays.run(candidate(Asking("alone", key="e" * 64)), draw=NEVER))
    (step,) = report(replays, runs).steps

    assert (step.asked, step.compared, step.agreeing) == (6, 5, 4)


def test_an_answer_of_unknown_cost_is_counted_apart_never_as_free() -> None:
    replays = Replays()
    unpriced = replays.run(candidate(Unpriced()), draw=NEVER)
    replayed = replays.run(candidate(Asking()))
    (step,) = report(replays, [unpriced, replayed]).steps

    assert (step.spent_usd, step.unpriced_asked) == (0.0, 1)
    assert (step.saved_usd, step.unpriced_replayed) == (0.0, 1)


def test_a_replay_whose_source_is_no_longer_kept_saved_an_unknown_amount() -> None:
    replays = Replays()
    source = replays.run(candidate(Asking()), draw=NEVER)
    replayed = replays.run(candidate(Asking()))
    forgetting = Replays()
    (step,) = report(forgetting, [source, replayed]).steps

    assert (step.replayed, step.saved_usd, step.unpriced_replayed) == (1, 0.0, 1)


def test_only_configured_and_production_runs_are_read() -> None:
    replays = Replays()
    runs = [replays.run(candidate(Asking()), draw=NEVER) for _ in range(4)]
    sources: dict[UUID, RunSource] = {
        runs[0].id: "production",
        runs[1].id: "benchmark",
        runs[2].id: "experiment",
    }
    read = report(replays, runs, sources=sources)

    assert (read.configured_runs, read.production_runs) == (1, 1)
    assert read.steps[0].asked == 2
    assert read.spent_usd == 0.5


def test_steps_follow_the_latest_revision_and_a_step_that_asked_no_model_is_left_out() -> None:
    replays = Replays()
    run = replays.run(candidate(Asking()), draw=NEVER)
    other = run.model_copy(
        update={
            "id": UUID(int=5),
            "steps": tuple(
                step.model_copy(update={"step_id": OTHER_STEP_ID}) for step in run.steps
            ),
        }
    )
    latest = specification().model_copy(
        update={
            "steps": (
                WorkflowStepSpecification(id=OTHER_STEP_ID, specification=create_specification()),
                *specification().steps,
            )
        }
    )
    unkeyed = replays.run(candidate(Asking(key=None)), draw=NEVER)

    steps = report(replays, [run, other, unkeyed], latest=latest).steps

    assert [step.step_id for step in steps] == [OTHER_STEP_ID, STEP_ID]
    assert steps[0].replay_slots is None
    assert steps[1].asked == 1


def test_a_workflow_that_asked_no_model_reports_no_step() -> None:
    read = report(Replays(), [])

    assert read == api.ReplayReport(
        workflow_id=ASKING_WORKFLOW_ID,
        configured_runs=0,
        production_runs=0,
        steps=(),
        spent_usd=0.0,
        saved_usd=0.0,
    )


# Through the service API


def test_an_instance_reports_its_workflows_replays(
    authorized: api.Azathoth,
) -> None:
    step = answer_step()
    step["replay"] = {"slots": 0}
    authorized.workflows.import_document(document(step))

    authorized.runs.run(WORKFLOW_ID)
    authorized.runs.run(WORKFLOW_ID, replay=api.ReplayMode.LATEST)
    authorized.runs.run(WORKFLOW_ID, replay=api.ReplayMode.LATEST)

    read = authorized.runs.replays(WORKFLOW_ID)
    (reported,) = read.steps

    assert (read.configured_runs, read.production_runs) == (3, 0)
    assert reported.step_id == ANSWER_STEP_ID
    assert (reported.replay_slots, reported.replay_scope) == (0, "model")
    assert (reported.asked, reported.replayed) == (1, 2)


def test_an_unknown_workflow_has_no_replays(
    authorized: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError):
        authorized.runs.replays(UUID(int=404))
