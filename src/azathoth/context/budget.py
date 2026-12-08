"""The budget a run was given when it was started, recorded in its initial context (ADR 0164).

A run may be given a budget lower than the operator's budget per run. It is
recorded in the root run's initial context, and travels down its tree in
each child's lineage, as its label does, so a child in its own process is
held to it too.
"""

import math
from datetime import UTC, datetime
from typing import Final

from azathoth.context.models import Context, ContextEvent

RUN_BUDGET_EVENT_TYPE: Final = "workflow.run.budget"
"""The event type of the budget a run was given."""

LIMIT_PAYLOAD_KEY: Final = "limit_usd"
"""The key of the amount in a run budget event's payload."""


class RunBudgetError(ValueError):
    """Raised when a context's run budget is not one budget of 0 or more US dollars."""


def create_run_budget_event(
    limit_usd: float,
    *,
    producer: str,
    occurred_at: datetime | None = None,
) -> ContextEvent:
    """Create the event that records the budget a run was given.

    Raises:
        RunBudgetError: The amount is negative or not finite.
    """

    if isinstance(limit_usd, bool) or not math.isfinite(limit_usd) or limit_usd < 0:
        raise RunBudgetError(
            f"A run's budget is an amount of US dollars of 0 or more, not {limit_usd!r}."
        )

    return ContextEvent(
        event_type=RUN_BUDGET_EVENT_TYPE,
        payload={LIMIT_PAYLOAD_KEY: float(limit_usd)},
        producer=producer,
        occurred_at=occurred_at if occurred_at is not None else datetime.now(UTC),
    )


def run_budget(
    context: Context,
) -> float | None:
    """Return the budget a context records its run was given, or None.

    Raises:
        RunBudgetError: The context records more than one, or one that is
            not an amount of 0 or more.
    """

    events = context.by_type(RUN_BUDGET_EVENT_TYPE)

    if not events:
        return None

    if len(events) > 1:
        raise RunBudgetError(f"A context records a run's budget once; this one has {len(events)}.")

    value = events[0].payload.get(LIMIT_PAYLOAD_KEY)

    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value < 0
    ):
        raise RunBudgetError(f"A {RUN_BUDGET_EVENT_TYPE} event holds no budget: {value!r}.")

    return float(value)


__all__ = [
    "LIMIT_PAYLOAD_KEY",
    "RUN_BUDGET_EVENT_TYPE",
    "RunBudgetError",
    "create_run_budget_event",
    "run_budget",
]
