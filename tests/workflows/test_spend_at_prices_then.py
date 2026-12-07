"""Tests that spend prices each call at the price in effect when it ran.

A call not billed has its recorded tokens priced again at its model's price
then: each kind of token at its own rate, a variant as its model. What the
call recorded is kept beside it, and a billed call is never priced again. A
call whose tokens are unknown, or that nothing priced then, keeps only what
it recorded. A report says what the calls cost then wherever it differs
from what they recorded, and is as it always was where it does not.
"""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from azathoth.providers import ModelPricing, PriceInEffect
from azathoth.workflows import (
    InMemoryRunChildRepository,
    SpendEntry,
    SpendTotals,
    WorkflowRun,
    WorkflowRunEvaluation,
    spend_ledger,
    spend_report,
)
from azathoth.workflows.spend import priced_then
from tests.workflows.test_call_cost_contract import SINCE, UNTIL, prompted
from tests.workflows.test_spend_ledger import Calling, call, judged, ledger, one_run

RAN = datetime(2026, 11, 20, 12, tzinfo=UTC)

THEN = ModelPricing(
    input_usd_per_million_tokens=2.0,
    output_usd_per_million_tokens=10.0,
    cached_input_usd_per_million_tokens=0.2,
    cache_write_input_usd_per_million_tokens=2.5,
)


DOCUMENTED = PriceInEffect(pricing=THEN, source="document")


class Prices:
    """What each model cost: one price for every model, and every question kept."""

    def __init__(
        self,
        price: PriceInEffect | None = DOCUMENTED,
    ) -> None:
        self._price = price
        self.asked: list[tuple[str, datetime]] = []

    def __call__(
        self,
        identifier: str,
        at: datetime,
    ) -> PriceInEffect | None:
        self.asked.append((identifier, at))

        return self._price


def entry(
    cost: float | None,
    basis: str | None = "estimated",
    *,
    prompt: int | None = 1_000_000,
    completion: int | None = 100_000,
    cached: int | None = None,
    written: int | None = None,
    model: str = "claude-opus-5-5@high",
) -> SpendEntry:
    """Return one call of Opus that recorded a cost and its tokens."""

    return SpendEntry.model_validate(
        {
            "at": RAN,
            "source": "run",
            "workflow_id": UUID(int=1),
            "workflow_name": "asked",
            "run_id": UUID(int=2),
            "provider": "anthropic",
            "model": model,
            "cost_usd": cost,
            "cost_basis": basis if cost is not None else None,
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "cached_prompt_tokens": cached,
            "cache_write_prompt_tokens": written,
        }
    )


# A call


def test_a_call_is_priced_at_its_tokens_at_the_price_then_beside_what_it_recorded() -> None:
    prices = Prices()

    priced = priced_then(entry(5.0), prices)

    assert priced.priced_usd == pytest.approx(2.0 + 1.0)
    assert priced.price_source == "document"
    assert priced.cost_usd == 5.0
    assert priced.cost_basis == "estimated"
    assert prices.asked == [("anthropic/claude-opus-5-5@high", RAN)]


def test_each_kind_of_token_is_priced_at_its_own_rate() -> None:
    priced = priced_then(entry(5.0, cached=600_000, written=100_000), Prices())

    assert priced.priced_usd == pytest.approx(0.3 * 2.0 + 0.6 * 0.2 + 0.1 * 2.5 + 1.0)


def test_a_call_unpriced_when_recorded_is_priced_if_a_price_was_in_effect() -> None:
    priced = priced_then(entry(None), Prices())

    assert priced.cost_usd is None
    assert priced.priced_usd == pytest.approx(3.0)


def test_a_billed_call_is_never_priced_again() -> None:
    prices = Prices()

    assert priced_then(entry(5.0, "billed"), prices) == entry(5.0, "billed")
    assert prices.asked == []


