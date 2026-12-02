"""Tests that a model's variants are tried and measured apart from it (ADR 0152).

Requirements that name efforts make each eligible model's variants at
those efforts candidates, each a model of its own; a step's metrics say
the effort its model was asked for, so spend, an experiment's steps and a
scorecard's reasons name the variant; and production falls back to an
approved substitute that is a variant as to any other.
"""

import asyncio

import pytest

from azathoth.context import Context
from azathoth.prompting import (
    FixedModelSelection,
    PortfolioModelSelection,
    PromptStrategy,
    PromptStrategySpec,
)
from azathoth.providers import (
    DeterministicLanguageModel,
    LanguageModelRegistry,
    ModelCatalog,
    ModelEffort,
    ModelMetadata,
    ModelQuery,
    ModelRequirements,
)
from azathoth.strategies import StrategyExecutionMetrics, StrategyOutcome
from azathoth.workflows import (
    WorkflowProductionModelSubstitution,
    resolve_production_model_selection,
)
from tests.model_authorization import generate_prompt_candidates
from tests.prompting.test_candidates import create_specification
from tests.workflows import test_production_model_resolution as production
from tests.workflows import test_spend_ledger as spend

THINKER = ModelMetadata(
    provider="provider-a",
    model="thinker",
    display_name="Thinker",
    efforts=frozenset({ModelEffort.LOW, ModelEffort.HIGH}),
)

PLAIN = ModelMetadata(provider="provider-a", model="plain", display_name="Plain")

DEEP = ModelMetadata(
    provider="provider-b",
    model="deep",
    display_name="Deep",
    efforts=frozenset(ModelEffort),
)

CATALOG = ModelCatalog(models=(THINKER, PLAIN, DEEP))


def registry() -> LanguageModelRegistry:
    return LanguageModelRegistry(
        models={
            model.identifier: DeterministicLanguageModel(provider=model.provider, model=model.model)
            for model in CATALOG.models
        }
    )


def asking(*efforts: ModelEffort) -> PromptStrategySpec:
    """Return the candidates' specification, its portfolio selection asking for efforts."""

    return create_specification().model_copy(
        update={
            "model_selection": PortfolioModelSelection(
                requirements=ModelRequirements(efforts=frozenset(efforts))
            )
        }
    )


def bindings(candidates: tuple[object, ...]) -> list[str]:
    identifiers: list[str] = []

    for candidate in candidates:
        assert isinstance(candidate, PromptStrategy)
        assert candidate.model_binding is not None
        identifiers.append(candidate.model_binding.identifier)

    return identifiers


# Asking for efforts


def test_requirements_without_efforts_serialize_as_they_always_did() -> None:
    assert "efforts" not in ModelRequirements().model_dump()
    assert ModelRequirements(efforts=frozenset({ModelEffort.LOW})).model_dump()["efforts"] == {
        ModelEffort.LOW
    }


def test_a_query_naming_efforts_finds_models_that_take_one_of_them() -> None:
    query = ModelQuery(efforts=frozenset({ModelEffort.HIGH, ModelEffort.MEDIUM}))

    assert [model.identifier for model in CATALOG.find(query)] == [
        "provider-a/thinker",
        "provider-b/deep",
    ]
    assert len(CATALOG.find(ModelQuery())) == 3


def test_a_query_naming_efforts_finds_each_models_variants_in_the_efforts_order() -> None:
    query = ModelQuery(efforts=frozenset({ModelEffort.HIGH, ModelEffort.LOW, ModelEffort.MEDIUM}))

    assert [model.identifier for model in query.variants(CATALOG.find(query))] == [
        "provider-a/thinker@low",
        "provider-a/thinker@high",
        "provider-b/deep@low",
        "provider-b/deep@medium",
        "provider-b/deep@high",
    ]
    assert ModelQuery().variants(CATALOG.models) == CATALOG.models


def test_a_portfolio_step_asking_for_efforts_has_a_candidate_for_each_variant() -> None:
    candidates = generate_prompt_candidates(
        asking(ModelEffort.LOW, ModelEffort.MINIMAL), CATALOG, registry()
    )

    assert bindings(candidates) == [
        "provider-a/thinker@low",
        "provider-b/deep@minimal",
        "provider-b/deep@low",
    ]


