"""The prices document: prices for models their provider does not price (ADR 0146).

Many providers do not say what their models cost: Anthropic's, OpenAI's and
Mistral's model listings name no price. An unpriced model can run, but the
optimizer never substitutes it as a cheaper model, and its spend is
unknown. `AZATHOTH_MODEL_PRICES` names a JSON document that prices models by
their full identifier:

```json
{
  "version": 1,
  "models": {
    "anthropic/claude-opus-5-5": {
      "input_usd_per_million_tokens": 5,
      "output_usd_per_million_tokens": 25
    }
  }
}
```

A declared price fills in only where a model's provider gives none. A
provider's own price is the truth about what it charges, and is never
overridden.

Version 2 says what a model cost when. Each model has a list of prices, each
in effect from a date or a time, `from`, until another, `until`:

```json
{
  "version": 2,
  "models": {
    "anthropic/claude-opus-5-5": [
      {"until": "2026-11-01", "input_usd_per_million_tokens": 15,
       "output_usd_per_million_tokens": 75},
      {"from": "2026-11-01", "input_usd_per_million_tokens": 5,
       "output_usd_per_million_tokens": 25}
    ]
  }
}
```

A date is its midnight in UTC, and a time says its offset. A price with no
`until` runs until the next one's `from`, and the last until it is replaced;
only a model's first price may name no `from`. Prices are listed in the
order they took effect, and none overlaps another. A version 1 price is in
effect at every time.
"""

import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any, Final, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from azathoth.providers.exceptions import ProviderSetupError
from azathoth.providers.models import ModelPricing
from azathoth.providers.provider_directory import ProviderModelDirectory
from azathoth.providers.provider_models import ProviderModel

MODEL_PRICES_VARIABLE: Final = "AZATHOTH_MODEL_PRICES"
"""The variable naming the prices document."""

IDENTIFIER_PATTERN: Final = r"^[^/\s]+/\S+$"
"""A model's full identifier: its provider, a slash, and its model."""


class ModelPricesConfigurationError(ProviderSetupError, ValueError):
    """Raised when the prices document cannot be used."""


DATE_LENGTH: Final = len("2026-11-01")
"""How long a date is, written as the document writes one."""


def _utc_now() -> datetime:
    """Return the current time in UTC."""

    return datetime.now(tz=UTC)


class DatedModelPricing(ModelPricing):
    """A model's price, in effect from `from` until `until`, each None when it is open."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    starts: datetime | None = Field(default=None, alias="from")
    ends: datetime | None = Field(default=None, alias="until")

    @field_validator("starts", "ends", mode="before")
    @classmethod
    def read_a_date_or_a_time(
        cls,
        value: object,
    ) -> object:
        """Read a date as its midnight in UTC, and refuse a time that says no offset."""

        if not isinstance(value, str):
            return value

        if len(value) == DATE_LENGTH:
            return datetime.combine(date.fromisoformat(value), datetime.min.time(), tzinfo=UTC)

        moment = datetime.fromisoformat(value)

        if moment.tzinfo is None:
            raise ValueError("a time must say its offset, such as 2026-11-01T09:00:00-05:00")

        return moment

    @property
    def pricing(self) -> ModelPricing:
        """Return the price itself, without its dates."""

        return ModelPricing.model_validate(
            self.model_dump(exclude={"starts", "ends"}, by_alias=False)
        )


def _when(
    moment: datetime | None,
) -> str:
    """Return a time as the document's refusals name it."""

    return "the start" if moment is None else moment.isoformat()


def _checked(
    identifier: str,
    prices: tuple[DatedModelPricing, ...],
) -> None:
    """Refuse a model's prices that are empty, out of order, overlapping or ending first.

    Raises:
        ValueError: They are.
    """

    if not prices:
        raise ValueError(f"{identifier}: it has no prices")

    for index, price in enumerate(prices):
        if index and price.starts is None:
            raise ValueError(f"{identifier}: only its first price may name no from")

        if price.starts is not None and price.ends is not None and price.ends <= price.starts:
            raise ValueError(
                f"{identifier}: its price from {_when(price.starts)} ends at "
                f"{_when(price.ends)}, before it begins"
            )

        if not index:
            continue

        before = prices[index - 1]

        assert price.starts is not None

        if before.starts is not None and price.starts <= before.starts:
            raise ValueError(
                f"{identifier}: its price from {_when(price.starts)} comes after its price "
                f"from {_when(before.starts)}; list its prices in the order they took effect"
            )

        if before.ends is not None and before.ends > price.starts:
            raise ValueError(
                f"{identifier}: its price from {_when(price.starts)} begins before its price "
                f"from {_when(before.starts)} ends, at {_when(before.ends)}"
            )


