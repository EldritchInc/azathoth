"""Budget command dispatch for the Azathoth CLI (ADR 0164)."""

from argparse import Namespace
from collections.abc import Callable
from typing import Protocol, cast
from uuid import UUID

from azathoth.cli.parsing import (
    BUDGET_ACTION_ATTRIBUTE,
    BUDGET_AGENT_ATTRIBUTE,
    BUDGET_CLEAR_ACTION,
    BUDGET_OUTPUT_ALLOWANCE_ATTRIBUTE,
    BUDGET_SCOPE_ATTRIBUTES,
    BUDGET_SET_ACTION,
    BUDGET_SHOW_ACTION,
    BUDGET_WORKFLOW_ATTRIBUTE,
)

BudgetShowHandler = Callable[[], int]


class BudgetSetHandler(Protocol):
    """Set one budget, or the output allowance, returning the exit code."""

    def __call__(
        self,
        *,
        scope: str | None,
        limit_usd: float | None,
        workflow_id: UUID | None,
        output_allowance: int | None,
        agent_id: UUID | None,
    ) -> int: ...


class BudgetClearHandler(Protocol):
    """Clear one budget, or the output allowance, returning the exit code."""

    def __call__(
        self,
        *,
        scope: str | None,
        workflow_id: UUID | None,
        agent_id: UUID | None,
    ) -> int: ...


def dispatch_budget_command(
    arguments: Namespace,
    *,
    show_budgets: BudgetShowHandler,
    set_budget: BudgetSetHandler,
    clear_budget: BudgetClearHandler,
) -> int | None:
    """Dispatch one parsed budget command; None when it names no action."""

    action = cast(str | None, getattr(arguments, BUDGET_ACTION_ATTRIBUTE, None))
    workflow_id = cast(UUID | None, getattr(arguments, BUDGET_WORKFLOW_ATTRIBUTE, None))
    agent_id = cast(UUID | None, getattr(arguments, BUDGET_AGENT_ATTRIBUTE, None))

    if action == BUDGET_SHOW_ACTION:
        return show_budgets()

    if action == BUDGET_SET_ACTION:
        named = [
            (scope, cast(float, getattr(arguments, attribute)))
            for scope, attribute in BUDGET_SCOPE_ATTRIBUTES
            if getattr(arguments, attribute) is not None
        ]

        return set_budget(
            scope=named[0][0] if named else None,
            limit_usd=named[0][1] if named else None,
            workflow_id=workflow_id,
            output_allowance=cast(
                int | None, getattr(arguments, BUDGET_OUTPUT_ALLOWANCE_ATTRIBUTE)
            ),
            agent_id=agent_id,
        )

    if action == BUDGET_CLEAR_ACTION:
        cleared = [
            scope for scope, attribute in BUDGET_SCOPE_ATTRIBUTES if getattr(arguments, attribute)
        ]

        return clear_budget(
            scope=cleared[0] if cleared else None,
            workflow_id=workflow_id,
            agent_id=agent_id,
        )

    return None
