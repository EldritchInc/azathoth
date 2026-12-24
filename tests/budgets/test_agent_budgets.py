"""Tests for the budgets that cap what one agent's runs spend (ADR 0175).

A budget per day, week or month may name an agent, and then caps what the
runs acting for it spend in the period, beside the instance's budgets. A
step's call whose tree acts for the agent is held to it, counting only the
agent's calls and reservations; any other call is not. A budget per run
names no agent.
"""

from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.budgets import (
    Budget,
    BudgetExceededError,
    BudgetRepository,
    CallCeiling,
    Crossing,
    Hold,
    InMemoryBudgetRepository,
    InMemoryModelSpendRepository,
    ModelSpendRepository,
    Reservation,
    SQLiteBudgetRepository,
    crossing_refusal,
    holds,
    period,
)
from azathoth.context import running_step
from tests.budgets.test_enforcement import (
    CEILING,
    MONDAY,
    OTHER_RUN,
    ROOT_RUN,
    Counting,
    ask,
    budget,
    ledger,
    metered,
    spent_call,
    step_of,
)

__all__ = ["ledger"]

AGENT = UUID("c1750000-0000-4000-8000-000000000401")

OTHER_AGENT = UUID("c1750000-0000-4000-8000-000000000402")


def agents_budget(
    scope: str,
    limit: float,
    agent_id: UUID = AGENT,
) -> Budget:
    """Return a budget of an agent's runs, set at noon on Monday."""

    return budget(scope, limit).model_copy(update={"agent_id": agent_id})


def per_agent_day(
    limit: float,
    agent_id: UUID = AGENT,
) -> tuple[Hold, ...]:
    """Return the hold of an agent's budget per day on Monday."""

    since, until = period("day", MONDAY)

    return (
        Hold(
            budget=agents_budget("day", limit, agent_id),
            agent_id=agent_id,
            since=since,
            until=until,
        ),
    )


def reservation(
    number: int,
    ceiling: float,
    agent_id: UUID | None,
) -> Reservation:
    """Return a reservation of a ceiling for a call of an agent's tree, or of none."""

    return Reservation.at(
        UUID(int=number), ceiling, root_run_id=ROOT_RUN, now=MONDAY, agent_id=agent_id
    )


# What a budget of an agent is


def test_only_a_budget_per_day_week_or_month_names_an_agent() -> None:
    assert agents_budget("week", 3.0).agent_id == AGENT

    with pytest.raises(
        ValidationError, match="Only a budget per day, week or month names an agent"
    ):
        Budget.model_validate(
            {"scope": "run", "limit_usd": 1.0, "agent_id": AGENT, "set_at": MONDAY}
        )


def test_a_hold_counts_its_budgets_agent_and_no_other() -> None:
    since, until = period("day", MONDAY)

    with pytest.raises(ValidationError, match="counts that agent's calls"):
        Hold(budget=agents_budget("day", 1.0), since=since, until=until)

    with pytest.raises(ValidationError, match="counts that agent's calls"):
        Hold(budget=budget("day", 1.0), agent_id=AGENT, since=since, until=until)