class ModelPrices(BaseModel):
    """The prices document: each model's prices, in the order they took effect."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1, 2] = 1

    models: dict[
        Annotated[str, Field(pattern=IDENTIFIER_PATTERN)], tuple[DatedModelPricing, ...]
    ] = Field(
        default_factory=dict,
    )

    @model_validator(mode="before")
    @classmethod
    def list_each_models_prices(
        cls,
        data: object,
    ) -> object:
        """Read a version 1 model's one price as a list of one, in effect at every time.

        Raises:
            ValueError: A version 1 price names dates, or a version 2 model
                is not a list of prices.
        """

        if not isinstance(data, dict) or not isinstance(data.get("models"), dict):
            return data

        version = data.get("version", 1)
        models: dict[str, object] = {}

        for identifier, given in data["models"].items():
            if version == 1 and isinstance(given, dict):
                if {"from", "until"} & set(given):
                    raise ValueError(
                        f"{identifier}: a version 1 price names no dates; dated prices are "
                        "version 2"
                    )

                models[identifier] = [given]
            elif version == 2 and not isinstance(given, list):
                raise ValueError(f"{identifier}: version 2 lists each model's prices")
            else:
                models[identifier] = given

        return {**data, "models": models}

    @model_validator(mode="after")
    def check_each_models_dates(self) -> "ModelPrices":
        """Refuse a model's prices that overlap, come out of order or end before they begin."""

        for identifier, prices in self.models.items():
            _checked(identifier, prices)

        return self

    def price(
        self,
        identifier: str,
        at: datetime | None = None,
    ) -> ModelPricing | None:
        """Return the price the document gives one model at a time, now when none is given.

        None when the document gives the model no price in effect then.
        """

        moment = _utc_now() if at is None else at
        prices = self.models.get(identifier, ())

        for index, price in enumerate(prices):
            following = prices[index + 1].starts if index + 1 < len(prices) else None
            ends = price.ends if price.ends is not None else following

            if (price.starts is None or price.starts <= moment) and (ends is None or moment < ends):
                return price.pricing

        return None


class PricedModelDirectory:
    """A provider's directory, with the document's price filled in where the provider gives none."""

    def __init__(
        self,
        directory: ProviderModelDirectory,
        prices: ModelPrices,
        *,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._directory = directory
        self._prices = prices
        self._now = now

    @property
    def provider(
        self,
    ) -> str:
        """Return the provider of the directory it fills in."""

        return self._directory.provider

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return the provider's models, each priced by the provider or else by the document."""

        return tuple(self._priced(model) for model in await self._directory.models())

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one of the provider's models, priced as `models` prices it."""

        found = await self._directory.model(identifier)

        return None if found is None else self._priced(found)

    def _priced(
        self,
        model: ProviderModel,
    ) -> ProviderModel:
        """Return the model with the document's price in effect now, if the provider has none."""

        if model.pricing is not None:
            return model

        price = self._prices.price(model.identifier, self._now())

        return (
            model
            if price is None
            else model.model_copy(update={"pricing": price, "priced_by": "document"})
        )


class _NamedTwice(ValueError):
    """Raised when one JSON object names the same key twice."""


def load_model_prices(
    path: Path,
) -> ModelPrices:
    """Read the prices document.

    Raises:
        ModelPricesConfigurationError: The file cannot be read, is not JSON,
            names a key twice in one object, or is not a prices document.
    """

    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise _invalid(path, exc.strerror or str(exc)) from exc

    try:
        document = json.loads(text, object_pairs_hook=_unique)
    except _NamedTwice as exc:
        raise _invalid(path, str(exc)) from exc
    except json.JSONDecodeError as exc:
        raise _invalid(path, f"invalid JSON at line {exc.lineno}") from exc

    try:
        return ModelPrices.model_validate(document)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_input=False)[0]
        location = ".".join(str(part) for part in first["loc"])
        message = str(first["msg"])

        raise _invalid(path, f"{location}: {message}" if location else message) from exc


def _unique(
    pairs: list[tuple[str, Any]],
) -> dict[str, Any]:
    """Build one JSON object, refusing a key it names twice."""

    built: dict[str, Any] = {}

    for key, value in pairs:
        if key in built:
            raise _NamedTwice(f'an object names "{key}" twice')

        built[key] = value

    return built


def _invalid(
    path: Path,
    reason: str,
) -> ModelPricesConfigurationError:
    """Return the error for a document that cannot be used."""

    return ModelPricesConfigurationError(
        f"{MODEL_PRICES_VARIABLE} {path} is not a valid prices document: {reason}."
    )


__all__ = [
    "MODEL_PRICES_VARIABLE",
    "DatedModelPricing",
    "ModelPrices",
    "ModelPricesConfigurationError",
    "PricedModelDirectory",
    "load_model_prices",
]
