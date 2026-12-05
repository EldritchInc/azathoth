"""Persistence contracts for provider model observations."""

from typing import Protocol
from uuid import UUID

from azathoth.providers.provider_models import (
    ProviderModelObservation,
)


class ProviderModelObservationRepository(Protocol):
    """Persist and retrieve immutable provider model observations."""

    def save(
        self,
        observation: ProviderModelObservation,
    ) -> None:
        """Persist one provider model observation."""

        ...

    def get(
        self,
        observation_id: UUID,
    ) -> ProviderModelObservation | None:
        """Return one provider model observation by identifier."""

        ...

    def observations(
        self,
    ) -> tuple[ProviderModelObservation, ...]:
        """Return all observations in insertion order."""

        ...

    def observations_for_model(
        self,
        identifier: str,
    ) -> tuple[ProviderModelObservation, ...]:
        """Return observations for one provider-qualified model."""

        ...

    def latest(
        self,
        identifier: str,
    ) -> ProviderModelObservation | None:
        """Return the latest persisted observation for one model."""

        ...

    def compact(
        self,
    ) -> int:
        """Remove each observation that repeats the one before it for its model.

        Until 1.7.1 a model's fingerprint changed from one process to the
        next, so a model observed unchanged was recorded again by every run.
        The first of each run of identical observations is kept, and an
        observation that recorded a change is never removed.

        Returns:
            How many observations were removed.
        """

        ...
