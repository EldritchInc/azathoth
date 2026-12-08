"""Tests that a call held to a budget is asked only when what it may cost fits (ADR 0164)."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.budgets import (
    RESERVATION_SECONDS,
    Budget,
    BudgetExceededError,
    CallCeiling,
    Crossing,
    Hold,
    InMemoryBudgetRepository,
    InMemoryModelSpendRepository,
    ModelSpendRepository,
    Reservation,
    SpendMeter,
    SpentCall,
    SQLiteModelSpendRepository,
    crossing_refusal,
    holds,
    metered_language_model,
    period,
    unknown_refusal,
)
from azathoth.context import LineageRun, LineageStep, StepLineage, running_step
from azathoth.evaluation import (
    ExpectedOutcome,
    JudgeEntry,
    JudgeRotation,
    OutcomeComparison,
    SemanticEvaluator,
)
from azathoth.providers import (
    ContentPart,
    ModelPricing,
    ModelResponse,
    Prompt,
    TextPart,
)
from tests.budgets.test_ceilings import IMAGE

MONDAY = datetime(2026, 12, 7, 18, 30, tzinfo=UTC)

COUNT = UUID("c1640000-0000-4000-8000-000000000501")

SUMMARIZE = UUID("c1640000-0000-4000-8000-000000000502")

ROOT_RUN = UUID("c1640000-0000-4000-8000-000000000503")

OTHER_RUN = UUID("c1640000-0000-4000-8000-000000000504")

STEP_ID = UUID("c1640000-0000-4000-8000-000000000505")

PRICE = ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0)

CEILING = 4_096 * 15.0 / 1_000_000 + 3.0 / 1_000_000
"""What one completion of a three-character prompt may cost at PRICE, with the default allowance."""


def budget(
    scope: str,
    limit: float,
    workflow_id: UUID | None = None,
) -> Budget:
    """Return a budget set at noon on Monday."""

    return Budget.model_validate(
        {
            "scope": scope,
            "limit_usd": limit,
            "workflow_id": workflow_id,
            "set_at": datetime(2026, 12, 7, 12, tzinfo=UTC),
        }
    )


def step_of(
    root_workflow: UUID = COUNT,
    root_run: UUID = ROOT_RUN,
    *,
    run: UUID = ROOT_RUN,
) -> StepLineage:
    """Return a step of a run in the tree of a root run of a workflow."""

    return StepLineage(
        step=LineageStep(workflow_id=SUMMARIZE, run_id=run, step_id=STEP_ID, attempt=1),
        depth=0 if run == root_run else 1,
        root=LineageRun(workflow_id=root_workflow, run_id=root_run),
    )


# Periods


def test_a_period_is_the_utc_calendar_day_iso_week_or_month_that_holds_a_time() -> None:
    assert period("day", MONDAY) == (
        datetime(2026, 12, 7, tzinfo=UTC),
        datetime(2026, 12, 8, tzinfo=UTC),
    )
    assert period("week", MONDAY + timedelta(days=6)) == (
        datetime(2026, 12, 7, tzinfo=UTC),
        datetime(2026, 12, 14, tzinfo=UTC),
    )
    assert period("month", MONDAY) == (
        datetime(2026, 12, 1, tzinfo=UTC),
        datetime(2027, 1, 1, tzinfo=UTC),
    )
    assert period("month", datetime(2027, 2, 28, 23, 59, tzinfo=UTC)) == (
        datetime(2027, 2, 1, tzinfo=UTC),
        datetime(2027, 3, 1, tzinfo=UTC),
    )


def test_a_period_is_read_in_utc_whatever_offset_names_the_time() -> None:
    late_sunday_in_new_york = datetime(2026, 12, 6, 22, tzinfo=timezone(timedelta(hours=-5)))

    assert period("day", late_sunday_in_new_york)[0] == datetime(2026, 12, 7, tzinfo=UTC)
    assert period("week", late_sunday_in_new_york)[0] == datetime(2026, 12, 7, tzinfo=UTC)


def test_a_run_counts_a_tree_not_a_period() -> None:
    with pytest.raises(ValueError, match="counts a run's tree"):
        period("run", MONDAY)


# Which budgets hold a call


def test_a_steps_call_is_held_per_run_then_per_day_week_and_month() -> None:
    budgets = (budget("month", 100), budget("day", 5), budget("run", 0.5), budget("week", 20))

    held = holds(budgets, step_of(), MONDAY)

    assert [(hold.budget.scope, hold.root_run_id) for hold in held] == [
        ("run", ROOT_RUN),
        ("day", None),
        ("week", None),
        ("month", None),
    ]
    assert (held[1].since, held[1].until) == period("day", MONDAY)


def test_a_tree_is_held_to_its_root_workflows_budget_per_run_over_the_general_one() -> None:
    budgets = (budget("run", 0.5), budget("run", 2.0, COUNT), budget("run", 9.0, SUMMARIZE))

    (child,) = holds(budgets, step_of(COUNT, run=OTHER_RUN), MONDAY)
    (other,) = holds(budgets, step_of(UUID(int=7)), MONDAY)

    assert (child.budget.limit_usd, child.root_run_id) == (2.0, ROOT_RUN)
    assert other.budget.limit_usd == 0.5


def test_a_call_outside_a_step_is_held_only_per_period() -> None:
    budgets = (budget("run", 0.5), budget("day", 5))

    assert [hold.budget.scope for hold in holds(budgets, None, MONDAY)] == ["day"]
    assert holds((budget("run", 0.5),), None, MONDAY) == ()


# Reserving


@pytest.fixture(params=["memory", "sqlite"])
def ledger(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[ModelSpendRepository]:
    """Return a spend ledger, in memory and in SQLite in turn."""

    if request.param == "memory":
        yield InMemoryModelSpendRepository()
    else:
        yield SQLiteModelSpendRepository(tmp_path / "azathoth.db")


def reservation(
    number: int,
    ceiling: float,
    *,
    root: UUID | None = None,
    at: datetime = MONDAY,
) -> Reservation:
    """Return a reservation of a ceiling, made at a time."""

    return Reservation.at(UUID(int=number), ceiling, root_run_id=root, now=at)


def spent_call(
    number: int,
    cost: float | None,
    *,
    ceiling: float | None = None,
    root: UUID | None = None,
    at: datetime = MONDAY,
) -> SpentCall:
    """Return a call answered at a time, costing what it says, in a tree or outside any."""

    step = (
        {}
        if root is None
        else {
            "workflow_id": COUNT,
            "run_id": root,
            "step_id": STEP_ID,
            "attempt": 1,
            "root_run_id": root,
        }
    )

    return SpentCall.model_validate(
        {
            "id": UUID(int=number),
            "kind": "completion",
            "asked": "provider-a/alpha",
            "provider": "provider-a",
            "model": "alpha",
            "asked_at": at,
            "answered_at": at,
            "cost_usd": cost,
            "cost_basis": None if cost is None else "billed",
            "ceiling_usd": ceiling,
            **step,
        }
    )


def per_day(
    limit: float,
) -> tuple[Hold, ...]:
    """Return the hold of a budget per day on Monday."""

    since, until = period("day", MONDAY)

    return (Hold(budget=budget("day", limit), since=since, until=until),)


def per_run(
    limit: float,
    root: UUID = ROOT_RUN,
) -> tuple[Hold, ...]:
    """Return the hold of a budget per run on one tree."""

    return (Hold(budget=budget("run", limit), root_run_id=root),)


def test_a_call_that_fits_is_reserved_and_one_that_does_not_is_refused(
    ledger: ModelSpendRepository,
) -> None:
    assert ledger.reserve(reservation(1, 0.6), per_day(1.0)) is None

    crossing = ledger.reserve(reservation(2, 0.6), per_day(1.0))

    assert crossing == Crossing(budget=budget("day", 1.0), spent_usd=0.0, reserved_usd=0.6)
    assert ledger.reserve(reservation(3, 0.4), per_day(1.0)) is None


def test_what_was_spent_today_counts_and_yesterdays_does_not(
    ledger: ModelSpendRepository,
) -> None:
    ledger.record(spent_call(1, 0.7))
    ledger.record(spent_call(2, 5.0, at=MONDAY - timedelta(days=1)))

    crossing = ledger.reserve(reservation(3, 0.5), per_day(1.0))

    assert crossing is not None
    assert (crossing.spent_usd, crossing.reserved_usd) == pytest.approx((0.7, 0.0))


def test_a_call_of_unknown_cost_counts_at_its_ceiling(
    ledger: ModelSpendRepository,
) -> None:
    ledger.record(spent_call(1, None, ceiling=0.8))
    ledger.record(spent_call(2, None))

    crossing = ledger.reserve(reservation(3, 0.5), per_day(1.0))

    assert crossing is not None
    assert crossing.spent_usd == pytest.approx(0.8)


def test_answering_a_call_replaces_its_reservation_with_what_it_cost(
    ledger: ModelSpendRepository,
) -> None:
    assert ledger.reserve(reservation(1, 0.9), per_day(1.0)) is None

    ledger.record(spent_call(2, 0.1), releasing=UUID(int=1))

    assert ledger.reserve(reservation(3, 0.9), per_day(1.0)) is None


def test_a_released_reservation_frees_its_ceiling(
    ledger: ModelSpendRepository,
) -> None:
    assert ledger.reserve(reservation(1, 0.9), per_day(1.0)) is None

    ledger.release(UUID(int=1))
    ledger.release(UUID(int=1))

    assert ledger.reserve(reservation(2, 0.9), per_day(1.0)) is None


def test_a_reservation_no_process_released_expires(
    ledger: ModelSpendRepository,
) -> None:
    assert ledger.reserve(reservation(1, 0.9), per_day(1.0)) is None

    later = MONDAY + timedelta(seconds=RESERVATION_SECONDS)

    assert ledger.reserve(reservation(2, 0.9, at=later), per_day(1.0)) is None


def test_a_budget_per_run_counts_its_tree_alone(
    ledger: ModelSpendRepository,
) -> None:
    ledger.record(spent_call(1, 0.4, root=ROOT_RUN))
    ledger.record(spent_call(2, 0.9, root=OTHER_RUN))
    assert ledger.reserve(reservation(3, 0.3, root=OTHER_RUN), per_run(1.0, OTHER_RUN)) == (
        Crossing(budget=budget("run", 1.0), spent_usd=0.9, reserved_usd=0.0)
    )

    assert ledger.reserve(reservation(4, 0.5, root=ROOT_RUN), per_run(1.0)) is None

    crossing = ledger.reserve(reservation(5, 0.2, root=ROOT_RUN), per_run(1.0))

    assert crossing == Crossing(budget=budget("run", 1.0), spent_usd=0.4, reserved_usd=0.5)


def test_the_first_budget_crossed_is_named_and_nothing_is_reserved(
    ledger: ModelSpendRepository,
) -> None:
    since, until = period("day", MONDAY)
    held = (
        *per_run(10.0),
        Hold(budget=budget("day", 1.0), since=since, until=until),
        Hold(budget=budget("week", 0.5), since=since, until=until + timedelta(days=6)),
    )

    crossing = ledger.reserve(reservation(1, 0.75, root=ROOT_RUN), held)

    assert crossing is not None
    assert crossing.budget.scope == "week"
    assert ledger.reserve(reservation(2, 0.5, root=ROOT_RUN), held) is None


def test_a_free_call_fits_a_budget_of_nothing(
    ledger: ModelSpendRepository,
) -> None:
    assert ledger.reserve(reservation(1, 0.0), per_day(0.0)) is None
    assert ledger.reserve(reservation(2, 0.000001), per_day(0.0)) is not None


def test_one_process_sees_what_another_reserved(
    tmp_path: Path,
) -> None:
    first = SQLiteModelSpendRepository(tmp_path / "azathoth.db")
    second = SQLiteModelSpendRepository(tmp_path / "azathoth.db")

    assert first.reserve(reservation(1, 0.6), per_day(1.0)) is None
    assert second.reserve(reservation(2, 0.6), per_day(1.0)) is not None


# What a refused call is told


def test_a_call_that_would_cross_a_budget_per_day_says_so() -> None:
    ceiling = CallCeiling(prompt_tokens=1, output_tokens=4_096, cost_usd=0.0615)
    crossing = Crossing(budget=budget("day", 5), spent_usd=4.98, reserved_usd=0.005)

    assert crossing_refusal("provider-a/alpha", ceiling, crossing, step_of()) == (
        f"Step {STEP_ID} asked nothing. Model provider-a/alpha may cost up to $0.0615, which "
        "would take spend past the budget per day of $5.00: $4.98 spent and $0.005 reserved "
        "today (UTC). Raise it with `azathoth budget set --per-day <USD>`, or wait until "
        "tomorrow."
    )


def test_a_call_that_would_cross_its_trees_budget_says_which_run() -> None:
    ceiling = CallCeiling(prompt_tokens=1, output_tokens=4_096, cost_usd=0.0615)
    crossing = Crossing(budget=budget("run", 0.5, COUNT), spent_usd=0.45, reserved_usd=0.0)

    assert crossing_refusal("provider-a/alpha", ceiling, crossing, step_of(), ROOT_RUN) == (
        f"Step {STEP_ID} asked nothing. Model provider-a/alpha may cost up to $0.0615, which "
        f"would take spend past the budget per run of workflow {COUNT} of $0.50: $0.45 spent "
        f"and $0.00 reserved in run {ROOT_RUN}. Raise it with "
        f"`azathoth budget set --per-run <USD> --workflow {COUNT}`."
    )


def test_a_call_whose_cost_cannot_be_told_says_why() -> None:
    ceiling = CallCeiling(
        prompt_tokens=1,
        output_tokens=4_096,
        cost_usd=None,
        unknown_because="the model has no price",
    )

    since, until = period("week", MONDAY)
    weekly = Hold(budget=budget("week", 20), since=since, until=until)

    assert unknown_refusal("provider-a/alpha", ceiling, weekly, None) == (
        "Nothing was asked. Model provider-a/alpha cannot be held to the budget per week: "
        "the model has no price, so what it may cost cannot be told before it is asked. Under a "
        "budget, only a call whose cost can be told is asked."
    )


# The meter


class Counting:
    """A model that replies at a cost, or fails, counting how often it is asked."""

    def __init__(
        self,
        *,
        cost: float = 0.001,
        fails: bool = False,
    ) -> None:
        self._cost = cost
        self._fails = fails
        self.asked = 0

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Reply, or fail."""

        del prompt
        self.asked += 1

        if self._fails:
            raise RuntimeError("The provider went away.")

        return ModelResponse(
            text='{"verdict": "pass", "reason": "They agree."}',
            provider="provider-a",
            model="alpha",
            prompt_tokens=1,
            completion_tokens=10,
            total_tokens=11,
            latency_ms=5,
            estimated_cost_usd=self._cost,
            cost_basis="billed",
        )


