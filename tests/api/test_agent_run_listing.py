"""Contract tests for listing the runs that acted for an agent, through the service API.

`runs.list` names a workflow, an agent or both. Given an agent, it lists
the root runs acting for it, of every workflow, newest first; a child is
listed under its parent, not here. Every `RunSummary` says the agent its
run's tree acts for, or None (ADR 0178).
"""

import time
from pathlib import Path
from uuid import UUID

import pytest

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from tests.api.test_runs import COUNT_WORKFLOW_ID, FAIL_WORKFLOW_ID, MISSING_ID, stock
from tests.cli.test_keyed_invocation import cli, walkthrough
from tests.examples.test_run_workflow_examples import PARENT_WORKFLOW_ID, child_call
from tests.examples.test_word_count_messages_examples import WORKFLOW_ID as CHILD_WORKFLOW_ID

__all__ = ["walkthrough"]

UNKNOWN = UUID("c1780000-0000-4000-8000-0000000000ff")


def run(
    instance: api.Azathoth,
    workflow_id: UUID,
    agent_id: UUID | None = None,
) -> api.RunResult:
    """Run one workflow on some text, for an agent or none, and wait for the clock to move on."""

    result = instance.runs.run(
        workflow_id, input=api.RunInput(payload="one two"), agent_id=agent_id
    )

    time.sleep(0.002)

    return result


def test_a_summary_names_the_agent_its_run_acts_for(
    instance: api.Azathoth,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")

    acted = run(instance, COUNT_WORKFLOW_ID, agent.id)
    alone = run(instance, COUNT_WORKFLOW_ID)

    listed = {summary.run_id: summary for summary in instance.runs.list(COUNT_WORKFLOW_ID)}

    assert listed[acted.run_id].agent_id == agent.id
    assert listed[alone.run_id].agent_id is None
    assert listed[alone.run_id].model_dump(mode="json")["agent_id"] is None
    assert instance.runs.get(acted.run_id).agent_id == agent.id


def test_an_agents_runs_are_listed_newest_first_of_every_workflow(
    instance: api.Azathoth,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")
    other = instance.agents.create("Cartographer")

    first = run(instance, COUNT_WORKFLOW_ID, agent.id)
    run(instance, COUNT_WORKFLOW_ID)
    run(instance, COUNT_WORKFLOW_ID, other.id)
    second = run(instance, FAIL_WORKFLOW_ID, agent.id)

    listed = instance.runs.list(agent_id=agent.id)

    assert [summary.run_id for summary in listed] == [second.run_id, first.run_id]
    assert [summary.workflow_id for summary in listed] == [FAIL_WORKFLOW_ID, COUNT_WORKFLOW_ID]
    assert [summary.succeeded for summary in listed] == [False, True]
    assert {summary.agent_id for summary in listed} == {agent.id}


def test_an_agents_list_is_cut_to_the_limit(
    instance: api.Azathoth,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")

    run(instance, COUNT_WORKFLOW_ID, agent.id)
    newest = run(instance, COUNT_WORKFLOW_ID, agent.id)

    listed = instance.runs.list(agent_id=agent.id, limit=1)

    assert [summary.run_id for summary in listed] == [newest.run_id]


def test_naming_both_lists_the_agents_runs_of_that_workflow(
    instance: api.Azathoth,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")

    counted = run(instance, COUNT_WORKFLOW_ID, agent.id)
    run(instance, COUNT_WORKFLOW_ID)
    run(instance, FAIL_WORKFLOW_ID, agent.id)

    listed = instance.runs.list(COUNT_WORKFLOW_ID, agent_id=agent.id)

    assert [summary.run_id for summary in listed] == [counted.run_id]


def test_an_agent_with_no_runs_lists_none(
    instance: api.Azathoth,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")

    run(instance, COUNT_WORKFLOW_ID)

    assert instance.runs.list(agent_id=agent.id) == ()


def test_an_ended_agents_runs_are_still_listed(
    instance: api.Azathoth,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")

    acted = run(instance, COUNT_WORKFLOW_ID, agent.id)
    instance.agents.end(agent.id)

    assert [summary.run_id for summary in instance.runs.list(agent_id=agent.id)] == [acted.run_id]


def test_naming_neither_a_workflow_nor_an_agent_is_refused(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.InvalidArgumentError) as refused:
        instance.runs.list()

    assert str(refused.value) == "Name a workflow, an agent or both, whose runs to list."


@pytest.mark.parametrize("workflow_id", [None, COUNT_WORKFLOW_ID])
def test_an_unknown_agent_is_not_found(
    instance: api.Azathoth,
    workflow_id: UUID | None,
) -> None:
    stock(instance)

    with pytest.raises(api.NotFoundError) as refused:
        instance.runs.list(workflow_id, agent_id=UNKNOWN)

    assert str(refused.value) == f"No agent has ID {UNKNOWN}."


def test_an_unknown_workflow_is_still_not_found_beside_an_agent(
    instance: api.Azathoth,
) -> None:
    agent = instance.agents.create("Archivist")

    with pytest.raises(api.NotFoundError) as refused:
        instance.runs.list(MISSING_ID, agent_id=agent.id)

    assert str(refused.value) == f"Workflow {MISSING_ID} is not configured."


def test_a_limit_below_one_is_refused_beside_an_agent(
    instance: api.Azathoth,
) -> None:
    agent = instance.agents.create("Archivist")

    with pytest.raises(api.InvalidArgumentError):
        instance.runs.list(agent_id=agent.id, limit=0)


def test_the_repository_finds_an_agents_root_runs_in_the_order_kept(
    instance: api.Azathoth,
    location: str,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")

    first = run(instance, COUNT_WORKFLOW_ID, agent.id)
    run(instance, COUNT_WORKFLOW_ID)
    second = run(instance, FAIL_WORKFLOW_ID, agent.id)

    kept = open_repositories(location).runs.runs_for_agent(agent.id)

    assert [found.id for found in kept] == [first.run_id, second.run_id]


def test_a_child_is_listed_under_its_parent_not_as_the_agents(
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

    assert [found.id for found in repositories.runs.runs_for_agent(agent.id)] == [parent.id]

    with api.open(walkthrough) as instance:
        assert [summary.run_id for summary in instance.runs.list(agent_id=agent.id)] == [parent.id]
        assert [summary.agent_id for summary in instance.runs.list(CHILD_WORKFLOW_ID)] == [agent.id]
        assert instance.runs.children(parent.id)[0].child_run_id == child.id
