"""Show and set the caps on what this instance spends on models (ADR 0164).

`azathoth budget show` lists every budget and the output allowance, with
who set each and when; `budget set` sets one, and `budget clear` clears one.
Each asks the service API's `budgets`, here or on a remote.
"""

import sys
from typing import cast
from uuid import UUID

from azathoth import api
from azathoth.api.budgets import budget_named
from azathoth.budgets import usd
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.service import service_instance


def budget_name(
    scope: str,
    workflow_id: UUID | None = None,
    agent_id: UUID | None = None,
) -> str:
    """Return how a budget is named: `per day`, `per run of workflow <ID>`, or an agent's."""

    return budget_named(scope, workflow_id, agent_id)


def render_budgets(
    budgets: api.Budgets,
) -> str:
    """Return every budget and the output allowance, as `azathoth budget show` prints them."""

    lines = ["Budgets:" if budgets.budgets else "Budgets: none"]

    for budget in budgets.budgets:
        author = "unknown" if budget.set_by is None else budget.set_by.name

        lines.append(
            f"  {budget_name(budget.scope, budget.workflow_id, budget.agent_id)}: "
            f"{usd(budget.limit_usd)}, "
            f"by {author}, {budget.set_at.isoformat()}"
        )

    allowance = f"Output Allowance: {budgets.output_allowance_tokens} tokens"

    if budgets.output_allowance_set_at is None:
        lines.append(f"{allowance}, the default")
    else:
        setter = budgets.output_allowance_set_by

        lines.append(
            f"{allowance}, by {'unknown' if setter is None else setter.name}, "
            f"{budgets.output_allowance_set_at.isoformat()}"
        )

    return "\n".join(lines)


def show_budgets() -> int:
    """Print every budget and the output allowance, here or on a remote."""

    try:
        budgets = service_instance(CliRuntimeConfiguration.from_environment()).budgets.list()
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    print(render_budgets(budgets))

    return 0


def set_budget(
    *,
    scope: str | None,
    limit_usd: float | None,
    workflow_id: UUID | None,
    output_allowance: int | None,
    agent_id: UUID | None = None,
) -> int:
    """Set one budget, or the output allowance, and print every budget that stands."""

    try:
        instance = service_instance(CliRuntimeConfiguration.from_environment())

        if scope is None:
            budgets = instance.budgets.set_output_allowance(output_allowance)
            done = f"Set the output allowance to {output_allowance} tokens."
        else:
            assert limit_usd is not None

            budgets = instance.budgets.set(
                cast(api.BudgetScope, scope),
                limit_usd,
                workflow_id=workflow_id,
                agent_id=agent_id,
            )
            done = (
                f"Set the budget {budget_name(scope, workflow_id, agent_id)} to {usd(limit_usd)}."
            )
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    print(done)
    print(render_budgets(budgets))

    return 0


def clear_budget(
    *,
    scope: str | None,
    workflow_id: UUID | None,
    agent_id: UUID | None = None,
) -> int:
    """Clear one budget, or return the output allowance to its default, and print what stands."""

    try:
        instance = service_instance(CliRuntimeConfiguration.from_environment())

        if scope is None:
            budgets = instance.budgets.set_output_allowance(None)
            done = "Returned the output allowance to its default."
        else:
            budgets = instance.budgets.clear(
                cast(api.BudgetScope, scope), workflow_id=workflow_id, agent_id=agent_id
            )
            done = f"Cleared the budget {budget_name(scope, workflow_id, agent_id)}."
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    print(done)
    print(render_budgets(budgets))

    return 0


__all__ = [
    "budget_name",
    "clear_budget",
    "render_budgets",
    "set_budget",
    "show_budgets",
    "usd",
]