def metered(
    ledger: InMemoryModelSpendRepository,
    caps: InMemoryBudgetRepository,
    *,
    priced: bool = True,
) -> SpendMeter:
    """Return a meter pricing every model at PRICE, or none, held to the caps."""

    return SpendMeter(
        ledger,
        pricing=(lambda asked: PRICE) if priced else (lambda asked: None),
        budgets=caps,
        clock=lambda: MONDAY,
    )


def ask(
    meter: SpendMeter,
    model: Counting,
    prompt: Prompt | None = None,
) -> ModelResponse:
    """Ask a model through the meter."""

    return asyncio.run(
        meter.completion(
            "provider-a/alpha", model, prompt if prompt is not None else Prompt(text="Hi.")
        )
    )


def test_a_call_held_to_no_budget_is_asked_whatever_it_may_cost() -> None:
    ledger = InMemoryModelSpendRepository()
    model = Counting()

    ask(metered(ledger, InMemoryBudgetRepository(), priced=False), model)

    assert model.asked == 1
    assert ledger.reservations() == ()


def test_a_call_that_fits_is_asked_and_its_reservation_gives_way_to_what_it_cost() -> None:
    ledger = InMemoryModelSpendRepository()
    caps = InMemoryBudgetRepository()
    caps.set_budget("day", 1.0)
    model = Counting()

    ask(metered(ledger, caps), model)

    (call,) = ledger.calls()

    assert model.asked == 1
    assert call.cost_usd == 0.001
    assert call.ceiling_usd == pytest.approx(CEILING)
    assert ledger.reservations() == ()


