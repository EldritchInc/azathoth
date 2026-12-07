"""Tests for price history: what a model cost at a time (ADR 0146, 1.8).

A model's price at a time is the provider's own, as Azathoth last observed
it by then. Where the provider gave none then, it is the prices document's
price in effect then, and otherwise unknown. A provider's own price is never
overridden.

A price the document filled into a listing is marked as the document's, so
an observation of it is never taken for the provider's. An observation made
before 1.8, which says neither, is the document's when its price is the one
the document gave then.
"""

from datetime import UTC, datetime
from typing import Any

from azathoth.providers import (
    InMemoryProviderModelObservationRepository,
    ModelPrices,
    ModelPricing,
    PricedModelDirectory,
    PriceHistory,
    PriceInEffect,
    ProviderModel,
    ProviderModelObservation,
)
from tests.providers.test_model_prices import StaticDirectory, listed

OPUS = "anthropic/claude-opus-5-5"

OWN = ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0)

RAISED = ModelPricing(input_usd_per_million_tokens=6.0, output_usd_per_million_tokens=30.0)

LAUNCH = ModelPricing(input_usd_per_million_tokens=15.0, output_usd_per_million_tokens=75.0)

CUT = ModelPricing(input_usd_per_million_tokens=5.0, output_usd_per_million_tokens=25.0)

PRICES = ModelPrices.model_validate(
    {
        "version": 2,
        "models": {
            OPUS: [
                {"until": "2026-11-01", **LAUNCH.model_dump()},
                {"from": "2026-11-01", **CUT.model_dump()},
            ]
        },
    }
)


def day(
    month: int,
    number: int,
) -> datetime:
    """Return midday, UTC, on a day of 2026."""

    return datetime(2026, month, number, 12, tzinfo=UTC)


def observed(
    when: datetime,
    pricing: ModelPricing | None,
    **marked: Any,
) -> ProviderModelObservation:
    """Return an observation of Opus, priced as given, at a time."""

    return ProviderModelObservation(
        observed_at=when,
        model=ProviderModel(
            provider="anthropic",
            model="claude-opus-5-5",
            display_name="Claude Opus 5.5",
            pricing=pricing,
            **marked,
        ),
    )


def history(
    *observations: ProviderModelObservation,
    prices: ModelPrices | None = PRICES,
) -> PriceHistory:
    """Return the price history of these observations and this document."""

    repository = InMemoryProviderModelObservationRepository()

    for observation in observations:
        repository.save(observation)

    return PriceHistory(observations=repository, prices=prices)


def test_a_providers_price_is_the_one_last_observed_by_then() -> None:
    prices = history(observed(day(10, 1), OWN), observed(day(11, 10), RAISED))

    assert prices.price_at(OPUS, day(10, 20)) == PriceInEffect(pricing=OWN, source="provider")
    assert prices.price_at(OPUS, day(11, 10)) == PriceInEffect(pricing=RAISED, source="provider")
    assert prices.price_at(OPUS, day(12, 1)) == PriceInEffect(pricing=RAISED, source="provider")


def test_a_providers_price_is_never_overridden_by_the_document() -> None:
    prices = history(observed(day(11, 5), OWN))

    assert prices.price_at(OPUS, day(11, 20)) == PriceInEffect(pricing=OWN, source="provider")


def test_before_a_model_was_observed_the_document_prices_it() -> None:
    prices = history(observed(day(11, 5), OWN))

    assert prices.price_at(OPUS, day(10, 20)) == PriceInEffect(pricing=LAUNCH, source="document")


def test_where_the_provider_gave_no_price_the_document_prices_it_as_it_did_then() -> None:
    prices = history(observed(day(10, 1), None))

    assert prices.price_at(OPUS, day(10, 20)) == PriceInEffect(pricing=LAUNCH, source="document")
    assert prices.price_at(OPUS, day(11, 20)) == PriceInEffect(pricing=CUT, source="document")


def test_a_price_the_document_filled_in_is_never_taken_for_the_providers() -> None:
    prices = history(observed(day(10, 1), LAUNCH, priced_by="document"))

    assert prices.price_at(OPUS, day(11, 20)) == PriceInEffect(pricing=CUT, source="document")


def test_an_observation_before_1_8_is_the_documents_when_its_price_is_the_documents() -> None:
    filled = history(observed(day(10, 1), LAUNCH))
    own = history(observed(day(10, 1), OWN))

    assert filled.price_at(OPUS, day(11, 20)) == PriceInEffect(pricing=CUT, source="document")
    assert own.price_at(OPUS, day(11, 20)) == PriceInEffect(pricing=OWN, source="provider")


def test_with_neither_a_model_is_unpriced() -> None:
    assert history(prices=None).price_at(OPUS, day(11, 20)) is None
    assert history(observed(day(10, 1), None), prices=None).price_at(OPUS, day(11, 20)) is None
    assert history().price_at("anthropic/claude-unlisted-1", day(11, 20)) is None


def test_a_variant_costs_what_its_model_costs() -> None:
    prices = history(observed(day(10, 1), OWN))

    assert prices.price_at(f"{OPUS}@high", day(10, 20)) == PriceInEffect(
        pricing=OWN, source="provider"
    )


def test_a_models_observations_are_read_once() -> None:
    class Counting(InMemoryProviderModelObservationRepository):
        reads = 0

        def observations_for_model(self, identifier: str) -> tuple[ProviderModelObservation, ...]:
            Counting.reads += 1

            return super().observations_for_model(identifier)

    repository = Counting()
    repository.save(observed(day(10, 1), OWN))
    prices = PriceHistory(observations=repository, prices=PRICES)

    for number in range(2, 20):
        prices.price_at(OPUS, day(10, number))

    assert Counting.reads == 1


# Marking the document's prices


def test_the_document_marks_the_prices_it_fills_in() -> None:
    directory = PricedModelDirectory(
        StaticDirectory(
            "anthropic",
            (
                ProviderModel(provider="anthropic", model="claude-opus-5-5", display_name="Opus"),
                ProviderModel(
                    provider="anthropic", model="claude-own-1", display_name="Own", pricing=OWN
                ),
            ),
        ),
        PRICES,
        now=lambda: day(11, 20),
    )
    models = listed(directory)

    assert models[OPUS].priced_by == "document"
    assert models["anthropic/claude-own-1"].priced_by is None


def test_a_providers_own_price_keeps_its_fingerprint() -> None:
    model = ProviderModel(provider="a", model="b", display_name="B", pricing=OWN)

    assert "priced_by" not in model.model_dump()
    assert model.fingerprint == ProviderModel.model_validate(model.model_dump()).fingerprint
    assert model.model_copy(update={"priced_by": "document"}).fingerprint != model.fingerprint
