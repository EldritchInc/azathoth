"""Contract tests for launching an agent and naming its loop, through the service API (ADR 0175).

`agents.launch` creates an agent and invokes its launch workflow in
production for it, and stops the agent when that does not succeed.
`agents.create` and `agents.set_loop` name the workflow an agent loops on.
"""

from uuid import UUID

import pytest

from azathoth import api
from azathoth.agents import AgentChangeKind, AgentStatus
from azathoth.persistence.repositories import open_repositories
from tests.api.test_agent_runs import TWO_STEP_WORKFLOW_ID, two_steps
from tests.api.test_runs import COUNT_WORKFLOW_ID, stock

MISSING = UUID("c1750000-0000-4000-8000-0000000005ff")


def stocked(
    instance: api.Azathoth,
    *,
    promoted: bool = True,
) -> None:
    """Stock the instance with the two-step workflow, promoted unless asked not to be."""

    stock(instance)
    instance.workflows.import_document(two_steps())

    if promoted:
        instance.production.promote(TWO_STEP_WORKFLOW_ID)


def test_a_launch_creates_the_agent_and_invokes_its_launch_workflow_for_it(
    instance: api.Azathoth,
    location: str,
) -> None:
    stocked(instance)

    launched = instance.agents.launch(
        "Archivist",
        workflow_id=TWO_STEP_WORKFLOW_ID,
        input="one two",
        loop_workflow_id=COUNT_WORKFLOW_ID,
    )

    assert launched.outcome.status == "succeeded", launched.outcome.error
    assert launched.agent.status is AgentStatus.ACTIVE
    assert launched.agent.loop_workflow_id == COUNT_WORKFLOW_ID

    (run,) = open_repositories(location).runs.runs_for_workflow(TWO_STEP_WORKFLOW_ID)

    assert instance.runs.get(run.id).agent_id == launched.agent.id


def test_a_launch_that_does_not_succeed_stops_the_agent_saying_why(
    instance: api.Azathoth,
) -> None:
    stocked(instance, promoted=False)

    launched = instance.agents.launch("Archivist", workflow_id=TWO_STEP_WORKFLOW_ID, input="x")
    stop = instance.agents.history(launched.agent.id).changes[-1]

    assert launched.outcome.status == "failed"
    assert launched.agent.status is AgentStatus.STOPPED
    assert stop.kind is AgentChangeKind.STOPPED
    assert stop.reason is not None
    assert stop.reason.startswith("Its launch workflow did not succeed: ")


def test_a_launch_of_a_workflow_not_configured_creates_no_agent(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match=f"Workflow {MISSING} is not configured."):
        instance.agents.launch("Archivist", workflow_id=MISSING)

    assert instance.agents.list().agents == ()


def test_an_agent_created_looping_on_a_workflow_not_configured_is_not_created(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match=f"Workflow {MISSING} is not configured."):
        instance.agents.create("Archivist", loop_workflow_id=MISSING)

    assert instance.agents.list().agents == ()


def test_the_loop_is_named_and_cleared_as_changes_of_their_own(
    instance: api.Azathoth,
) -> None:
    stocked(instance, promoted=False)
    agent = instance.agents.create("Archivist")

    named = instance.agents.set_loop(agent.id, TWO_STEP_WORKFLOW_ID, reason="nightly")
    cleared = instance.agents.set_loop(agent.id, None)

    assert (named.loop_workflow_id, named.revision) == (TWO_STEP_WORKFLOW_ID, 2)
    assert (cleared.loop_workflow_id, cleared.status) == (None, AgentStatus.ACTIVE)
    assert [change.kind for change in instance.agents.history(agent.id).changes] == [
        AgentChangeKind.CREATED,
        AgentChangeKind.LOOPED,
        AgentChangeKind.LOOPED,
    ]

    with pytest.raises(api.NotFoundError, match=f"Workflow {MISSING} is not configured."):
        instance.agents.set_loop(agent.id, MISSING)


def test_an_ended_agents_loop_is_a_conflict(
    instance: api.Azathoth,
) -> None:
    stocked(instance, promoted=False)
    agent = instance.agents.create("Archivist")
    instance.agents.end(agent.id)

    with pytest.raises(api.ConflictError, match="was ended, and is never changed again"):
        instance.agents.set_loop(agent.id, TWO_STEP_WORKFLOW_ID)
