"""Contract tests for spend at the price in effect when each call ran.

An instance prices each call not billed again from its recorded tokens: at
its provider's own price as Azathoth last observed it by then, else the
prices document's price then. A report says what that comes to wherever it
differs from what the calls recorded, as JSON, as CSV and as text.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import SecretStr

from azathoth import api
from azathoth.cli.rendering.spend import PRICES_THEN_NOTE, render_spend_report
from azathoth.context import Context
from azathoth.execution import ExecutionResult
from azathoth.persistence.repositories import Repositories, open_repositories
from azathoth.providers import (
    MODEL_PRICES_VARIABLE,
    ModelPricing,
    ProviderModel,
    ProviderModelObservation,
)
from azathoth.strategies import StrategyExecutionMetrics
from azathoth.workflows import WorkflowRun, WorkflowStepAttempt, WorkflowStepRun
from tests.api.test_spend import SINCE, STEP_ID, STRATEGY_ID, UNTIL, WORKFLOW


@pytest.fixture
def repositories(location: str) -> Repositories:
    """Return the instance's repositories."""

    return open_repositories(location)


RAN = datetime.fromisoformat("2026-11-18T12:00:00-05:00")

OWN = ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0)


def kept(
    stored: Repositories,
    cost: float | None,
    *,
    provider: str = "anthropic",
    model: str = "claude-opus-5-5",
) -> WorkflowRun:
    """Keep one run of one step that recorded a million prompt tokens and a tenth as many out."""

    execution = ExecutionResult(
        strategy_id=STRATEGY_ID,
        strategy_name="prompt",
        strategy_version="1.0.0",
        output="done",
        metrics=StrategyExecutionMetrics(
            provider=provider,
            model=model,
            prompt_tokens=1_000_000,
            completion_tokens=100_000,
            total_tokens=1_100_000,
            estimated_cost_usd=cost,
            cost_basis=None if cost is None else "estimated",
        ),
        initial_context=Context(),
        final_context=Context(),
        started_at=RAN - timedelta(seconds=1),
        completed_at=RAN,
    )
    run = WorkflowRun(
        workflow=WORKFLOW,
        steps=(
            WorkflowStepRun(
                step_id=STEP_ID,
                layer_index=0,
                execution=execution,
                attempts=(
                    WorkflowStepAttempt(
                        attempt_number=1,
                        started_at=execution.started_at,
                        completed_at=RAN,
                        execution=execution,
                    ),
                ),
            ),
        ),
        initial_context=Context(),
        final_context=Context(),
        started_at=execution.started_at,
        completed_at=RAN,
    )
    stored.runs.save(run)

    return run


def observed(
    stored: Repositories,
    pricing: ModelPricing | None,
    when: datetime = datetime(2026, 11, 1, tzinfo=UTC),
) -> None:
    """Record that Anthropic listed Opus at a price."""

    stored.provider_observations.save(
        ProviderModelObservation(
            observed_at=when,
            model=ProviderModel(
                provider="anthropic",
                model="claude-opus-5-5",
                display_name="Claude Opus 5.5",
                pricing=pricing,
            ),
        )
    )


def report(
    instance: api.Azathoth,
) -> api.SpendReport:
    """Return the instance's report of the days the calls ran in."""

    return instance.spend.report(since=SINCE, until=UNTIL, time_zone="America/New_York")


def test_a_call_is_priced_at_its_providers_price_when_it_ran(
    repositories: Repositories,
    instance: api.Azathoth,
) -> None:
    observed(repositories, OWN)
    kept(repositories, 9.0)

    totals = report(instance).totals

    assert (totals.estimated_usd, totals.estimated_then_usd, totals.unpriced_then_calls) == (
        9.0,
        4.5,
        0,
    )


def test_a_provider_observed_after_the_call_ran_does_not_price_it(
    repositories: Repositories,
    instance: api.Azathoth,
) -> None:
    observed(repositories, OWN, datetime(2026, 12, 1, tzinfo=UTC))
    kept(repositories, 9.0)

    totals = report(instance).totals

    assert totals.estimated_then_usd is None
    assert totals.unpriced_then_calls is None


def test_where_nothing_priced_a_call_again_the_report_is_as_it_always_was(
    repositories: Repositories,
    instance: api.Azathoth,
) -> None:
    kept(repositories, 9.0)
    kept(repositories, None)

    assert report(instance).totals == api.SpendTotals(
        billed_usd=0.0, estimated_usd=9.0, calls=2, unpriced_calls=1
    )


def test_the_prices_document_prices_what_its_provider_did_not(
    repositories: Repositories,
    location: str,
    tmp_path: Path,
) -> None:
    observed(repositories, None)
    kept(repositories, None)
    document = tmp_path / "model-prices.json"
    document.write_text(
        json.dumps(
            {
                "version": 2,
                "models": {
                    "anthropic/claude-opus-5-5": [
                        {
                            "until": "2026-12-01",
                            "input_usd_per_million_tokens": 5,
                            "output_usd_per_million_tokens": 25,
                        }
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    spend = api.Spend(
        lambda: repositories,
        api.ProviderSettings(provider_secrets=((MODEL_PRICES_VARIABLE, SecretStr(str(document))),)),
    )

    totals = spend.report(since=SINCE, until=UNTIL, time_zone="America/New_York").totals

    assert (totals.unpriced_calls, totals.estimated_then_usd, totals.unpriced_then_calls) == (
        1,
        7.5,
        0,
    )


def test_a_prices_document_that_cannot_be_used_is_a_provider_configuration_error(
    repositories: Repositories,
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing.json"
    spend = api.Spend(
        lambda: repositories,
        api.ProviderSettings(provider_secrets=((MODEL_PRICES_VARIABLE, SecretStr(str(missing))),)),
    )

    with pytest.raises(api.ProviderConfigurationError) as raised:
        spend.report(since=SINCE, until=UNTIL)

    assert str(raised.value).startswith(f"{MODEL_PRICES_VARIABLE} {missing} is not a valid")


def test_a_csv_says_what_each_group_cost_then(
    repositories: Repositories,
    instance: api.Azathoth,
) -> None:
    observed(repositories, OWN)
    kept(repositories, 9.0)

    rows = api.spend_csv(report(instance)).splitlines()

    assert rows[0].endswith(",estimated_then_usd,unpriced_then_calls")
    assert rows[1].endswith(",0.0,9.0,1,0,4.5,0")
    assert rows[2].endswith(",0.0,0.0,0,0,,")


def test_the_text_says_what_the_calls_cost_then(
    repositories: Repositories,
    instance: api.Azathoth,
) -> None:
    observed(repositories, OWN)
    kept(repositories, 9.0)

    text = render_spend_report(report(instance))

    assert "Estimated: $9.000000\n" in text
    assert "Estimated At Prices Then: $4.500000\nUnpriced Calls At Prices Then: 0\n" in text
    assert (
        "summarize: $0.000000 billed, $9.000000 estimated, 1 call; "
        "at prices then $4.500000 estimated"
    ) in text
    assert text.endswith(PRICES_THEN_NOTE)


def test_the_text_of_a_report_nothing_priced_again_is_as_it_always_was(
    repositories: Repositories,
    instance: api.Azathoth,
) -> None:
    kept(repositories, 9.0)

    text = render_spend_report(report(instance))

    assert "At Prices Then" not in text
    assert "at prices then" not in text
