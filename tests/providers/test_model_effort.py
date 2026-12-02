"""Tests for effort as a variant of a model (ADR 0152).

A model can be asked for an effort its provider lets it be asked for, and
each effort is a variant of it, named `provider/model@low`: the catalog
returns it, the registry runs it, the portfolio authorizes it with its
model, and a fixed selection names it and is promoted naming it. Nothing
that names no effort changes, not even its digest.
"""

import asyncio

import pytest
from pydantic import ValidationError

from azathoth.context import Context
from azathoth.prompting import (
    FixedModelSelection,
    ModelBinding,
    ModelBindingMismatchError,
    PromptStrategy,
    PromptStrategySpec,
)
from azathoth.providers import (
    DeterministicDecisionModel,
    DeterministicLanguageModel,
    EffortLanguageModel,
    LanguageModelRegistry,
    ModelCatalog,
    ModelEffort,
    ModelMetadata,
    ModelPortfolio,
    ModelPortfolioEntry,
    ModelResponse,
    Prompt,
    ProviderModel,
    model_metadata_from_provider_model,
    split_effort,
    with_effort,
)
from azathoth.tools import ToolCatalogLoader, ToolImplementationResolver, ToolResolver
from azathoth.workflows import (
    InMemoryWorkflowProductionRevisionRepository,
    InMemoryWorkflowProductionStateRepository,
    promote_workflow_candidate,
)
from tests.model_authorization import generate_prompt_candidates, generate_workflow_candidate
from tests.prompting.test_candidates import create_specification
from tests.workflows.test_promotion import create_tool_repository, create_workflow, require_prompt

THINKER = ModelMetadata(
    provider="provider-a",
    model="thinker",
    display_name="Thinker",
    efforts=frozenset({ModelEffort.LOW, ModelEffort.HIGH}),
)
"""A model that can be asked for low or high effort."""

PLAIN = ModelMetadata(provider="provider-a", model="plain", display_name="Plain")
"""A model that takes no effort."""

VERSIONED = ModelMetadata(provider="provider-b", model="model@20240620", display_name="Dated")
"""A model whose own name has an `@` in it."""


class PlainLanguageModel:
    """A language model that cannot be asked for an effort."""

    async def complete(self, prompt: Prompt) -> ModelResponse:
        return ModelResponse(
            text="plain",
            provider="provider-a",
            model="plain",
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            latency_ms=0,
            estimated_cost_usd=0.0,
        )


class EchoingLanguageModel:
    """A language model that answers with the effort it was asked for."""

    def __init__(self, effort: ModelEffort | None = None) -> None:
        self._effort = effort

    def at_effort(self, effort: ModelEffort) -> "EchoingLanguageModel":
        return EchoingLanguageModel(effort)

    async def complete(self, prompt: Prompt) -> ModelResponse:
        return ModelResponse(
            text=f"asked for {self._effort}",
            provider="provider-a",
            model="thinker",
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            latency_ms=0,
            estimated_cost_usd=0.0,
        )


# Naming a variant


def test_an_identifier_names_its_model_and_the_effort_of_its_variant() -> None:
    assert split_effort("provider-a/thinker@low") == ("provider-a/thinker", ModelEffort.LOW)
    assert split_effort("openrouter/anthropic/claude@high") == (
        "openrouter/anthropic/claude",
        ModelEffort.HIGH,
    )
    assert split_effort("provider-a/thinker") == ("provider-a/thinker", None)


def test_a_suffix_that_is_no_effort_is_part_of_the_models_own_name() -> None:
    assert split_effort("provider-b/model@20240620") == ("provider-b/model@20240620", None)
    assert split_effort("provider-a/thinker@LOW") == ("provider-a/thinker@LOW", None)
    assert split_effort("@low") == ("@low", None)


def test_a_variants_identifier_is_its_models_and_its_effort() -> None:
    assert with_effort("provider-a/thinker", ModelEffort.MINIMAL) == "provider-a/thinker@minimal"
    assert with_effort("provider-a/thinker", None) == "provider-a/thinker"
    assert [effort.value for effort in ModelEffort] == ["minimal", "low", "medium", "high"]


# A model's efforts, and its variants


def test_a_variant_is_named_for_its_effort_and_known_by_its_model() -> None:
    variant = THINKER.at_effort(ModelEffort.LOW)

    assert variant.identifier == "provider-a/thinker@low"
    assert variant.base_identifier == "provider-a/thinker"
    assert variant.effort is ModelEffort.LOW
    assert variant.efforts == THINKER.efforts
    assert THINKER.identifier == THINKER.base_identifier == "provider-a/thinker"


def test_a_model_is_never_at_an_effort_it_does_not_take() -> None:
    with pytest.raises(ValidationError, match="takes no medium effort"):
        THINKER.at_effort(ModelEffort.MEDIUM)

    with pytest.raises(ValidationError, match="takes no low effort"):
        PLAIN.at_effort(ModelEffort.LOW)