def test_a_call_that_would_cross_a_budget_is_refused_before_its_model_is_asked() -> None:
    ledger = InMemoryModelSpendRepository()
    caps = InMemoryBudgetRepository()
    caps.set_budget("day", 0.05)
    model = Counting()

    with pytest.raises(BudgetExceededError, match="past the budget per day of \\$0.05") as refused:
        ask(metered(ledger, caps), model)

    assert refused.value.budget.scope == "day"
    assert model.asked == 0
    assert ledger.calls() == ()
    assert ledger.reservations() == ()


def test_a_smaller_output_allowance_lets_a_call_fit() -> None:
    ledger = InMemoryModelSpendRepository()
    caps = InMemoryBudgetRepository()
    caps.set_budget("day", 0.05)
    caps.set_output_allowance(1_000)
    model = Counting()

    ask(metered(ledger, caps), model)

    assert model.asked == 1


def test_an_unpriced_call_under_a_budget_is_refused_and_says_why() -> None:
    ledger = InMemoryModelSpendRepository()
    caps = InMemoryBudgetRepository()
    caps.set_budget("month", 100.0)
    model = Counting()

    with pytest.raises(BudgetExceededError, match="the model has no price"):
        ask(metered(ledger, caps, priced=False), model)

    assert model.asked == 0