@pytest.fixture(params=["memory", "sqlite"])
def budgets(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[BudgetRepository]:
    """Return an empty store of budgets, in memory and in SQLite in turn."""

    if request.param == "memory":
        yield InMemoryBudgetRepository()
    else:
        yield SQLiteBudgetRepository(tmp_path / "azathoth.db")


def test_an_agents_budget_is_kept_beside_the_instances_and_cleared_alone(
    budgets: BudgetRepository,
) -> None:
    budgets.set_budget("day", 5.0)
    budgets.set_budget("day", 1.0, agent_id=AGENT)
    budgets.set_budget("day", 2.0, agent_id=OTHER_AGENT)
    budgets.set_budget("day", 1.5, agent_id=AGENT)

    assert [(kept.agent_id, kept.limit_usd) for kept in budgets.budgets()] == [
        (None, 5.0),
        (AGENT, 1.5),
        (OTHER_AGENT, 2.0),
    ]
    assert budgets.clear_budget("day", agent_id=AGENT)
    assert not budgets.clear_budget("day", agent_id=AGENT)
    assert [kept.agent_id for kept in budgets.budgets()] == [None, OTHER_AGENT]


# Which budgets hold a call


def test_a_step_of_an_agents_tree_is_held_to_its_agents_budgets_after_the_instances() -> None:
    kept = (
        agents_budget("week", 3.0),
        budget("day", 5.0),
        agents_budget("day", 1.0),
        agents_budget("day", 9.0, OTHER_AGENT),
    )
    step = step_of().model_copy(update={"agent_id": AGENT})

    held = holds(kept, step, MONDAY)

    assert [(hold.budget.scope, hold.agent_id) for hold in held] == [
        ("day", None),
        ("day", AGENT),
        ("week", AGENT),
    ]


def test_a_call_of_no_agents_tree_is_held_to_no_agents_budget() -> None:
    kept = (budget("day", 5.0), agents_budget("day", 1.0))

    assert [hold.agent_id for hold in holds(kept, step_of(), MONDAY)] == [None]
    assert [hold.agent_id for hold in holds(kept, None, MONDAY)] == [None]


# Reserving


def test_an_agents_budget_counts_its_agents_calls_and_reservations_alone(
    ledger: ModelSpendRepository,
) -> None:
    ledger.record(spent_call(1, 0.5, root=ROOT_RUN).model_copy(update={"agent_id": AGENT}))
    ledger.record(spent_call(2, 5.0, root=ROOT_RUN).model_copy(update={"agent_id": OTHER_AGENT}))
    ledger.record(spent_call(3, 5.0, root=ROOT_RUN))
    assert ledger.reserve(reservation(4, 9.0, OTHER_AGENT), ()) is None

    assert ledger.reserve(reservation(5, 0.3, AGENT), per_agent_day(1.0)) is None

    crossing = ledger.reserve(reservation(6, 0.3, AGENT), per_agent_day(1.0))

    assert crossing == Crossing(budget=agents_budget("day", 1.0), spent_usd=0.5, reserved_usd=0.3)
    assert ledger.reserve(reservation(7, 0.2, AGENT), per_agent_day(1.0)) is None


def test_a_refusal_names_the_agents_budget_and_how_to_raise_it() -> None:
    ceiling = CallCeiling(prompt_tokens=1, output_tokens=4_096, cost_usd=0.0615)
    crossing = Crossing(budget=agents_budget("day", 1.0), spent_usd=0.98, reserved_usd=0.0)
    step = step_of().model_copy(update={"agent_id": AGENT})

    assert crossing_refusal("provider-a/alpha", ceiling, crossing, step) == (
        f"Step {step.step.step_id} asked nothing. Model provider-a/alpha may cost up to "
        f"$0.0615, which would take spend past the budget per day of agent {AGENT} of "
        f"$1.00: $0.98 spent and $0.00 reserved by agent {AGENT} today (UTC). Raise it with "
        f"`azathoth budget set --per-day <USD> --agent {AGENT}`, or wait until tomorrow."
    )


# Asking through the meter


def test_the_meter_holds_an_agents_calls_together_to_its_budget_and_no_others() -> None:
    ledger = InMemoryModelSpendRepository()
    caps = InMemoryBudgetRepository()
    caps.set_budget("day", 2 * CEILING + 0.001, agent_id=AGENT)
    meter = metered(ledger, caps)
    model = Counting(cost=CEILING)
    acting = step_of().model_copy(update={"agent_id": AGENT})

    with running_step(acting):
        ask(meter, model)

    with running_step(
        step_of(root_run=OTHER_RUN, run=OTHER_RUN).model_copy(update={"agent_id": AGENT})
    ):
        ask(meter, model)

        with pytest.raises(BudgetExceededError, match=f"of agent {AGENT}") as refused:
            ask(meter, model)

    with running_step(step_of().model_copy(update={"agent_id": OTHER_AGENT})):
        ask(meter, model)

    with running_step(step_of()):
        ask(meter, model)

    assert refused.value.budget.agent_id == AGENT
    assert model.asked == 4
    assert Counter(call.agent_id for call in ledger.calls()) == Counter(
        {AGENT: 2, OTHER_AGENT: 1, None: 1}
    )
    assert ledger.reservations() == ()
