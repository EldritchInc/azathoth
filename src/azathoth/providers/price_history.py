"""What a model cost at a time: the provider's own price, else the prices document's (1.8).

A model's price at a time is the provider's own, as Azathoth last observed
it by then: every change to what a provider lists is kept as an
observation (ADR 0146). Where the provider gave no price then, or no
observation was made by then, it is the prices document's price in effect
then. With neither it is unknown, never free.

A price the document filled into a listing is marked `priced_by:
"document"`, so an observation of it is never taken for the provider's.
An observation made before 1.8 says neither; it is the document's when its
price is the one the document gave when it was made.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from azathoth.providers.model_prices import ModelPrices
from azathoth.providers.models import ModelPricing, split_effort
from azathoth.providers.provider_models import ProviderModelObservation
from azathoth.providers.provider_observation_repository import (
    ProviderModelObservationRepository,
)

PriceSource = Literal["provider", "document"]
"""Who said what a model cost: its provider, or the prices document."""


class PriceInEffect(BaseModel):
    """A model's price at a time, and who said it."""

    model_config = ConfigDict(frozen=True)

    pricing: ModelPricing
    source: PriceSource


class PriceHistory:
    """What each model cost at any time, from its observations and the prices document."""

    def __init__(
        self,
        *,
        observations: ProviderModelObservationRepository,
        prices: ModelPrices | None = None,
    ) -> None:
        self._observations = observations
        self._prices = prices
        self._read: dict[str, tuple[ProviderModelObservation, ...]] = {}

    def price_at(
        self,
        identifier: str,
        at: datetime,
    ) -> PriceInEffect | None:
        """Return a model's price at a time, or None when nothing priced it then.

        A variant, `provider/model@effort`, costs what its model costs.
        """

        model = split_effort(identifier)[0]
        latest = self._last_observed(model, at)

        if (
            latest is not None
            and latest.model.pricing is not None
            and not self._filled_in(model, latest)
        ):
            return PriceInEffect(pricing=latest.model.pricing, source="provider")

        documented = None if self._prices is None else self._prices.price(model, at)

        return None if documented is None else PriceInEffect(pricing=documented, source="document")

    def _last_observed(
        self,
        model: str,
        at: datetime,
    ) -> ProviderModelObservation | None:
        """Return the last observation of a model made by a time, reading them once."""

        if model not in self._read:
            self._read[model] = tuple(
                sorted(
                    self._observations.observations_for_model(model),
                    key=lambda observation: observation.observed_at,
                )
            )

        made = [observation for observation in self._read[model] if observation.observed_at <= at]

        return made[-1] if made else None

    def _filled_in(
        self,
        model: str,
        observation: ProviderModelObservation,
    ) -> bool:
        """Return whether an observation's price is the prices document's, not the provider's."""

        if observation.model.priced_by == "document":
            return True

        return (
            self._prices is not None
            and observation.model.pricing is not None
            and self._prices.price(model, observation.observed_at) == observation.model.pricing
        )


__all__ = [
    "PriceHistory",
    "PriceInEffect",
    "PriceSource",
]
