"""Tests that production never runs a step on the model of a step it must differ from (ADR 0171).

Each step runs on its first executable approved model, the primary and then
its substitutes, unless a step it must differ from took that model. A step
chosen earlier takes its next approved model when its first leaves a later
step none, and an invocation whose steps cannot each have an approved model
of their own fails with `no_distinct_model`. Two steps that must differ are
never promoted on the same model: the promoted workflow is refused.
"""

import asyncio
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.cli.rendering.production import render_workflow_production
from azathoth.context import Context
from azathoth.prompting import FixedModelSelection, PromptStrategySpec
from azathoth.workflows import (
    InMemoryProductionInvocationRepository,
    InMemoryProductionInvocationRunRepository,
    InMemoryWorkflowRunRepository,
    ProductionDistinctModelUnavailableError,
    ProductionInvocation,
    ProductionInvocationErrorCode,
    ProductionInvocationFailure,
    WorkflowProductionModelSubstitution,
    WorkflowProductionState,
    WorkflowRunner,
    complete_production_invocation,
    generate_production_workflow_candidate,
    resolve_production_choices,
    resolve_production_model_selection,
    resolve_production_models,
)
from tests.workflows.test_distinct_model_generation import models_of
from tests.workflows.test_distinct_models import CHECK, DRAFT, WORKFLOW_ID, prompt, workflow
from tests.workflows.test_production_model_resolution import create_catalog, create_registry

ALPHA = FixedModelSelection(provider="provider-a", model="alpha")

BETA = FixedModelSelection(provider="provider-a", model="beta")

GAMMA = FixedModelSelection(provider="provider-a", model="gamma")

INVOCATION_ID = UUID("c1710000-0000-4000-8000-000000000021")


def promoted(
    draft: FixedModelSelection,
    check: FixedModelSelection,
    *,
    draft_falls_back_on: tuple[FixedModelSelection, ...] = (),
    check_falls_back_on: tuple[FixedModelSelection, ...] = (),
) -> WorkflowProductionState:
    """Return a production state drafting on one model, then checking on another.

    Each step may fall back on the substitutes approved for it.
    """

    return WorkflowProductionState(
        specification=workflow(prompt(DRAFT, draft), prompt(CHECK, check, distinct_from=(DRAFT,))),
        model_substitutions=tuple(
            WorkflowProductionModelSubstitution(step_id=step_id, substitutes=approved)
            for step_id, approved in ((DRAFT, draft_falls_back_on), (CHECK, check_falls_back_on))
            if approved
        ),
    )


def resolved(
    state: WorkflowProductionState,
    *served: FixedModelSelection,
) -> dict[UUID, str]:
    """Return the model production resolves for each step, where the models given are served."""

    return {
        step_id: selection.identifier
        for step_id, selection in resolve_production_models(
            state=state, catalog=create_catalog(*served), registry=create_registry(*served)
        ).items()
    }


def test_steps_whose_primaries_differ_run_on_them() -> None:
    assert resolved(promoted(ALPHA, BETA), ALPHA, BETA) == {
        DRAFT: ALPHA.identifier,
        CHECK: BETA.identifier,
    }


def test_a_step_skips_an_approved_substitute_a_step_it_must_differ_from_took() -> None:
    state = promoted(ALPHA, GAMMA, check_falls_back_on=(ALPHA, BETA))

    assert resolved(state, ALPHA, BETA) == {DRAFT: ALPHA.identifier, CHECK: BETA.identifier}


def test_a_step_takes_its_next_approved_model_when_its_first_leaves_a_later_step_none() -> None:
    state = promoted(ALPHA, GAMMA, draft_falls_back_on=(BETA,), check_falls_back_on=(ALPHA,))

    assert resolved(state, ALPHA, BETA) == {DRAFT: BETA.identifier, CHECK: ALPHA.identifier}


def test_one_step_resolved_alone_takes_its_first_approved_model() -> None:
    state = promoted(ALPHA, GAMMA, check_falls_back_on=(ALPHA, BETA))

    assert (
        resolve_production_model_selection(
            state=state,
            step_id=CHECK,
            catalog=create_catalog(ALPHA, BETA),
            registry=create_registry(ALPHA, BETA),
        )
        == ALPHA
    )


