"""Tests that a run may be given a budget below the operator's, held to by its tree (ADR 0164)."""

import math
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from azathoth.budgets import (
    Budget,
    CallCeiling,
    Crossing,
    InMemoryModelSpendRepository,
    Reservation,
    SpentCall,
    crossing_refusal,
    holds,
    lowering_refusal,
    spent_budgets,
)
from azathoth.context import (
    RUN_BUDGET_EVENT_TYPE,
    Context,
    LineageRun,
    LineageStep,
    RunBudgetError,
    StepLineage,
    child_lineage,
    create_lineage_event,
    create_run_budget_event,
    decode_step_lineage,
    encode_step_lineage,
    run_budget,
    run_lineage,
)
from tests.budgets.test_enforcement import COUNT, MONDAY, ROOT_RUN, STEP_ID, budget

CHILD = UUID("c1640000-0000-4000-8000-000000000601")

CHILD_RUN = UUID("c1640000-0000-4000-8000-000000000602")


def given(
    limit: float,
) -> Context:
    """Return a root run's initial context, giving it a budget."""

    return Context(events=(create_run_budget_event(limit, producer="test", occurred_at=MONDAY),))


# The event


def test_a_run_given_a_budget_records_it_in_its_initial_context() -> None:
    (event,) = given(0.25).events

    assert event.event_type == RUN_BUDGET_EVENT_TYPE == "workflow.run.budget"
    assert event.payload == {"limit_usd": 0.25}
    assert run_budget(given(0.25)) == 0.25
    assert run_budget(Context()) is None


@pytest.mark.parametrize("limit", [-0.01, math.inf, math.nan])
def test_a_runs_budget_is_a_finite_amount_of_0_or_more(
    limit: float,
) -> None:
    with pytest.raises(RunBudgetError, match="0 or more"):
        create_run_budget_event(limit, producer="test")


def test_a_context_records_a_runs_budget_once() -> None:
    twice = Context(events=(*given(0.25).events, *given(0.5).events))

    with pytest.raises(RunBudgetError, match="once"):
        run_budget(twice)


# Down the tree


def test_a_root_run_carries_its_budget_to_its_steps() -> None:
    lineage = run_lineage(given(0.25), workflow_id=COUNT, run_id=ROOT_RUN)
    step = lineage.step(step_id=STEP_ID, attempt=1)

    assert (lineage.budget_usd, step.budget_usd) == (0.25, 0.25)


def test_a_child_is_held_to_its_roots_budget_in_process_and_across_a_process() -> None:
    step = run_lineage(given(0.25), workflow_id=COUNT, run_id=ROOT_RUN).step(
        step_id=STEP_ID, attempt=1
    )
    crossed = decode_step_lineage(encode_step_lineage(step))

    for parent in (step, crossed):
        context = Context(events=(create_lineage_event(child_lineage(parent, workflow_id=CHILD)),))
        child = run_lineage(context, workflow_id=CHILD, run_id=CHILD_RUN)

        assert (child.root.run_id, child.budget_usd) == (ROOT_RUN, 0.25)
        assert child.step(step_id=STEP_ID, attempt=1).budget_usd == 0.25


def test_lineage_without_a_budget_dumps_as_it_always_did() -> None:
    step = StepLineage(
        step=LineageStep(workflow_id=COUNT, run_id=ROOT_RUN, step_id=STEP_ID, attempt=1),
        depth=0,
        root=LineageRun(workflow_id=COUNT, run_id=ROOT_RUN),
    )

    assert "budget_usd" not in step.model_dump(mode="json")
    assert step.model_copy(update={"budget_usd": 0.5}).model_dump(mode="json")["budget_usd"] == 0.5


# Held to it


