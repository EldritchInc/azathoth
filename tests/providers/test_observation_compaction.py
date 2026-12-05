"""Tests that repeated provider model observations are removed.

Until 1.7.1 a model's fingerprint changed from one process to the next, so a
model observed unchanged was recorded again by every run. Compacting keeps the
first of each run of identical observations of a model, recomputes the stored
fingerprints, and never removes an observation that recorded a change.
"""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from azathoth.providers import (
    InMemoryProviderModelObservationRepository,
    ModelModality,
    ModelPricing,
    ProviderModel,
    ProviderModelObservation,
    ProviderModelObservationRepository,
    SQLiteProviderModelObservationRepository,
)


def observed(
    *,
    model: str = "frontier",
    price: float = 1.0,
    hour: int = 0,
) -> ProviderModelObservation:
    """Return one observation of a model that reads text and images, at a price."""

    return ProviderModelObservation(
        id=uuid4(),
        observed_at=datetime(2026, 12, 1, hour, tzinfo=UTC),
        model=ProviderModel(
            provider="example",
            model=model,
            display_name=model.title(),
            input_modalities=frozenset({ModelModality.TEXT, ModelModality.IMAGE}),
            pricing=ModelPricing(
                input_usd_per_million_tokens=price,
                output_usd_per_million_tokens=price * 4,
            ),
        ),
    )


def save_as_before(
    database: Path,
    observation: ProviderModelObservation,
) -> None:
    """Save an observation as Azathoth 1.7.0 might have: sets unsorted, a stale fingerprint."""

    payload = json.loads(observation.model_dump_json())
    payload["model"]["input_modalities"] = ["text", "image"]

    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            INSERT INTO provider_model_observations (
                observation_id, identifier, provider, model, fingerprint, observed_at, payload
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(observation.id),
                observation.identifier,
                observation.provider,
                observation.model_identifier,
                "stale",
                observation.observed_at.isoformat(),
                json.dumps(payload),
            ),
        )


def stored_fingerprints(
    database: Path,
) -> list[str]:
    """Return every stored fingerprint, in insertion order."""

    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "SELECT fingerprint FROM provider_model_observations ORDER BY sequence"
        ).fetchall()

    return [str(row[0]) for row in rows]


def ids(
    observations: tuple[ProviderModelObservation, ...],
) -> list[UUID]:
    """Return the identifiers of observations, in order."""

    return [observation.id for observation in observations]


def test_repeats_are_removed_and_changes_kept(
    tmp_path: Path,
) -> None:
    database = tmp_path / "observations.db"
    repository = SQLiteProviderModelObservationRepository(database)
    first = observed(hour=1)
    repeat = observed(hour=2)
    cheaper = observed(price=0.5, hour=3)
    cheaper_again = observed(price=0.5, hour=4)
    back = observed(hour=5)
    other = observed(model="other", hour=6)

    for observation in (first, repeat, cheaper, cheaper_again, back, other):
        repository.save(observation)

    assert repository.compact() == 2
    assert ids(repository.observations_for_model(first.identifier)) == [
        first.id,
        cheaper.id,
        back.id,
    ]
    assert ids(repository.observations_for_model(other.identifier)) == [other.id]
    assert repository.compact() == 0


def test_observations_saved_before_1_7_1_are_compared_by_their_facts(
    tmp_path: Path,
) -> None:
    database = tmp_path / "observations.db"
    repository = SQLiteProviderModelObservationRepository(database)
    first = observed(hour=1)

    repository.save(first)
    save_as_before(database, observed(hour=2))
    save_as_before(database, observed(hour=3))
    save_as_before(database, observed(price=2.0, hour=4))

    assert repository.compact() == 2
    assert stored_fingerprints(database) == [
        first.fingerprint,
        observed(price=2.0).fingerprint,
    ]
    assert repository.latest(first.identifier) is not None


def test_an_empty_repository_has_nothing_to_compact(
    tmp_path: Path,
) -> None:
    assert SQLiteProviderModelObservationRepository(tmp_path / "observations.db").compact() == 0


def test_the_in_memory_repository_compacts_alike() -> None:
    repository: ProviderModelObservationRepository = InMemoryProviderModelObservationRepository()
    first = observed(hour=1)
    cheaper = observed(price=0.5, hour=3)

    for observation in (first, observed(hour=2), cheaper, observed(price=0.5, hour=4)):
        repository.save(observation)

    assert repository.compact() == 2
    assert ids(repository.observations()) == [first.id, cheaper.id]
