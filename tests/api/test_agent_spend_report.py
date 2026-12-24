"""Contract tests for reading what one agent's runs spent, through the service API (ADR 0175).

A spend report given `agent_id` counts only the calls of runs whose tree
acts for that agent, a child counted for its root's agent, and a judge's
call for the agent of the run it judged. The report names the agent, and
the command that prints it does too. An agent that does not exist is not
found.
"""

from uuid import UUID

import pytest

from azathoth import api
from azathoth.context import (
    Context,
    LineageRun,
    LineageStep,
    WorkflowLineage,
    create_lineage_event,
    create_run_agent_event,
)
from azathoth.persistence.repositories import Repositories
from tests.api.test_spend import SINCE, UNTIL, keep, repositories

__all__ = ["repositories"]

MISSING = UUID("c1750000-0000-4000-8000-0000000003ff")


def acting_for(
    agent_id: UUID,
) -> Context:
    """Return the initial context of a root run started for an agent."""

    return Context(events=(create_run_agent_event(agent_id, producer="test"),))


def child_of(
    agent_id: UUID,
) -> Context:
    """Return the initial context of a child whose root acts for an agent."""

    root = LineageRun(workflow_id=UUID(int=1), run_id=UUID(int=2))
    lineage = WorkflowLineage(
        depth=1,
        parent=LineageStep(
            workflow_id=UUID(int=1), run_id=UUID(int=2), step_id=UUID(int=3), attempt=1
        ),
        root=root,
        agent_id=agent_id,
    )

    return Context(events=(create_lineage_event(lineage),))


def test_one_agents_spend_alone_its_children_included(
    instance: api.Azathoth,
    repositories: Repositories,
) -> None:
    agent = instance.agents.create("Archivist")
    other = instance.agents.create("Courier")
    keep(repositories, "2026-11-18T09:00:00-05:00", 0.25, context=acting_for(agent.id))
    keep(repositories, "2026-11-18T10:00:00-05:00", 0.5, context=child_of(agent.id))
    keep(repositories, "2026-11-18T11:00:00-05:00", 1.0, context=acting_for(other.id))
    keep(repositories, "2026-11-18T12:00:00-05:00", 2.0)

    report = instance.spend.report(since=SINCE, until=UNTIL, agent_id=agent.id)
    everyone = instance.spend.report(since=SINCE, until=UNTIL)

    assert report.agent_id == agent.id
    assert report.totals.billed_usd == pytest.approx(0.75)
    assert report.totals.calls == 2
    assert everyone.agent_id is None
    assert everyone.totals.billed_usd == pytest.approx(3.75)
    assert report.command.endswith(f" --agent {agent.id}")
    assert " --agent " not in everyone.command


def test_the_spend_of_no_agent_is_not_found(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match=f"No agent has ID {MISSING}."):
        instance.spend.report(since=SINCE, until=UNTIL, agent_id=MISSING)