def test_a_model_that_takes_no_effort_serializes_as_models_always_did() -> None:
    assert set(PLAIN.model_dump()) == {
        "provider",
        "model",
        "display_name",
        "input_modalities",
        "output_modalities",
        "capabilities",
        "context_window_tokens",
        "maximum_output_tokens",
        "pricing",
    }
    assert "effort" not in THINKER.model_dump()
    assert ModelMetadata.model_validate_json(THINKER.model_dump_json()) == THINKER
    assert THINKER.at_effort(ModelEffort.HIGH).model_dump()["effort"] == "high"


def test_a_provider_models_efforts_reach_its_metadata_and_leave_its_fingerprint_alone() -> None:
    reported = ProviderModel(provider="provider-a", model="plain", display_name="Plain")
    thinking = reported.model_copy(update={"efforts": frozenset({ModelEffort.HIGH})})

    assert "efforts" not in reported.model_dump()
    assert reported.fingerprint == ProviderModel.model_validate(reported.model_dump()).fingerprint
    assert thinking.fingerprint != reported.fingerprint
    assert model_metadata_from_provider_model(thinking).efforts == frozenset({ModelEffort.HIGH})


# The catalog, the registry and the portfolio


def test_the_catalog_returns_a_variant_at_an_effort_its_model_takes() -> None:
    catalog = ModelCatalog(models=(THINKER, PLAIN, VERSIONED))

    assert catalog.get("provider-a/thinker@high") == THINKER.at_effort(ModelEffort.HIGH)
    assert catalog.get("provider-a/thinker") == THINKER
    assert catalog.get("provider-b/model@20240620") == VERSIONED


def test_the_catalog_returns_no_variant_at_an_effort_its_model_does_not_take() -> None:
    catalog = ModelCatalog(models=(THINKER, PLAIN))

    assert catalog.get("provider-a/thinker@medium") is None
    assert catalog.get("provider-a/plain@low") is None
    assert catalog.get("provider-a/missing@low") is None


def test_the_catalog_lists_models_not_their_variants() -> None:
    catalog = ModelCatalog(models=(THINKER, PLAIN))

    assert [model.identifier for model in catalog.models] == [
        "provider-a/thinker",
        "provider-a/plain",
    ]


def test_the_registry_runs_a_variant_as_its_model_asked_for_its_effort() -> None:
    thinker = DeterministicLanguageModel(provider="provider-a", model="thinker")
    registry = LanguageModelRegistry(
        models={"provider-a/thinker": thinker, "provider-a/plain": PlainLanguageModel()},
        decision_models={"provider-a/decider": DeterministicDecisionModel()},
    )
    variant = registry.get("provider-a/thinker@low")

    assert isinstance(thinker, EffortLanguageModel)
    assert isinstance(variant, DeterministicLanguageModel)
    assert variant.effort is ModelEffort.LOW
    assert thinker.effort is None
    assert registry.get("provider-a/thinker") is thinker
    assert registry.identifiers == ("provider-a/thinker", "provider-a/plain")


def test_the_registry_runs_no_variant_of_a_model_that_cannot_be_asked_for_effort() -> None:
    registry = LanguageModelRegistry(
        models={"provider-a/plain": PlainLanguageModel()},
        decision_models={"provider-a/decider": DeterministicDecisionModel()},
    )

    assert not isinstance(PlainLanguageModel(), EffortLanguageModel)
    assert registry.get("provider-a/plain@low") is None
    assert registry.get("provider-a/missing@low") is None
    assert registry.get_decision("provider-a/decider@low") is None


def test_authorizing_a_model_authorizes_every_effort_it_takes() -> None:
    entry = ModelPortfolioEntry(provider="provider-a", model="thinker")
    portfolio = ModelPortfolio(entries=(entry,))

    assert portfolio.get("provider-a/thinker@low") == entry
    assert portfolio.get("provider-a/thinker") == entry
    assert portfolio.get("provider-a/plain@low") is None


# Fixed selections


def test_a_fixed_selection_names_a_variant_by_its_effort() -> None:
    selection = FixedModelSelection.model_validate(
        {"provider": "provider-a", "model": "thinker", "effort": "low"}
    )

    assert selection.effort is ModelEffort.LOW
    assert selection.identifier == "provider-a/thinker@low"
    assert selection.model_dump() == {"provider": "provider-a", "model": "thinker", "effort": "low"}


def test_a_fixed_selection_without_an_effort_serializes_as_it_always_did() -> None:
    selection = FixedModelSelection(provider="provider-a", model="thinker")

    assert selection.model_dump() == {"provider": "provider-a", "model": "thinker"}
    assert selection.model_dump_json() == '{"provider":"provider-a","model":"thinker"}'