def step_given(
    limit: float | None,
) -> StepLineage:
    """Return a step of a root run of COUNT, given a budget or not."""

    return StepLineage(
        step=LineageStep(workflow_id=COUNT, run_id=ROOT_RUN, step_id=STEP_ID, attempt=1),
        depth=0,
        root=LineageRun(workflow_id=COUNT, run_id=ROOT_RUN),
        budget_usd=limit,
    )


def test_a_tree_is_held_to_the_budget_it_was_given_when_it_is_lower() -> None:
    (held,) = holds((budget("run", 0.5),), step_given(0.25), MONDAY)

    assert (held.budget.limit_usd, held.root_run_id, held.given) == (0.25, ROOT_RUN, True)


def test_a_tree_given_a_budget_and_no_operators_is_held_to_its_own() -> None:
    (held,) = holds((), step_given(0.25), MONDAY)

    assert (held.budget.limit_usd, held.given) == (0.25, True)


def test_an_operators_budget_lowered_since_holds_the_tree_to_it() -> None:
    (held,) = holds((budget("run", 0.1),), step_given(0.25), MONDAY)

    assert (held.budget.limit_usd, held.given) == (0.1, False)


def test_a_call_past_the_budget_its_run_was_given_says_to_start_it_again() -> None:
    ceiling = CallCeiling(prompt_tokens=1, output_tokens=4_096, cost_usd=0.0615)
    crossing = Crossing(budget=budget("run", 0.05), spent_usd=0.0, reserved_usd=0.0, given=True)

    assert crossing_refusal("provider-a/alpha", ceiling, crossing, step_given(0.05), ROOT_RUN) == (
        f"Step {STEP_ID} asked nothing. Model provider-a/alpha may cost up to $0.0615, which "
        "would take spend past the budget this run was given of $0.05: $0.00 spent and $0.00 "
        f"reserved in run {ROOT_RUN}. Start the run again with a larger `--budget-usd`."
    )


# Lowering, never raising


def test_a_run_may_lower_the_budget_per_run_but_not_raise_it() -> None:
    general = (budget("run", 0.5),)
    workflows = (budget("run", 0.5), budget("run", 2.0, COUNT))

    assert lowering_refusal((), COUNT, 100.0) is None
    assert lowering_refusal(general, COUNT, 0.5) is None
    assert lowering_refusal(general, COUNT, 0.75) == (
        "A run's budget may lower the budget per run of $0.50, but not raise it to $0.75."
    )
    assert lowering_refusal(workflows, COUNT, 1.5) is None
    assert lowering_refusal(workflows, COUNT, 3.0) == (
        f"A run's budget may lower the budget per run of workflow {COUNT} of $2.00, "
        "but not raise it to $3.00."
    )


# Readiness


def test_a_budget_per_period_already_spent_is_said() -> None:
    ledger = InMemoryModelSpendRepository()
    ledger.record(
        SpentCall.model_validate(
            {
                "id": UUID(int=1),
                "kind": "completion",
                "asked": "provider-a/alpha",
                "provider": "provider-a",
                "model": "alpha",
                "asked_at": MONDAY,
                "answered_at": MONDAY,
                "cost_usd": 4.0,
                "cost_basis": "billed",
            }
        )
    )
    ledger.reserve(
        Reservation.at(UUID(int=2), 1.0, root_run_id=None, now=MONDAY),
        (),
    )
    budgets = (budget("run", 0.5), budget("day", 5.0), budget("week", 20.0))

    assert spent_budgets(budgets, ledger, MONDAY) == (
        "The budget per day of $5.00 is spent: $4.00 spent and $1.00 reserved today (UTC), so "
        "a step that asks a priced model is refused until tomorrow.",
    )
    assert spent_budgets(budgets, ledger, MONDAY + timedelta(days=1)) == ()
    assert spent_budgets((), ledger, datetime(2026, 12, 7, tzinfo=UTC)) == ()


def test_the_budget_given_names_no_operator() -> None:
    assert Budget(scope="run", limit_usd=0.25, set_at=MONDAY).author is None
