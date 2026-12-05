"""Tests that a set Azathoth serializes reads the same in every process.

Python orders a set of strings by their hashes, and seeds those hashes anew in
every process. A set serialized as it iterates therefore reads differently from
one process to the next, and so does every fingerprint and digest made from it:
a model observed unchanged was recorded again by every run. Every set a model
of Azathoth's serializes is written sorted.
"""

import json
import os
import subprocess
import sys
from typing import get_origin

import pytest
from pydantic import BaseModel, PlainSerializer

import azathoth.api  # noqa: F401  (imports every model the service API serves)
from azathoth.providers import (
    ModelCapability,
    ModelEffort,
    ModelMetadata,
    ModelModality,
    ProviderModel,
)
from azathoth.providers.requirements import ModelRequirements

MODALITIES = frozenset({ModelModality.TEXT, ModelModality.IMAGE, ModelModality.FILE})

CAPABILITIES = frozenset(
    {ModelCapability.VISION, ModelCapability.TOOL_USE, ModelCapability.STRUCTURED_OUTPUT}
)

EFFORTS = frozenset({ModelEffort.HIGH, ModelEffort.LOW, ModelEffort.MEDIUM})

SERIALIZED = """
import json

from azathoth.providers import (
    ModelCapability,
    ModelEffort,
    ModelMetadata,
    ModelModality,
    ProviderModel,
)
from azathoth.providers.local_models import LocalModel
from azathoth.providers.query import ModelQuery
from azathoth.providers.requirements import ModelRequirements

modalities = frozenset({ModelModality.TEXT, ModelModality.IMAGE, ModelModality.FILE})
capabilities = frozenset(
    {ModelCapability.VISION, ModelCapability.TOOL_USE, ModelCapability.STRUCTURED_OUTPUT}
)
efforts = frozenset({ModelEffort.HIGH, ModelEffort.LOW, ModelEffort.MEDIUM})
sets = {
    "input_modalities": modalities,
    "capabilities": capabilities,
    "efforts": efforts,
}
provider_model = ProviderModel(provider="p", model="m", display_name="M", **sets)
print(
    json.dumps(
        [
            provider_model.fingerprint,
            ModelMetadata(provider="p", model="m", display_name="M", **sets).model_dump_json(),
            ModelRequirements(
                required_capabilities=capabilities,
                required_input_modalities=modalities,
                efforts=efforts,
            ).model_dump_json(),
            ModelQuery(
                providers=frozenset({"alpha", "beta", "gamma", "delta"}),
                required_capabilities=capabilities,
                required_input_modalities=modalities,
                efforts=efforts,
            ).model_dump_json(),
            LocalModel(**sets).model_dump_json(),
        ]
    )
)
"""
"""A script that prints every fingerprint and dump a process makes of models with sets."""


def serialized_with_seed(
    seed: int,
) -> list[str]:
    """Return what one Python process, seeded as given, serializes."""

    environment = dict(os.environ)
    environment["PYTHONHASHSEED"] = str(seed)
    environment["PYTHONPATH"] = os.pathsep.join(path for path in sys.path if path)

    completed = subprocess.run(
        [sys.executable, "-c", SERIALIZED],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )

    serialized: list[str] = json.loads(completed.stdout)

    return serialized


def test_every_process_serializes_the_same_sets_alike() -> None:
    seen = {tuple(serialized_with_seed(seed)) for seed in range(6)}

    assert len(seen) == 1


def test_a_set_is_written_sorted() -> None:
    model = ProviderModel(
        provider="p",
        model="m",
        display_name="M",
        input_modalities=MODALITIES,
        capabilities=CAPABILITIES,
        efforts=EFFORTS,
    )

    written = json.loads(model.model_dump_json())

    assert written["input_modalities"] == ["file", "image", "text"]
    assert written["capabilities"] == ["structured_output", "tool_use", "vision"]
    assert written["efforts"] == ["high", "low", "medium"]
    assert ProviderModel.model_validate_json(model.model_dump_json()) == model


def test_a_set_keeps_being_a_set_in_python() -> None:
    requirements = ModelRequirements(efforts=EFFORTS)

    assert requirements.model_dump()["efforts"] == EFFORTS
    assert json.loads(requirements.model_dump_json())["efforts"] == ["high", "low", "medium"]


def test_a_metadata_fingerprint_does_not_depend_on_the_order_sets_were_built_in() -> None:
    forwards = ModelMetadata(
        provider="p",
        model="m",
        display_name="M",
        input_modalities=frozenset([ModelModality.TEXT, ModelModality.IMAGE]),
    )
    backwards = ModelMetadata(
        provider="p",
        model="m",
        display_name="M",
        input_modalities=frozenset([ModelModality.IMAGE, ModelModality.TEXT]),
    )

    assert forwards.model_dump_json() == backwards.model_dump_json()


def models_with_sets() -> list[type[BaseModel]]:
    """Return every model of Azathoth's with a field that holds a set."""

    found: list[type[BaseModel]] = []
    pending: list[type[BaseModel]] = list(BaseModel.__subclasses__())

    while pending:
        model = pending.pop()
        pending.extend(model.__subclasses__())

        if not model.__module__.startswith("azathoth."):
            continue

        if any(
            get_origin(field.annotation) is frozenset or field.annotation is frozenset
            for field in model.model_fields.values()
        ):
            found.append(model)

    return sorted(set(found), key=lambda model: f"{model.__module__}.{model.__qualname__}")


def test_the_models_with_sets_include_those_models_are_observed_and_matched_by() -> None:
    names = {model.__name__ for model in models_with_sets()}

    assert {"ProviderModel", "ModelMetadata", "ModelRequirements", "ModelQuery"} <= names


@pytest.mark.parametrize(
    "model",
    models_with_sets(),
    ids=lambda model: f"{model.__module__}.{model.__qualname__}",
)
def test_every_set_a_model_holds_is_written_sorted(
    model: type[BaseModel],
) -> None:
    for name, field in model.model_fields.items():
        if get_origin(field.annotation) is not frozenset and field.annotation is not frozenset:
            continue

        assert any(isinstance(entry, PlainSerializer) for entry in field.metadata), (
            f"{model.__qualname__}.{name} is a set written as it iterates; "
            "declare it as SortedFrozenSet."
        )
