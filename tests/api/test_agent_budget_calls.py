"""Contract tests for setting and clearing an agent's budgets through the service API (ADR 0175).

A budget per day, week or month may name an agent that exists, and is then
listed beside the instance's, naming it, and stands after the agent is
ended. A budget per run names no agent.
"""

from uuid import UUID

import pytest

from azathoth import api

MISSING = UUID("c1750000-0000-4000-8000-0000000004ff")


def test_an_agents_budget_is_set_listed_and_cleared(
    instance: api.Azathoth,
) -> None:
    agent = instance.agents.create("Archivist")
    instance.budgets.set("day", 5.0)

    budgets = instance.budgets.set("day", 1.0, agent_id=agent.id)

    assert [(budget.scope, budget.agent_id, budget.limit_usd) for budget in budgets.budgets] == [
        ("day", None, 5.0),
        ("day", agent.id, 1.0),
    ]

    cleared = instance.budgets.clear("day", agent_id=agent.id)

    assert [budget.agent_id for budget in cleared.budgets] == [None]


def test_an_agents_budget_stands_after_the_agent_is_ended(
    instance: api.Azathoth,
) -> None:
    agent = instance.agents.create("Archivist")
    instance.budgets.set("month", 20.0, agent_id=agent.id)
    instance.agents.end(agent.id)

    assert [budget.agent_id for budget in instance.budgets.list().budgets] == [agent.id]


def test_a_budget_of_no_agent_is_not_found(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match=f"No agent has ID {MISSING}."):
        instance.budgets.set("day", 1.0, agent_id=MISSING)


def test_a_budget_per_run_names_no_agent(
    instance: api.Azathoth,
) -> None:
    agent = instance.agents.create("Archivist")

    with pytest.raises(
        api.InvalidArgumentError, match="Only a budget per day, week or month names an agent."
    ):
        instance.budgets.set("run", 1.0, agent_id=agent.id)


def test_clearing_an_agents_budget_that_is_not_set_names_it(
    instance: api.Azathoth,
) -> None:
    agent = instance.agents.create("Archivist")
    instance.budgets.set("day", 5.0)

    with pytest.raises(api.NotFoundError, match=f"No budget per day of agent {agent.id} is set."):
        instance.budgets.clear("day", agent_id=agent.id)