@pytest.mark.parametrize(("prompt", "completion"), [(None, 100), (100, None)])
def test_a_call_whose_tokens_are_unknown_keeps_what_it_recorded(
    prompt: int | None,
    completion: int | None,
) -> None:
    recorded = entry(5.0, prompt=prompt, completion=completion)

    assert priced_then(recorded, Prices()) == recorded


def test_a_call_nothing_priced_then_keeps_what_it_recorded() -> None:
    assert priced_then(entry(5.0), Prices(None)) == entry(5.0)


# A ledger


def test_a_ledger_prices_its_steps_and_its_judges_at_the_price_then() -> None:
    run = prompted(0.0042, "estimated")
    billed = one_run(Calling(0.25, basis="billed"))
    prices = Prices()
    evaluations = (
        judged(run, call("xai/grok-5", 0.02, "estimated"), call("acme/judge", 0.01, "billed")),
    )

    entries = ledger([run, billed], evaluations=evaluations)
    repriced = sorted(
        (
            each.source,
            each.cost_usd,
            each.priced_usd,
            each.prompt_tokens,
            each.completion_tokens,
        )
        for each in ledger_priced([run, billed], evaluations, prices)
    )

    assert [each.priced_usd for each in entries] == [None] * 4
    assert repriced == sorted(
        [
            ("run", 0.0042, pytest.approx((1_200 * 2.0 + 300 * 10.0) / 1e6), 1_200, 300),
            ("run", 0.25, None, None, None),
            ("judging", 0.02, pytest.approx((10 * 2.0 + 2 * 10.0) / 1e6), 10, 2),
            ("judging", 0.01, None, 10, 2),
        ],
        key=str,
    )


def ledger_priced(
    runs: list[WorkflowRun],
    evaluations: tuple[WorkflowRunEvaluation, ...],
    prices: Prices,
) -> tuple[SpendEntry, ...]:
    """Return the ledger of the runs given, each call priced at the price then."""

    return spend_ledger(
        runs=runs,
        children_of=InMemoryRunChildRepository().children_of,
        production_run_ids=frozenset(),
        evaluations=evaluations,
        price_at=prices,
    )


# A report


def totals(
    *entries: SpendEntry,
) -> SpendTotals:
    """Return what a report of these calls totals."""

    return spend_report(entries, since=SINCE, until=UNTIL, period="month").totals


def test_a_report_says_what_the_calls_cost_then_beside_what_they_recorded() -> None:
    priced = [
        priced_then(each, Prices()) for each in (entry(5.0), entry(None), entry(1.0, "billed"))
    ]

    assert totals(*priced) == SpendTotals(
        billed_usd=1.0,
        estimated_usd=5.0,
        calls=3,
        unpriced_calls=1,
        estimated_then_usd=6.0,
        unpriced_then_calls=0,
    )


def test_a_call_still_unpriced_then_is_counted_then_too() -> None:
    unpriced = priced_then(entry(None, prompt=None), Prices())
    priced = priced_then(entry(5.0), Prices())

    assert totals(unpriced, priced) == SpendTotals(
        billed_usd=0.0,
        estimated_usd=5.0,
        calls=2,
        unpriced_calls=1,
        estimated_then_usd=3.0,
        unpriced_then_calls=1,
    )


def test_where_the_price_then_is_what_was_recorded_a_report_is_as_it_always_was() -> None:
    same = priced_then(entry(3.0), Prices())

    assert totals(same) == SpendTotals(billed_usd=0.0, estimated_usd=3.0, calls=1, unpriced_calls=0)
    assert totals(entry(5.0)) == SpendTotals(
        billed_usd=0.0, estimated_usd=5.0, calls=1, unpriced_calls=0
    )


def test_each_group_says_what_its_calls_cost_then() -> None:
    report = spend_report(
        (priced_then(entry(5.0), Prices()), entry(2.0, model="other")),
        since=SINCE,
        until=UNTIL,
        period="month",
        group="model",
    )

    by_key = {group.key: group for group in report.groups}

    assert by_key["anthropic/claude-opus-5-5@high"].estimated_then_usd == pytest.approx(3.0)
    assert by_key["anthropic/other"].estimated_then_usd is None