def test_a_portfolio_step_asking_for_no_effort_has_its_candidates_as_before() -> None:
    plain = create_specification().model_copy(
        update={"model_selection": PortfolioModelSelection(requirements=ModelRequirements())}
    )

    assert bindings(generate_prompt_candidates(plain, CATALOG, registry())) == [
        "provider-a/thinker",
        "provider-a/plain",
        "provider-b/deep",
    ]


# Measured apart


def test_a_variants_metrics_name_its_effort() -> None:
    (candidate,) = generate_prompt_candidates(
        create_specification().model_copy(
            update={
                "model_selection": FixedModelSelection(
                    provider="provider-a", model="thinker", effort=ModelEffort.HIGH
                )
            }
        ),
        CATALOG,
        registry(),
    )
    outcome = asyncio.run(candidate.run(Context()))

    assert outcome.metrics is not None
    assert outcome.metrics.effort is ModelEffort.HIGH
    assert outcome.metrics.model_identifier == "provider-a/thinker@high"
    assert [resource.identifier for resource in outcome.resources] == ["provider-a/thinker@high"]


def test_metrics_without_an_effort_serialize_as_they_always_did() -> None:
    metrics = StrategyExecutionMetrics(provider="provider-a", model="thinker")

    assert "effort" not in metrics.model_dump()
    assert metrics.model_identifier == "provider-a/thinker"
    assert StrategyExecutionMetrics().model_identifier is None
    assert (
        StrategyExecutionMetrics.model_validate_json(
            metrics.model_copy(update={"effort": ModelEffort.LOW}).model_dump_json()
        ).effort
        is ModelEffort.LOW
    )


class CallingAtEffort(spend.Calling):
    """A step that calls one model at an effort."""

    async def run(self, context: Context) -> StrategyOutcome:
        outcome = await super().run(context)

        assert outcome.metrics is not None

        return outcome.model_copy(
            update={"metrics": outcome.metrics.model_copy(update={"effort": ModelEffort.LOW})}
        )


def test_spend_is_entered_against_the_variant_that_ran() -> None:
    (entry,) = spend.ledger([spend.one_run(CallingAtEffort(0.25, model="acme/small"))])
    (plain,) = spend.ledger([spend.one_run(spend.Calling(0.25, model="acme/small"))])

    assert (entry.provider, entry.model) == ("openrouter", "acme/small@low")
    assert (plain.provider, plain.model) == ("openrouter", "acme/small")


# Production


def test_production_falls_back_to_an_approved_substitute_that_is_a_variant() -> None:
    variant = FixedModelSelection(
        provider="test-provider", model="first-substitute", effort=ModelEffort.LOW
    )
    untaken = FixedModelSelection(
        provider="test-provider", model="first-substitute", effort=ModelEffort.HIGH
    )
    state = production.create_production_state(
        substitutions=(
            WorkflowProductionModelSubstitution(
                step_id=production.STEP_ID, substitutes=(untaken, variant)
            ),
        )
    )
    taking_low = ModelMetadata(
        provider="test-provider",
        model="first-substitute",
        display_name="First Substitute",
        efforts=frozenset({ModelEffort.LOW}),
    )

    selection = resolve_production_model_selection(
        state=state,
        step_id=production.STEP_ID,
        catalog=ModelCatalog(models=(taking_low,)),
        registry=production.create_registry(production.FIRST_SUBSTITUTE),
    )

    assert selection == variant
    assert selection.identifier == "test-provider/first-substitute@low"


def test_a_variant_and_its_model_are_two_substitutes() -> None:
    plain = FixedModelSelection(provider="test-provider", model="first-substitute")
    variant = plain.model_copy(update={"effort": ModelEffort.LOW})

    WorkflowProductionModelSubstitution(step_id=production.STEP_ID, substitutes=(plain, variant))

    with pytest.raises(ValueError, match="must be unique"):
        WorkflowProductionModelSubstitution(
            step_id=production.STEP_ID, substitutes=(variant, variant)
        )
