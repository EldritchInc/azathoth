"""Contract tests for the caps on spend through the service API (ADR 0164)."""

import math
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pytest

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from tests.api.test_check import WORKFLOW_ID, document
from tests.api.test_restricted_runs import context_step

ERIS = "Eris Discordia <eris@example.com>"

MISSING = UUID("c1640000-0000-4000-8000-0000000003ff")


@pytest.fixture
def instance(
    location: str,
) -> Iterator[api.Azathoth]:
    """Return an instance holding one workflow, recording Eris as who sets each budget."""

    with api.Azathoth(open_repositories(location), author=ERIS) as opened:
        opened.workflows.import_document(document(context_step()))

        yield opened


def held(
    budgets: api.Budgets,
) -> list[tuple[str, UUID | None, float]]:
    """Return each budget as its scope, workflow and amount, in the order listed."""

    return [(budget.scope, budget.workflow_id, budget.limit_usd) for budget in budgets.budgets]


# Reading


def test_an_instance_caps_nothing_until_a_budget_is_set(
    instance: api.Azathoth,
) -> None:
    budgets = instance.budgets.list()

    assert budgets.budgets == ()
    assert (
        budgets.output_allowance_tokens,
        budgets.output_allowance_set_by,
        budgets.output_allowance_set_at,
    ) == (4_096, None, None)


# Setting


def test_a_budget_is_set_with_who_set_it(
    instance: api.Azathoth,
) -> None:
    budgets = instance.budgets.set("day", 5)

    (budget,) = budgets.budgets

    assert (budget.scope, budget.workflow_id, budget.limit_usd) == ("day", None, 5.0)
    assert budget.set_by == api.Author(name="Eris Discordia", email="eris@example.com")
    assert instance.budgets.list() == budgets


def test_every_budget_is_listed_per_run_then_per_day_week_and_month(
    instance: api.Azathoth,
) -> None:
    instance.budgets.set("month", 100.0)
    instance.budgets.set("run", 2.0, workflow_id=WORKFLOW_ID)
    instance.budgets.set("week", 20.0)
    instance.budgets.set("run", 0.5)

    assert held(instance.budgets.set("day", 5.0)) == [
        ("run", None, 0.5),
        ("run", WORKFLOW_ID, 2.0),
        ("day", None, 5.0),
        ("week", None, 20.0),
        ("month", None, 100.0),
    ]


def test_setting_a_budget_again_replaces_it(
    instance: api.Azathoth,
) -> None:
    instance.budgets.set("run", 0.5)

    assert held(instance.budgets.set("run", 0.75)) == [("run", None, 0.75)]


@pytest.mark.parametrize("limit", [-1, math.inf, math.nan, True])
def test_a_budget_is_an_amount_of_0_or_more(
    instance: api.Azathoth,
    limit: Any,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match="amount of US dollars of 0 or more"):
        instance.budgets.set("day", limit)


def test_a_budget_caps_a_run_or_a_day_week_or_month(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match="per run, day, week or month, not 'year'"):
        instance.budgets.set("year", 5.0)  # type: ignore[arg-type]


def test_only_a_budget_per_run_names_a_workflow(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match="Only a budget per run names a workflow"):
        instance.budgets.set("day", 5.0, workflow_id=WORKFLOW_ID)


def test_a_budget_names_a_workflow_that_is_configured(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match=f"Workflow {MISSING} is not configured"):
        instance.budgets.set("run", 5.0, workflow_id=MISSING)

    assert instance.budgets.list().budgets == ()


# Clearing


def test_a_budget_is_cleared_and_the_rest_stand(
    instance: api.Azathoth,
) -> None:
    instance.budgets.set("run", 0.5)
    instance.budgets.set("run", 2.0, workflow_id=WORKFLOW_ID)

    assert held(instance.budgets.clear("run")) == [("run", WORKFLOW_ID, 2.0)]
    assert held(instance.budgets.clear("run", workflow_id=WORKFLOW_ID)) == []


def test_clearing_a_budget_that_is_not_set_is_not_found(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match="No budget per week is set"):
        instance.budgets.clear("week")

    with pytest.raises(
        api.NotFoundError, match=f"No budget per run of workflow {WORKFLOW_ID} is set"
    ):
        instance.budgets.clear("run", workflow_id=WORKFLOW_ID)


def test_clearing_names_what_it_may_clear(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.InvalidArgumentError):
        instance.budgets.clear("year")  # type: ignore[arg-type]

    with pytest.raises(api.InvalidArgumentError, match="Only a budget per run names a workflow"):
        instance.budgets.clear("month", workflow_id=WORKFLOW_ID)


# The output allowance


def test_the_output_allowance_is_set_with_who_set_it_and_returns_to_its_default(
    instance: api.Azathoth,
) -> None:
    set_now = instance.budgets.set_output_allowance(2_048)

    assert set_now.output_allowance_tokens == 2_048
    assert set_now.output_allowance_set_by == api.Author(
        name="Eris Discordia", email="eris@example.com"
    )
    assert set_now.output_allowance_set_at is not None

    restored = instance.budgets.set_output_allowance(None)

    assert (
        restored.output_allowance_tokens,
        restored.output_allowance_set_by,
        restored.output_allowance_set_at,
    ) == (4_096, None, None)


@pytest.mark.parametrize("tokens", [0, -5, True, 2.5])
def test_an_output_allowance_is_a_positive_number_of_tokens(
    instance: api.Azathoth,
    tokens: Any,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match="output allowance"):
        instance.budgets.set_output_allowance(tokens)

    assert instance.budgets.list().output_allowance_tokens == 4_096
