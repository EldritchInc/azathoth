"""Tests that the caps an operator sets on spend are kept with who set them (ADR 0164)."""

import math
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.budgets import (
    DEFAULT_OUTPUT_ALLOWANCE,
    DEFAULT_OUTPUT_ALLOWANCE_TOKENS,
    Budget,
    BudgetRepository,
    InMemoryBudgetRepository,
    OutputAllowance,
    SQLiteBudgetRepository,
)
from azathoth.revisions import Author

ERIS = Author(name="Eris Discordia", email="eris@example.com")

QQ = Author(name="QQ")

COUNT = UUID("c1640000-0000-4000-8000-000000000301")

SUMMARIZE = UUID("c1640000-0000-4000-8000-000000000302")


@pytest.fixture(params=["memory", "sqlite"])
def caps(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[BudgetRepository]:
    """Return where caps on spend are kept, in memory and in SQLite in turn."""

    if request.param == "memory":
        yield InMemoryBudgetRepository()
    else:
        yield SQLiteBudgetRepository(tmp_path / "azathoth.db")


def held(
    caps: BudgetRepository,
) -> list[tuple[str, UUID | None, float]]:
    """Return each budget as its scope, workflow and amount, in the order listed."""

    return [(budget.scope, budget.workflow_id, budget.limit_usd) for budget in caps.budgets()]


# Budgets


def test_nothing_is_capped_until_a_budget_is_set(
    caps: BudgetRepository,
) -> None:
    assert caps.budgets() == ()


def test_a_budget_is_kept_with_who_set_it_and_when(
    caps: BudgetRepository,
) -> None:
    before = datetime.now(UTC)

    budget = caps.set_budget("day", 5.0, author=ERIS)

    (kept,) = caps.budgets()

    assert kept == budget
    assert (kept.scope, kept.workflow_id, kept.limit_usd, kept.author) == ("day", None, 5.0, ERIS)
    assert before <= kept.set_at <= datetime.now(UTC)
    assert kept.set_at.tzinfo is UTC


def test_budgets_are_listed_per_run_then_per_day_week_and_month(
    caps: BudgetRepository,
) -> None:
    caps.set_budget("month", 100.0)
    caps.set_budget("run", 2.0, workflow_id=SUMMARIZE)
    caps.set_budget("day", 5.0)
    caps.set_budget("run", 0.5)
    caps.set_budget("week", 20.0)
    caps.set_budget("run", 1.0, workflow_id=COUNT)

    assert held(caps) == [
        ("run", None, 0.5),
        ("run", COUNT, 1.0),
        ("run", SUMMARIZE, 2.0),
        ("day", None, 5.0),
        ("week", None, 20.0),
        ("month", None, 100.0),
    ]


def test_setting_a_budget_again_replaces_it_and_who_set_it(
    caps: BudgetRepository,
) -> None:
    caps.set_budget("day", 5.0, author=ERIS)
    caps.set_budget("day", 7.5, author=QQ)

    (budget,) = caps.budgets()

    assert (budget.limit_usd, budget.author) == (7.5, QQ)


def test_a_workflows_budget_per_run_stands_beside_the_one_for_every_run(
    caps: BudgetRepository,
) -> None:
    caps.set_budget("run", 0.5)
    caps.set_budget("run", 2.0, workflow_id=COUNT)

    assert caps.clear_budget("run", workflow_id=COUNT)
    assert held(caps) == [("run", None, 0.5)]


def test_clearing_says_whether_a_budget_was_set(
    caps: BudgetRepository,
) -> None:
    caps.set_budget("week", 20.0)

    assert caps.clear_budget("week")
    assert not caps.clear_budget("week")
    assert not caps.clear_budget("run", workflow_id=COUNT)
    assert caps.budgets() == ()


def test_a_budget_of_nothing_is_kept(
    caps: BudgetRepository,
) -> None:
    caps.set_budget("day", 0.0)

    assert held(caps) == [("day", None, 0.0)]


def test_a_budget_is_kept_to_the_fraction_of_a_cent(
    caps: BudgetRepository,
) -> None:
    caps.set_budget("run", 0.0042)

    assert held(caps) == [("run", None, 0.0042)]


def test_one_process_reads_the_budgets_another_set(
    tmp_path: Path,
) -> None:
    SQLiteBudgetRepository(tmp_path / "azathoth.db").set_budget("month", 100.0, author=ERIS)

    (budget,) = SQLiteBudgetRepository(tmp_path / "azathoth.db").budgets()

    assert (budget.scope, budget.limit_usd, budget.author) == ("month", 100.0, ERIS)


# What a budget may not be


@pytest.mark.parametrize("limit", [-0.01, math.inf, math.nan])
def test_a_budget_is_a_finite_amount_of_0_or_more(
    caps: BudgetRepository,
    limit: float,
) -> None:
    with pytest.raises(ValidationError):
        caps.set_budget("day", limit)

    assert caps.budgets() == ()


@pytest.mark.parametrize("scope", ["day", "week", "month"])
def test_only_a_budget_per_run_names_a_workflow(
    caps: BudgetRepository,
    scope: str,
) -> None:
    with pytest.raises(ValidationError, match="Only a budget per run names a workflow"):
        caps.set_budget(scope, 5.0, workflow_id=COUNT)  # type: ignore[arg-type]


def test_a_budget_caps_a_run_or_a_day_week_or_month() -> None:
    with pytest.raises(ValidationError):
        Budget.model_validate({"scope": "year", "limit_usd": 1.0, "set_at": datetime.now(UTC)})


def test_when_a_budget_was_set_names_its_offset_and_is_kept_in_utc() -> None:
    eastern = datetime(2026, 12, 7, 12, 0, tzinfo=timezone(timedelta(hours=-5)))

    with pytest.raises(ValidationError, match="name its offset"):
        Budget(scope="day", limit_usd=1.0, set_at=datetime(2026, 12, 7, 12, 0))

    assert Budget(scope="day", limit_usd=1.0, set_at=eastern).set_at == datetime(
        2026, 12, 7, 17, 0, tzinfo=UTC
    )


# The output allowance


def test_the_output_allowance_is_4096_tokens_until_it_is_set(
    caps: BudgetRepository,
) -> None:
    assert DEFAULT_OUTPUT_ALLOWANCE_TOKENS == 4_096
    assert caps.output_allowance() == DEFAULT_OUTPUT_ALLOWANCE
    assert caps.output_allowance().default


def test_the_output_allowance_is_kept_with_who_set_it(
    caps: BudgetRepository,
) -> None:
    set_now = caps.set_output_allowance(2_048, author=ERIS)
    allowance = caps.output_allowance()

    assert allowance == set_now
    assert (allowance.tokens, allowance.author, allowance.default) == (2_048, ERIS, False)


def test_the_output_allowance_returns_to_its_default(
    caps: BudgetRepository,
) -> None:
    caps.set_output_allowance(2_048, author=ERIS)

    assert caps.set_output_allowance(None) == DEFAULT_OUTPUT_ALLOWANCE
    assert caps.output_allowance() == DEFAULT_OUTPUT_ALLOWANCE


def test_an_output_allowance_is_at_least_one_token(
    caps: BudgetRepository,
) -> None:
    with pytest.raises(ValidationError):
        caps.set_output_allowance(0)

    with pytest.raises(ValidationError):
        OutputAllowance(tokens=-1)

    assert caps.output_allowance() == DEFAULT_OUTPUT_ALLOWANCE
