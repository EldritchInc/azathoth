"""Contract tests for runs and invocations that act for an agent, through the service API.

A run started for an agent records it, and so does every child it starts;
one for an agent that does not exist or is not active starts nothing
(ADR 0174).
"""

from pathlib import Path
from uuid import UUID

import pytest

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from tests.api.test_runs import COUNT_WORKFLOW_ID, stock
from tests.cli.test_keyed_invocation import cli, walkthrough
from tests.examples.test_run_workflow_examples import PARENT_WORKFLOW_ID, child_call
from tests.examples.test_word_count_messages_examples import WORKFLOW_ID as CHILD_WORKFLOW_ID

__all__ = ["walkthrough"]

UNKNOWN = UUID("c1740000-0000-4000-8000-0000000000ff")


def test_a_run_for_an_agent_names_it_in_its_detail(
    instance: api.Azathoth,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")

    result = instance.runs.run(
        COUNT_WORKFLOW_ID, input=api.RunInput(payload="one two"), agent_id=agent.id
    )

    assert result.succeeded
    assert instance.runs.get(result.run_id).agent_id == agent.id


def test_a_run_for_no_agent_names_none(
    instance: api.Azathoth,
) -> None:
    stock(instance)

    result = instance.runs.run(COUNT_WORKFLOW_ID, input=api.RunInput(payload="one two"))
    detail = instance.runs.get(result.run_id)

    assert detail.agent_id is None
    assert detail.model_dump(mode="json")["agent_id"] is None


def test_a_run_for_an_unknown_agent_is_not_found_and_starts_nothing(
    instance: api.Azathoth,
    location: str,
) -> None:
    stock(instance)

    with pytest.raises(api.NotFoundError) as refused:
        instance.runs.run(COUNT_WORKFLOW_ID, input=api.RunInput(payload="x"), agent_id=UNKNOWN)

    assert str(refused.value) == f"No agent has ID {UNKNOWN}."
    assert open_repositories(location).runs.runs_for_workflow(COUNT_WORKFLOW_ID) == ()


@pytest.mark.parametrize("change", ["pause", "stop", "end"])
def test_a_run_for_an_agent_not_active_is_a_conflict_and_starts_nothing(
    instance: api.Azathoth,
    location: str,
    change: str,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")
    changed = getattr(instance.agents, change)(agent.id)

    with pytest.raises(api.ConflictError) as refused:
        instance.runs.run(COUNT_WORKFLOW_ID, input=api.RunInput(payload="x"), agent_id=agent.id)

    assert str(refused.value) == (
        f"Agent {agent.id} is {changed.status}, so no run is started for it."
    )
    assert open_repositories(location).runs.runs_for_workflow(COUNT_WORKFLOW_ID) == ()


def test_a_resumed_agent_has_runs_started_for_it_again(
    instance: api.Azathoth,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")
    instance.agents.pause(agent.id)
    instance.agents.resume(agent.id)

    result = instance.runs.run(
        COUNT_WORKFLOW_ID, input=api.RunInput(payload="x"), agent_id=agent.id
    )

    assert instance.runs.get(result.run_id).agent_id == agent.id


def test_an_invocation_for_an_agent_names_it_in_its_runs_detail(
    walkthrough: Path,
) -> None:
    with api.open(walkthrough) as instance:
        agent = instance.agents.create("Archivist")
        outcome = instance.runs.invoke(
            CHILD_WORKFLOW_ID, input="the old ones wait", agent_id=agent.id
        )

        assert outcome.status == "succeeded", outcome.error
        (run,) = open_repositories(walkthrough).runs.runs_for_workflow(CHILD_WORKFLOW_ID)

        assert instance.runs.get(run.id).agent_id == agent.id


def test_an_invocation_for_an_agent_not_active_is_a_conflict_and_invokes_nothing(
    walkthrough: Path,
) -> None:
    with api.open(walkthrough) as instance:
        agent = instance.agents.create("Archivist")
        instance.agents.stop(agent.id)

        with pytest.raises(api.ConflictError) as refused:
            instance.runs.invoke(CHILD_WORKFLOW_ID, input="x", agent_id=agent.id)

    assert str(refused.value) == f"Agent {agent.id} is stopped, so no run is started for it."
    assert open_repositories(walkthrough).invocations.invocations() == ()


def test_a_child_acts_for_its_roots_agent(
    walkthrough: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(walkthrough) as instance:
        agent = instance.agents.create("Archivist")

    status, _, err = cli(
        capsys,
        "workflow",
        "run",
        str(PARENT_WORKFLOW_ID),
        "--input",
        child_call(CHILD_WORKFLOW_ID, "the old ones wait"),
        "--agent",
        str(agent.id),
        "--output",
        "result",
    )

    assert status == 0, err

    repositories = open_repositories(walkthrough)
    (parent,) = repositories.runs.runs_for_workflow(PARENT_WORKFLOW_ID)
    (child,) = repositories.runs.runs_for_workflow(CHILD_WORKFLOW_ID)

    with api.open(walkthrough) as instance:
        assert instance.runs.get(parent.id).agent_id == agent.id
        assert instance.runs.get(child.id).agent_id == agent.id