def test_steps_that_cannot_each_have_an_approved_model_of_their_own_are_refused() -> None:
    state = promoted(ALPHA, GAMMA, check_falls_back_on=(ALPHA,))

    with pytest.raises(ProductionDistinctModelUnavailableError) as raised:
        resolved(state, ALPHA)

    assert str(raised.value) == (
        "No approved production models could be chosen so that each workflow step runs on a "
        f"model other than the steps it must differ from: step {DRAFT} may use "
        f"{ALPHA.identifier}; step {CHECK} may use {ALPHA.identifier}."
    )


def test_a_production_candidate_runs_each_step_on_the_model_resolved_for_it() -> None:
    state = promoted(ALPHA, GAMMA, draft_falls_back_on=(BETA,), check_falls_back_on=(ALPHA,))
    candidate = generate_production_workflow_candidate(
        state=state,
        catalog=create_catalog(ALPHA, BETA),
        registry=create_registry(ALPHA, BETA),
    )

    assert models_of(candidate) == {DRAFT: BETA.identifier, CHECK: ALPHA.identifier}


def test_an_invocation_whose_steps_cannot_each_have_a_model_fails_with_no_distinct_model() -> None:
    state = promoted(ALPHA, GAMMA, check_falls_back_on=(ALPHA,))
    invocation = ProductionInvocation(
        id=INVOCATION_ID, workflow_id=WORKFLOW_ID, initial_context=Context()
    )
    invocations = InMemoryProductionInvocationRepository()
    invocations.save(invocation)

    result = asyncio.run(
        complete_production_invocation(
            invocation=invocation,
            state=state,
            catalog=create_catalog(ALPHA),
            registry=create_registry(ALPHA),
            runner=WorkflowRunner(),
            run_repository=InMemoryWorkflowRunRepository(),
            invocation_repository=invocations,
            invocation_run_repository=InMemoryProductionInvocationRunRepository(),
        )
    )

    assert isinstance(result, ProductionInvocationFailure)
    assert result.error_code is ProductionInvocationErrorCode.NO_DISTINCT_MODEL
    assert result.error_code.value == "no_distinct_model"
    assert result.message == (
        "No approved production models let each step run on a model other than the steps it "
        "must differ from."
    )


def test_two_steps_that_must_differ_are_never_promoted_on_the_same_model() -> None:
    specification = workflow(prompt(DRAFT, ALPHA), prompt(CHECK, BETA, distinct_from=(DRAFT,)))
    check = specification.steps[1]

    assert isinstance(check.specification, PromptStrategySpec)

    collided = specification.model_copy(
        update={
            "steps": (
                specification.steps[0],
                check.model_copy(
                    update={
                        "specification": check.specification.model_copy(
                            update={"model_selection": ALPHA}
                        )
                    }
                ),
            )
        }
    )

    with pytest.raises(ValidationError) as raised:
        WorkflowProductionState(specification=collided)

    assert (
        f"Workflow step {CHECK} must run on a model other than step {DRAFT}'s, but both name "
        f"{ALPHA.identifier}."
    ) in str(raised.value)


def test_workflow_production_says_which_steps_each_must_differ_from() -> None:
    rendered = render_workflow_production(
        promoted(ALPHA, BETA, check_falls_back_on=(GAMMA,)), active_revision=None
    )

    assert (
        f"Prompt Step: {DRAFT}\nPrimary Model: {ALPHA.identifier}\nDistinct From: {CHECK}\n"
    ) in rendered
    assert (
        f"Prompt Step: {CHECK}\nPrimary Model: {BETA.identifier}\n"
        f"Substitute Models: {GAMMA.identifier}\nDistinct From: {DRAFT}"
    ) in rendered


def test_production_says_which_approved_models_each_step_passed_over() -> None:
    state = promoted(ALPHA, GAMMA, draft_falls_back_on=(BETA,), check_falls_back_on=(ALPHA,))
    resolved = resolve_production_choices(
        state=state, catalog=create_catalog(ALPHA, BETA), registry=create_registry(ALPHA, BETA)
    )
    candidate = generate_production_workflow_candidate(
        state=state, catalog=create_catalog(ALPHA, BETA), registry=create_registry(ALPHA, BETA)
    )

    assert resolved.passed_over == {DRAFT: (ALPHA.identifier,)}
    assert {step.id: step.passed_over for step in candidate.steps} == {
        DRAFT: (ALPHA.identifier,),
        CHECK: (),
    }
