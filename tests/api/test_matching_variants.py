"""Contract tests that matching names the variants a step asking for efforts runs on (ADR 0156).

A step whose needs ask for efforts runs on each matching model's variants
at the efforts asked that it takes, in the order of the efforts, and never
on a model that takes none of them (ADR 0152). `models.matching` names
exactly those, as candidate generation finds them, each with its effort.
A step that asks for none matches models as before.
"""

from collections.abc import Iterator

import pytest
from pydantic import JsonValue

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import (
    ModelEffort,
    ModelPricing,
    ModelQuery,
    ProviderModel,
    model_metadata_from_provider_model,
)
from azathoth.providers.requirements import ModelRequirements
from azathoth.sensitivity import PRIVATE_DATA_POLICY
from tests.api.test_models import ALPHA, StaticDirectory, parses

THINKING = ProviderModel(
    provider="provider-a",
    model="example/thinking",
    display_name="Thinking",
    pricing=ModelPricing(input_usd_per_million_tokens=2.0, output_usd_per_million_tokens=8.0),
    efforts=frozenset({ModelEffort.HIGH, ModelEffort.LOW}),
)
"""A model that takes a low and a high effort."""

STEADY = ProviderModel(
    provider="provider-b",
    model="example/steady",
    display_name="Steady",
    efforts=frozenset({ModelEffort.MEDIUM}),
)
"""A model that takes a medium effort only."""


@pytest.fixture
def thinking(
    location: str,
) -> Iterator[api.Azathoth]:
    """Return an instance serving Alpha, Thinking and Steady, all in its portfolio."""

    with api.Azathoth(
        open_repositories(location),
        directories=(
            StaticDirectory("provider-a", (ALPHA, THINKING)),
            StaticDirectory("provider-b", (STEADY,)),
        ),
    ) as instance:
        for model in (THINKING, ALPHA, STEADY):
            instance.portfolio.add(model.identifier)

        yield instance


def identifiers(
    matched: tuple[api.ModelSummary, ...],
) -> tuple[str, ...]:
    """Return what each match is called."""

    return tuple(model.identifier for model in matched)


def test_a_step_asking_for_efforts_matches_each_variant_it_would_run_on(
    thinking: api.Azathoth,
) -> None:
    matched = thinking.models.matching({"efforts": ["high", "medium", "low"]})

    assert identifiers(matched) == (
        "provider-a/example/thinking@low",
        "provider-a/example/thinking@high",
        "provider-b/example/steady@medium",
    )
    assert [model.effort for model in matched] == ["low", "high", "medium"]
    assert all(model.authorized for model in matched)


def test_a_variant_is_its_model_at_an_effort(
    thinking: api.Azathoth,
) -> None:
    (low,) = thinking.models.matching({"efforts": ["low"]})
    model = thinking.models.get(THINKING.identifier)

    assert low == model.model_copy(
        update={"identifier": "provider-a/example/thinking@low", "effort": "low"}
    )
    assert low.model == "example/thinking"
    assert low.efforts == ("low", "high")
    assert low.command == "azathoth model show provider-a/example/thinking"
    assert parses(low.command)


def test_a_model_that_takes_none_of_the_efforts_asked_never_matches(
    thinking: api.Azathoth,
) -> None:
    assert identifiers(thinking.models.matching({"efforts": ["minimal"]})) == ()
    assert identifiers(thinking.models.matching({"efforts": ["medium"]})) == (
        "provider-b/example/steady@medium",
    )


def test_a_step_asking_for_no_effort_matches_models_as_before(
    thinking: api.Azathoth,
) -> None:
    matched = thinking.models.matching({})

    assert identifiers(matched) == (THINKING.identifier, ALPHA.identifier, STEADY.identifier)
    assert [model.effort for model in matched] == [None, None, None]
    assert matched[0].efforts == ("low", "high")


def test_the_catalog_scope_matches_variants_marked_by_authorization(
    location: str,
) -> None:
    with api.Azathoth(
        open_repositories(location),
        directories=(StaticDirectory("provider-a", (ALPHA, THINKING)),),
    ) as instance:
        matched = instance.models.matching({"efforts": ["high"]}, scope="catalog")

        assert identifiers(matched) == ("provider-a/example/thinking@high",)
        assert not matched[0].authorized

        instance.portfolio.add(THINKING.identifier)

        assert instance.models.matching({"efforts": ["high"]}, scope="catalog")[0].authorized


def test_restricted_input_matches_only_the_variants_of_private_models(
    thinking: api.Azathoth,
) -> None:
    thinking.portfolio.remove(STEADY.identifier)
    thinking.portfolio.add(STEADY.identifier, data_policy=PRIVATE_DATA_POLICY)

    matched = thinking.models.matching(
        {"efforts": ["low", "medium"]}, sensitivity=api.Sensitivity.RESTRICTED
    )

    assert identifiers(matched) == ("provider-b/example/steady@medium",)


@pytest.mark.parametrize(
    "requirements",
    [
        {"efforts": ["low", "high"]},
        {"efforts": ["medium"], "require_known_pricing": False},
        {"efforts": ["high"], "require_known_pricing": True},
        {},
    ],
)
def test_matching_finds_what_candidate_generation_runs_on(
    thinking: api.Azathoth,
    requirements: dict[str, JsonValue],
) -> None:
    query = ModelQuery.from_requirements(ModelRequirements.model_validate(requirements))
    portfolio = {entry.identifier for entry in thinking.portfolio.list()}
    served = tuple(
        model_metadata_from_provider_model(model)
        for model in (THINKING, ALPHA, STEADY)
        if model.identifier in portfolio
    )
    found = tuple(model for model in served if query.matches(model))

    assert identifiers(thinking.models.matching(requirements)) == tuple(
        model.identifier for model in query.variants(found)
    )
