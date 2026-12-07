"""Tests for dated prices: what a model cost when (ADR 0146, 1.8).

Version 2 of the prices document gives each model a list of prices, each in
effect from a date or a time, `from`, until another, `until`. A price with
no `until` runs until the next one's `from`, and the last until it is
replaced. A date is its midnight in UTC, and a time says its offset. A
model's first price may name no `from`, and is in effect from the start.
Version 1's prices are in effect at every time.

Prices that overlap, come out of order or end before they begin are
refused, naming the model and the dates. Discovery fills in the price in
effect when it lists a model.
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from azathoth.providers import (
    ModelPricesConfigurationError,
    ModelPricing,
    PricedModelDirectory,
    load_model_prices,
)
from tests.providers.test_model_prices import ANTHROPIC, StaticDirectory, listed

OPUS = "anthropic/claude-opus-5-5"

LAUNCH: dict[str, float] = {"input_usd_per_million_tokens": 15, "output_usd_per_million_tokens": 75}

CUT: dict[str, float] = {"input_usd_per_million_tokens": 5, "output_usd_per_million_tokens": 25}

LATER: dict[str, float] = {
    "input_usd_per_million_tokens": 4,
    "output_usd_per_million_tokens": 20,
    "cached_input_usd_per_million_tokens": 0.4,
}

DOCUMENT: dict[str, Any] = {
    "version": 2,
    "models": {
        OPUS: [
            {"until": "2026-11-01", **LAUNCH},
            {"from": "2026-11-01", **CUT},
            {"from": "2026-12-01T09:00:00-05:00", **LATER},
        ],
        "anthropic/claude-haiku-5-5": [
            {"from": "2026-10-01", "until": "2026-10-15", **CUT},
            {"from": "2026-11-01", **LAUNCH},
        ],
    },
}


def write(
    tmp_path: Path,
    content: object = DOCUMENT,
) -> Path:
    """Write one document, and return its path."""

    path = tmp_path / "model-prices.json"
    path.write_text(json.dumps(content), encoding="utf-8")

    return path


def at(
    text: str,
) -> datetime:
    """Return a time, which says its offset."""

    return datetime.fromisoformat(text)


def pricing(
    rates: dict[str, float],
) -> ModelPricing:
    """Return the price these rates make."""

    return ModelPricing.model_validate(rates)


@pytest.mark.parametrize(
    ("when", "rates"),
    [
        ("2025-01-01T00:00:00+00:00", LAUNCH),
        ("2026-10-31T23:59:59+00:00", LAUNCH),
        ("2026-11-01T00:00:00+00:00", CUT),
        ("2026-12-01T08:59:59-05:00", CUT),
        ("2026-12-01T14:00:00+00:00", LATER),
        ("2030-01-01T00:00:00+00:00", LATER),
    ],
)
def test_a_model_costs_the_price_in_effect_when_asked(
    tmp_path: Path,
    when: str,
    rates: dict[str, float],
) -> None:
    prices = load_model_prices(write(tmp_path))

    assert prices.price(OPUS, at(when)) == pricing(rates)


@pytest.mark.parametrize(
    ("when", "rates"),
    [
        ("2026-09-30T23:59:59+00:00", None),
        ("2026-10-01T00:00:00+00:00", CUT),
        ("2026-10-15T00:00:00+00:00", None),
        ("2026-11-01T00:00:00+00:00", LAUNCH),
    ],
)
def test_a_model_is_unpriced_before_its_first_price_and_between_two(
    tmp_path: Path,
    when: str,
    rates: dict[str, float] | None,
) -> None:
    prices = load_model_prices(write(tmp_path))

    assert prices.price("anthropic/claude-haiku-5-5", at(when)) == (
        None if rates is None else pricing(rates)
    )
    assert prices.price("anthropic/claude-unlisted-1", at(when)) is None


def test_a_price_asked_for_with_no_time_is_the_one_in_effect_now(
    tmp_path: Path,
) -> None:
    prices = load_model_prices(write(tmp_path))

    assert prices.price(OPUS) == prices.price(OPUS, datetime.now(tz=UTC)) == pricing(LATER)


def test_a_version_1_price_is_in_effect_at_every_time(
    tmp_path: Path,
) -> None:
    prices = load_model_prices(write(tmp_path, {"version": 1, "models": {OPUS: CUT}}))

    for when in ("1999-01-01T00:00:00+00:00", "2026-12-07T08:00:00-05:00"):
        assert prices.price(OPUS, at(when)) == pricing(CUT)


def test_a_documents_dates_read_as_given(
    tmp_path: Path,
) -> None:
    prices = load_model_prices(write(tmp_path))
    dated = prices.models[OPUS]

    assert [(price.starts, price.ends) for price in dated] == [
        (None, datetime(2026, 11, 1, tzinfo=UTC)),
        (datetime(2026, 11, 1, tzinfo=UTC), None),
        (datetime(2026, 12, 1, 9, tzinfo=timezone(timedelta(hours=-5))), None),
    ]


# Refusals


def refused(
    tmp_path: Path,
    *prices: dict[str, Any],
    version: int = 2,
) -> str:
    """Return why a document pricing one model so is refused."""

    with pytest.raises(ModelPricesConfigurationError) as raised:
        load_model_prices(
            write(
                tmp_path,
                {"version": version, "models": {OPUS: list(prices) if version == 2 else prices[0]}},
            )
        )

    return str(raised.value)


def test_prices_that_overlap_are_refused(
    tmp_path: Path,
) -> None:
    said = refused(
        tmp_path,
        {"from": "2026-10-01", "until": "2026-11-15", **LAUNCH},
        {"from": "2026-11-01", **CUT},
    )

    assert (
        f"{OPUS}: its price from 2026-11-01T00:00:00+00:00 begins before its price from "
        "2026-10-01T00:00:00+00:00 ends, at 2026-11-15T00:00:00+00:00"
    ) in said


def test_prices_out_of_order_are_refused(
    tmp_path: Path,
) -> None:
    said = refused(
        tmp_path,
        {"from": "2026-11-01", **CUT},
        {"from": "2026-10-01", **LAUNCH},
    )

    assert (
        f"{OPUS}: its price from 2026-10-01T00:00:00+00:00 comes after its price from "
        "2026-11-01T00:00:00+00:00; list its prices in the order they took effect"
    ) in said


def test_a_price_that_ends_before_it_begins_is_refused(
    tmp_path: Path,
) -> None:
    said = refused(tmp_path, {"from": "2026-11-01", "until": "2026-11-01", **CUT})

    assert (
        f"{OPUS}: its price from 2026-11-01T00:00:00+00:00 ends at "
        "2026-11-01T00:00:00+00:00, before it begins"
    ) in said


def test_only_a_models_first_price_may_name_no_start(
    tmp_path: Path,
) -> None:
    said = refused(tmp_path, {"until": "2026-10-01", **LAUNCH}, CUT)

    assert f"{OPUS}: only its first price may name no from" in said


def test_a_time_that_says_no_offset_is_refused(
    tmp_path: Path,
) -> None:
    said = refused(tmp_path, {"from": "2026-11-01T09:00:00", **CUT})

    assert "a time must say its offset, such as 2026-11-01T09:00:00-05:00" in said


def test_a_model_with_no_prices_is_refused(
    tmp_path: Path,
) -> None:
    said = refused(tmp_path)

    assert f"{OPUS}: it has no prices" in said


def test_a_version_1_price_names_no_dates(
    tmp_path: Path,
) -> None:
    said = refused(tmp_path, {"from": "2026-11-01", **CUT}, version=1)

    assert f"{OPUS}: a version 1 price names no dates; dated prices are version 2" in said


def test_a_version_2_model_lists_its_prices(
    tmp_path: Path,
) -> None:
    with pytest.raises(ModelPricesConfigurationError) as raised:
        load_model_prices(write(tmp_path, {"version": 2, "models": {OPUS: CUT}}))

    assert f"{OPUS}: version 2 lists each model's prices" in str(raised.value)


# Discovery


def test_discovery_fills_in_the_price_in_effect_when_it_lists(
    tmp_path: Path,
) -> None:
    prices = load_model_prices(write(tmp_path))

    def directory(when: str) -> PricedModelDirectory:
        return PricedModelDirectory(
            StaticDirectory("anthropic", ANTHROPIC._models),
            prices,
            now=lambda: at(when),
        )

    assert listed(directory("2026-10-20T00:00:00+00:00"))[OPUS].pricing == pricing(LAUNCH)
    assert listed(directory("2026-11-20T00:00:00+00:00"))[OPUS].pricing == pricing(CUT)

    haiku = asyncio.run(directory("2026-10-20T00:00:00+00:00").model("claude-haiku-5-5"))

    assert haiku is not None
    assert haiku.pricing is None
