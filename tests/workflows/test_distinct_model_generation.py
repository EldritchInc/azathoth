"""Tests that a candidate never runs a step on the model of a step it must differ from (ADR 0171).

Each step takes the first model it may use, in the order it would try them,
unless a step it must differ from took that model. A step chosen earlier
gives up its first model when that leaves a later step none, and a
workflow whose steps cannot each have a model of their own is refused,
saying what each could use.
"""

from uuid import UUID

import pytest

from azathoth.prompting import FixedModelSelection, ModelSelection, strategy_model
from azathoth.providers import (
    DeterministicLanguageModel,
    LanguageModelRegistry,
    ModelCatalog,
    ModelMetadata,
    ModelPortfolio,
    ModelPortfolioEntry,
)
from azathoth.workflows import (
    WorkflowCandidate,
    WorkflowGenerationError,
    WorkflowSpecification,
    generate_workflow_candidate,
)
from tests.workflows.test_distinct_models import (
    ANY,
    CHECK,
    DRAFT,
    SECOND_CHECK,
    prompt,
    workflow,
)

MODELS = tuple(
    ModelMetadata(
        provider="example", model=name, display_name=name.title(), context_window_tokens=128_000
    )
    for name in ("alpha", "beta", "gamma")
)
"""Three models, authorized in this order."""

ALPHA, BETA, GAMMA = (model.identifier for model in MODELS)


def fixed(
    identifier: str,
) -> ModelSelection:
    """Return a selection of one exact model."""

    provider, model = identifier.split("/", maxsplit=1)

    return FixedModelSelection(provider=provider, model=model)


def generated(
    specification: WorkflowSpecification,
    models: tuple[ModelMetadata, ...] = MODELS,
) -> WorkflowCandidate:
    """Return the candidate of a workflow where the models given are served and authorized."""

    return generate_workflow_candidate(
        specification,
        ModelCatalog(models=models),
        LanguageModelRegistry(
            models={
                model.identifier: DeterministicLanguageModel(
                    provider=model.provider, model=model.model
                )
                for model in models
            }
        ),
        portfolio=ModelPortfolio(
            entries=tuple(
                ModelPortfolioEntry(provider=model.provider, model=model.model) for model in models
            )
        ),
    )


def models_of(
    candidate: WorkflowCandidate,
) -> dict[UUID, str | None]:
    """Return the model each step of a candidate runs on."""

    return {step.id: strategy_model(step.strategy) for step in candidate.steps}


def test_steps_that_need_not_differ_each_run_on_their_first_model() -> None:
    assert models_of(generated(workflow(prompt(DRAFT, ANY), prompt(CHECK, ANY)))) == {
        DRAFT: ALPHA,
        CHECK: ALPHA,
    }


def test_a_step_takes_the_first_model_no_step_it_must_differ_from_took() -> None:
    assert models_of(
        generated(workflow(prompt(DRAFT, ANY), prompt(CHECK, ANY, distinct_from=(DRAFT,))))
    ) == {DRAFT: ALPHA, CHECK: BETA}


def test_distinctness_holds_whichever_step_names_the_other() -> None:
    assert models_of(
        generated(workflow(prompt(DRAFT, ANY, distinct_from=(CHECK,)), prompt(CHECK, ANY)))
    ) == {DRAFT: ALPHA, CHECK: BETA}


def test_steps_that_must_each_differ_run_on_three_models() -> None:
    assert models_of(
        generated(
            workflow(
                prompt(DRAFT, ANY),
                prompt(CHECK, ANY, distinct_from=(DRAFT,)),
                prompt(SECOND_CHECK, ANY, distinct_from=(DRAFT, CHECK)),
            )
        )
    ) == {DRAFT: ALPHA, CHECK: BETA, SECOND_CHECK: GAMMA}


def test_a_step_chosen_earlier_gives_up_its_first_model_when_a_later_one_has_no_other() -> None:
    assert models_of(
        generated(workflow(prompt(DRAFT, ANY), prompt(CHECK, fixed(ALPHA), distinct_from=(DRAFT,))))
    ) == {DRAFT: BETA, CHECK: ALPHA}


def test_a_step_that_must_not_differ_keeps_its_first_model_beside_ones_that_must() -> None:
    assert models_of(
        generated(
            workflow(
                prompt(DRAFT, ANY),
                prompt(CHECK, ANY, distinct_from=(DRAFT,)),
                prompt(SECOND_CHECK, ANY),
            )
        )
    ) == {DRAFT: ALPHA, CHECK: BETA, SECOND_CHECK: ALPHA}


def test_steps_that_cannot_each_have_a_model_of_their_own_are_refused_saying_why() -> None:
    with pytest.raises(WorkflowGenerationError) as raised:
        generated(
            workflow(prompt(DRAFT, fixed(ALPHA)), prompt(CHECK, ANY, distinct_from=(DRAFT,))),
            MODELS[:1],
        )

    assert str(raised.value) == (
        "No models could be chosen so that each workflow step runs on a model other than the "
        f"steps it must differ from: step {DRAFT} may use {ALPHA}; step {CHECK} may use {ALPHA}."
    )


def test_a_step_says_which_models_it_passed_over_and_a_step_taking_its_first_says_none() -> None:
    candidate = generated(
        workflow(
            prompt(DRAFT, ANY),
            prompt(CHECK, ANY, distinct_from=(DRAFT,)),
            prompt(SECOND_CHECK, ANY, distinct_from=(DRAFT, CHECK)),
        )
    )

    assert {step.id: step.passed_over for step in candidate.steps} == {
        DRAFT: (),
        CHECK: (ALPHA,),
        SECOND_CHECK: (ALPHA, BETA),
    }


def test_a_step_that_gave_up_its_first_model_says_it_passed_it_over() -> None:
    candidate = generated(
        workflow(prompt(DRAFT, ANY), prompt(CHECK, fixed(ALPHA), distinct_from=(DRAFT,)))
    )

    assert {step.id: step.passed_over for step in candidate.steps} == {DRAFT: (ALPHA,), CHECK: ()}
