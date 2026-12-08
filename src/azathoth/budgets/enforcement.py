"""Which budgets hold a call, and the words a call refused by one fails with (ADR 0164).

A step's call is held to the budget per run of its tree, the one naming its
root's workflow if one does, else the one naming none; then, like every
call, to the budgets per day, week and month, each counting the calls
answered in the UTC calendar period now. A call held to no budget is asked
whatever it may cost.

A call held to a budget is asked only when its ceiling is known and fits:
what the budget's calls spent, what is reserved for calls being asked, and
the ceiling, together within the budget. Otherwise it is refused before
its model is asked, with `BudgetExceededError`, which a step does not
retry: asking again would be refused again.
"""

from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import UUID

from azathoth.budgets.caps import Budget, BudgetScope, usd
from azathoth.budgets.ceilings import CallCeiling
from azathoth.budgets.spend import Crossing, Hold
from azathoth.context import StepLineage

_PERIODS: Final[dict[BudgetScope, str]] = {
    "day": "today",
    "week": "this week",
    "month": "this month",
}
"""How the period a budget counts is named while it lasts."""

_PERIOD_SCOPES: Final[tuple[BudgetScope, ...]] = ("day", "week", "month")
"""The scopes that count a period, in the order a call is held to them."""

_NEXT: Final[dict[BudgetScope, str]] = {
    "day": "tomorrow",
    "week": "next week",
    "month": "next month",
}
"""How the period after it is named."""


class BudgetExceededError(Exception):
    """A model call was refused before it was asked, because of a budget it is held to."""

    def __init__(
        self,
        message: str,
        *,
        budget: Budget,
    ) -> None:
        super().__init__(message)
        self.budget = budget


def period(
    scope: BudgetScope,
    now: datetime,
) -> tuple[datetime, datetime]:
    """Return the UTC calendar day, ISO week from Monday, or month that holds a time.

    Raises:
        ValueError: The scope is `run`, which counts a tree, not a period.
    """

    moment = now.astimezone(UTC)
    day = datetime(moment.year, moment.month, moment.day, tzinfo=UTC)

    if scope == "day":
        return day, day + timedelta(days=1)

    if scope == "week":
        monday = day - timedelta(days=day.weekday())

        return monday, monday + timedelta(days=7)

    if scope == "month":
        first = day.replace(day=1)
        following = (
            first.replace(year=first.year + 1, month=1)
            if first.month == 12
            else first.replace(month=first.month + 1)
        )

        return first, following

    raise ValueError("A budget per run counts a run's tree, not a period.")


def holds(
    budgets: tuple[Budget, ...],
    step: StepLineage | None,
    now: datetime,
) -> tuple[Hold, ...]:
    """Return every budget a call is held to: its tree's per run first, then per period."""

    held: list[Hold] = []

    if step is not None:
        per_run = next(
            (
                budget
                for budget in budgets
                if budget.scope == "run" and budget.workflow_id == step.root.workflow_id
            ),
            None,
        ) or next(
            (budget for budget in budgets if budget.scope == "run" and budget.workflow_id is None),
            None,
        )

        if per_run is not None:
            held.append(Hold(budget=per_run, root_run_id=step.root.run_id))

    for scope in _PERIOD_SCOPES:
        for budget in budgets:
            if budget.scope == scope:
                since, until = period(scope, now)
                held.append(Hold(budget=budget, since=since, until=until))

    return tuple(held)


def budget_name(
    budget: Budget,
) -> str:
    """Return how a budget is named: `per day`, or `per run of workflow <ID>`."""

    if budget.workflow_id is None:
        return f"per {budget.scope}"

    return f"per {budget.scope} of workflow {budget.workflow_id}"


def raising_command(
    budget: Budget,
) -> str:
    """Return the command that raises a budget."""

    workflow = "" if budget.workflow_id is None else f" --workflow {budget.workflow_id}"

    return f"azathoth budget set --per-{budget.scope} <USD>{workflow}"


def _asked_nothing(
    step: StepLineage | None,
) -> str:
    """Return how a refusal opens: what was not done."""

    return "Nothing was asked. " if step is None else f"Step {step.step.step_id} asked nothing. "


def crossing_refusal(
    asked: str,
    ceiling: CallCeiling,
    crossing: Crossing,
    step: StepLineage | None,
    root_run_id: UUID | None = None,
) -> str:
    """Return why a call that would take spend past a budget was not asked."""

    budget = crossing.budget

    assert ceiling.cost_usd is not None

    counted = (
        f" in run {root_run_id}" if budget.scope == "run" else f" {_PERIODS[budget.scope]} (UTC)"
    )
    wait = "" if budget.scope == "run" else f", or wait until {_NEXT[budget.scope]}"

    return (
        f"{_asked_nothing(step)}Model {asked} may cost up to {usd(ceiling.cost_usd)}, which "
        f"would take spend past the budget {budget_name(budget)} of {usd(budget.limit_usd)}: "
        f"{usd(crossing.spent_usd)} spent and {usd(crossing.reserved_usd)} reserved{counted}. "
        f"Raise it with `{raising_command(budget)}`{wait}."
    )


def unknown_refusal(
    asked: str,
    ceiling: CallCeiling,
    budget: Budget,
    step: StepLineage | None,
) -> str:
    """Return why a call whose ceiling is unknown was not asked under a budget."""

    return (
        f"{_asked_nothing(step)}Model {asked} cannot be held to the budget "
        f"{budget_name(budget)}: {ceiling.unknown_because}, so what it may cost cannot be told "
        "before it is asked. Under a budget, only a call whose cost can be told is asked."
    )


__all__ = [
    "BudgetExceededError",
    "budget_name",
    "crossing_refusal",
    "holds",
    "period",
    "raising_command",
    "unknown_refusal",
]
