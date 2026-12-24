"""The contract the wiki's mechanics are built on, pinned before they change (ADR 0165).

Only production writes to the wiki; every other run keeps what it submits
in its own temporary memory. A production run is one started as a
production invocation: by `workflow invoke`, a job, or MCP, each through
`invoke_production_workflow`, whose run the instance associates with its
invocation, and whose initial context opens with the invocation event.
`workflow run`, benchmark executions and experiments start no invocation.

But a child is always started as a production invocation, by a step of
whatever run started it, in its parent's process or in its own. So whether
a run's tree is production is its root's to say, and a child's lineage
carries it down the tree, beside its root, depth, label and budget, and
who started the tree.

A step attempt keeps its identity across a resume: an attempt that never
finished runs again under the same number, so what a step writes once is
keyed by its run, step and attempt, as a child it starts already is
(ADR 0105).

A run records no caller of its own. Whoever started it is the instance's author
locally, and the principal a remote's authenticator named on a remote; an
invocation's caller metadata is only what the caller chose to send. A
principal says who the caller is, never how they signed in.
"""

import json
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.context import (
    LineageRun,
    LineageStep,
    StepLineage,
    WorkflowLineage,
    lineage_of,
)
from azathoth.persistence.repositories import open_repositories
from azathoth.remote.seams import Principal
from azathoth.tools import child_idempotency_key
from azathoth.workflows import WorkflowRun
from azathoth.workflows.production_invocation import (
    PRODUCTION_INVOCATION_EVENT_TYPE,
    ProductionInvocation,
)
from tests.cli.test_children_in_process import (
    CHILD_ID,
    PARENT_ID,
    PARENT_STEP_ID,
    database,
    run_parent,
)
from tests.examples.test_word_count_benchmark_examples import DASHED_TEXT, run_cli

__all__ = ["database"]


@pytest.fixture
def promoted(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> Path:
    """Return a database whose child workflow is deployed to production."""

    run_cli(capsys, "workflow", "promote", str(CHILD_ID))

    return database


# Which runs are production


def test_an_invoked_runs_initial_context_opens_with_its_invocation(
    promoted: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "invoke", str(CHILD_ID), "--input", json.dumps(DASHED_TEXT))

    stores = open_repositories(promoted)
    (invocation,) = stores.invocations.invocations_for_workflow(CHILD_ID)
    (run,) = stores.runs.runs_for_workflow(CHILD_ID)
    (association,) = stores.invocation_runs.associations()

    assert (association.invocation_id, association.run_id) == (invocation.id, run.id)
    assert run.initial_context.events[0].event_type == PRODUCTION_INVOCATION_EVENT_TYPE
    assert lineage_of(run.initial_context) is None


def test_a_workflow_run_is_no_invocation(
    promoted: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_parent(capsys)[0] == 0

    stores = open_repositories(promoted)
    (parent,) = stores.runs.runs_for_workflow(PARENT_ID)

    assert parent.id not in {
        association.run_id for association in stores.invocation_runs.associations()
    }
    assert PRODUCTION_INVOCATION_EVENT_TYPE not in {
        event.event_type for event in parent.initial_context.events
    }


def test_a_child_of_a_workflow_run_is_itself_a_production_invocation(
    promoted: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_parent(capsys)[0] == 0

    stores = open_repositories(promoted)
    (parent,) = stores.runs.runs_for_workflow(PARENT_ID)
    (child,) = stores.runs.runs_for_workflow(CHILD_ID)
    (association,) = stores.invocation_runs.associations()
    lineage = lineage_of(child.initial_context)

    assert association.run_id == child.id
    assert child.initial_context.events[0].event_type == PRODUCTION_INVOCATION_EVENT_TYPE
    assert lineage is not None
    assert lineage.root == LineageRun(workflow_id=PARENT_ID, run_id=parent.id)
    assert lineage.parent.step_id == PARENT_STEP_ID
    assert lineage.production is False


def test_lineage_carries_a_trees_root_depth_label_budget_production_caller_models_and_agent() -> (
    None
):
    assert set(StepLineage.model_fields) == {
        "step",
        "depth",
        "root",
        "sensitivity",
        "budget_usd",
        "production",
        "caller",
        "models",
        "agent_id",
    }
    assert set(WorkflowLineage.model_fields) == {
        "parent",
        "depth",
        "root",
        "sensitivity",
        "budget_usd",
        "production",
        "caller",
        "models",
        "agent_id",
    }
    assert set(LineageRun.model_fields) == {"workflow_id", "run_id"}


# A step attempt across a resume


def test_what_a_step_attempt_starts_once_is_keyed_by_its_run_step_and_attempt() -> None:
    step = StepLineage(
        step=LineageStep(
            workflow_id=PARENT_ID,
            run_id=UUID("c1650000-0000-4000-8000-000000000001"),
            step_id=PARENT_STEP_ID,
            attempt=2,
        ),
        depth=0,
        root=LineageRun(workflow_id=PARENT_ID, run_id=UUID("c1650000-0000-4000-8000-000000000001")),
    )

    assert child_idempotency_key(step) == (
        f"azathoth:c1650000-0000-4000-8000-000000000001:{PARENT_STEP_ID}:2"
    )
    assert child_idempotency_key(step, 3).endswith(":2:3")


# Who started a run


def test_a_run_records_no_caller() -> None:
    assert set(WorkflowRun.model_fields) == {
        "id",
        "workflow",
        "workflow_revision",
        "initial_context",
        "final_context",
        "steps",
        "started_at",
        "completed_at",
        "halted",
        "halting_step_id",
    }


def test_an_invocation_records_only_the_metadata_its_caller_sent(
    promoted: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert set(ProductionInvocation.model_fields) == {
        "id",
        "workflow_id",
        "initial_context",
        "caller_metadata",
        "created_at",
        "idempotency",
    }

    run_cli(capsys, "workflow", "invoke", str(CHILD_ID), "--input", json.dumps(DASHED_TEXT))

    (invocation,) = open_repositories(promoted).invocations.invocations_for_workflow(CHILD_ID)

    assert invocation.caller_metadata == {}


def test_a_principal_says_who_a_caller_is_and_not_how_they_signed_in() -> None:
    assert set(Principal.model_fields) == {"name", "owner"}
    assert Principal(name="Eris Discordia").owner is False