def test_a_prompt_showing_content_under_a_budget_is_refused_and_says_why() -> None:
    caps = InMemoryBudgetRepository()
    caps.set_budget("month", 100.0)
    model = Counting()
    prompt = Prompt(parts=(TextPart(text="What is this?"), ContentPart(content=IMAGE)))

    with pytest.raises(BudgetExceededError, match="the prompt shows content"):
        ask(metered(InMemoryModelSpendRepository(), caps), model, prompt)

    assert model.asked == 0


def test_a_call_that_fails_releases_what_it_reserved() -> None:
    ledger = InMemoryModelSpendRepository()
    caps = InMemoryBudgetRepository()
    caps.set_budget("day", 1.0)

    with pytest.raises(RuntimeError):
        ask(metered(ledger, caps), Counting(fails=True))

    assert ledger.reservations() == ()
    assert ledger.calls() == ()


def test_a_trees_calls_are_held_together_to_its_budget_per_run() -> None:
    ledger = InMemoryModelSpendRepository()
    caps = InMemoryBudgetRepository()
    caps.set_budget("run", 2 * CEILING + 0.001)
    meter = metered(ledger, caps)
    model = Counting(cost=CEILING)

    with running_step(step_of()):
        ask(meter, model)

    with running_step(step_of(run=OTHER_RUN)):
        ask(meter, model)

        with pytest.raises(BudgetExceededError, match=f"in run {ROOT_RUN}"):
            ask(meter, model)

    with running_step(step_of(root_run=OTHER_RUN, run=OTHER_RUN)):
        ask(meter, model)

    assert model.asked == 3


def test_a_judges_call_is_held_to_the_instances_budgets_and_ends_judging() -> None:
    caps = InMemoryBudgetRepository()
    caps.set_budget("run", 0.0)
    caps.set_budget("day", 0.01)
    meter = metered(InMemoryModelSpendRepository(), caps)
    first, second = Counting(), Counting()
    alpha = JudgeEntry(provider="provider-a", model="alpha")
    beta = JudgeEntry(provider="provider-a", model="beta")

    evaluator = SemanticEvaluator(
        rotation=JudgeRotation(entries=(alpha, beta)),
        models={
            alpha.identifier: metered_language_model(first, asked=alpha.identifier, meter=meter),
            beta.identifier: metered_language_model(second, asked=beta.identifier, meter=meter),
        },
    )

    with pytest.raises(BudgetExceededError, match="Nothing was asked.*per day"):
        asyncio.run(
            evaluator.evaluate(
                ExpectedOutcome(
                    description="It agrees.", value="yes", comparison=OutcomeComparison.SEMANTIC
                ),
                "yes",
            )
        )

    assert (first.asked, second.asked) == (0, 0)