def test_a_fixed_selection_refuses_an_effort_that_is_not_one() -> None:
    with pytest.raises(ValidationError):
        FixedModelSelection.model_validate(
            {"provider": "provider-a", "model": "thinker", "effort": "extreme"}
        )


def test_a_fixed_selection_is_read_from_an_identifier() -> None:
    assert FixedModelSelection.from_identifier("provider-a/thinker@high") == FixedModelSelection(
        provider="provider-a", model="thinker", effort=ModelEffort.HIGH
    )
    assert FixedModelSelection.from_identifier(
        "openrouter/anthropic/claude"
    ) == FixedModelSelection(provider="openrouter", model="anthropic/claude")
    assert FixedModelSelection.from_identifier("provider-b/model@20240620").model == (
        "model@20240620"
    )

    with pytest.raises(ValueError, match="must name a provider and a model"):
        FixedModelSelection.from_identifier("thinker@low")


# Candidates and promotion


def fixed_at(effort: ModelEffort | None) -> PromptStrategySpec:
    """Return the candidates' specification, fixed on the thinker at an effort."""

    return create_specification().model_copy(
        update={
            "model_selection": FixedModelSelection(
                provider="provider-a", model="thinker", effort=effort
            ),
        }
    )


def thinking_registry() -> LanguageModelRegistry:
    return LanguageModelRegistry(models={"provider-a/thinker": EchoingLanguageModel()})


def test_a_step_fixed_on_a_variant_runs_its_model_at_that_effort() -> None:
    (candidate,) = generate_prompt_candidates(
        fixed_at(ModelEffort.HIGH), ModelCatalog(models=(THINKER,)), thinking_registry()
    )

    assert isinstance(candidate, PromptStrategy)
    assert candidate.model_binding is not None
    assert candidate.model_binding.identifier == "provider-a/thinker@high"
    assert "provider-a/thinker@high" in candidate.metadata.name
    assert asyncio.run(candidate.run(Context())).output == "asked for high"


def test_a_step_fixed_on_an_effort_its_model_does_not_take_has_no_candidate() -> None:
    catalog = ModelCatalog(models=(THINKER,))

    assert (
        generate_prompt_candidates(fixed_at(ModelEffort.MEDIUM), catalog, thinking_registry()) == ()
    )


def test_a_variants_answer_is_its_models_and_no_other_models() -> None:
    binding = ModelBinding(identifier="provider-a/thinker@high")
    answer = ModelResponse(
        text="x",
        provider="provider-a",
        model="thinker",
        prompt_tokens=1,
        completion_tokens=1,
        total_tokens=2,
        latency_ms=0,
        estimated_cost_usd=0.0,
    )

    binding.validate_response(answer)

    with pytest.raises(ModelBindingMismatchError):
        binding.validate_response(answer.model_copy(update={"model": "plain"}))


def test_a_deterministic_variant_answers_as_its_model_does() -> None:
    registry = LanguageModelRegistry(
        models={"provider-a/thinker": DeterministicLanguageModel(provider="provider-a")}
    )
    model = registry.get("provider-a/thinker@low")

    assert model is not None

    response = asyncio.run(model.complete(Prompt(text="Think.")))

    assert response.text == "deterministic response"


def test_promotion_pins_the_variant_a_candidate_ran() -> None:
    specification = create_workflow()
    step = specification.steps[0]
    prompt = require_prompt(specification).model_copy(
        update={
            "model_selection": FixedModelSelection(
                provider="test", model="promoted-model", effort=ModelEffort.LOW
            ),
        }
    )
    fixed = specification.model_copy(
        update={
            "steps": (
                step.model_copy(update={"specification": prompt}),
                *specification.steps[1:],
            )
        }
    )
    loader = ToolCatalogLoader(create_tool_repository())
    candidate = generate_workflow_candidate(
        specification=fixed,
        catalog=ModelCatalog(
            models=(
                ModelMetadata(
                    provider="test",
                    model="promoted-model",
                    display_name="Promoted Model",
                    efforts=frozenset({ModelEffort.LOW}),
                ),
            )
        ),
        registry=LanguageModelRegistry(
            models={"test/promoted-model": DeterministicLanguageModel(response_text="success")}
        ),
        tool_resolver=ToolResolver(loader.load_catalog()),
        tool_implementation_resolver=ToolImplementationResolver(
            loader.load_implementation_catalog()
        ),
    )
    revision = promote_workflow_candidate(
        specification=fixed,
        candidate=candidate,
        repository=InMemoryWorkflowProductionStateRepository(),
        revision_repository=InMemoryWorkflowProductionRevisionRepository(),
    )
    promoted = require_prompt(revision.state.specification).model_selection

    assert isinstance(promoted, FixedModelSelection)
    assert promoted.identifier == "test/promoted-model@low"
    assert promoted.effort is ModelEffort.LOW
