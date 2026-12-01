"""Tests that a model declared free at the margin is a cheaper model (ADR 0145)."""

from azathoth.providers import (
    FREE_AT_THE_MARGIN,
    DeterministicLanguageModel,
    LanguageModelRegistry,
    ModelCapability,
    ModelCatalog,
    ModelMetadata,
    ModelPricing,
)
from tests.model_authorization import generate_model_substitutions, generate_workflow_candidate
from tests.optimization.test_model_substitution import create_workflow, model_identifier

PAID = "test/example/paid"
FREE = "test/example/free"
ALSO_FREE = "test/example/also-free"
UNPRICED = "test/example/unpriced"


def model(
    name: str,
    pricing: ModelPricing | None,
) -> ModelMetadata:
    """Return a model that meets the workflow's requirements, at a price."""

    return ModelMetadata(
        provider="test",
        model=name,
        display_name=name,
        capabilities=frozenset({ModelCapability.STRUCTURED_OUTPUT}),
        context_window_tokens=32_768,
        pricing=pricing,
    )


CATALOG = ModelCatalog(
    models=(
        model(
            "example/paid",
            ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0),
        ),
        model("example/free", FREE_AT_THE_MARGIN),
        model("example/also-free", FREE_AT_THE_MARGIN),
        model("example/unpriced", None),
    )
)

REGISTRY = LanguageModelRegistry(
    models={
        identifier: DeterministicLanguageModel(
            provider="test",
            model=identifier.removeprefix("test/"),
            response_text="success",
        )
        for identifier in (PAID, FREE, ALSO_FREE, UNPRICED)
    }
)


def substitutions_for(
    bound: str,
) -> tuple[str, ...]:
    """Return the models a candidate bound to one model may be substituted with."""

    workflow = create_workflow()
    current = CATALOG.get(bound)

    assert current is not None

    candidate = generate_workflow_candidate(
        specification=workflow,
        catalog=ModelCatalog(models=(current,)),
        registry=REGISTRY,
    )

    return tuple(
        model_identifier(substitution)
        for substitution in generate_model_substitutions(
            specification=workflow,
            candidate=candidate,
            catalog=CATALOG,
            registry=REGISTRY,
        )
    )


def test_a_free_model_is_strictly_cheaper_than_a_paid_one() -> None:
    assert substitutions_for(PAID) == (FREE, ALSO_FREE)


def test_a_free_model_is_not_cheaper_than_another_free_model() -> None:
    assert substitutions_for(FREE) == ()


def test_an_unpriced_model_is_never_a_cheaper_model_and_has_none() -> None:
    assert UNPRICED not in substitutions_for(PAID)
    assert substitutions_for(UNPRICED) == ()
