"""Tests that optimization never proposes a step on the model of a step it must differ from.

The draft runs on the expensive model and the check, which must differ from
it, on the cheapest. Substituting the draft by a cheaper model proposes the
cheaper one, never the cheapest, which the check runs on (ADR 0171).
"""

from dataclasses import replace
from uuid import UUID

from azathoth.optimization import generate_model_substitutions
from azathoth.prompting import strategy_model
from azathoth.providers import ModelCatalog, ModelPortfolio, ModelPortfolioEntry
from azathoth.workflows import WorkflowCandidate, WorkflowSpecification, generate_workflow_candidate
from tests.optimization.test_model_substitution import (
    CHEAPER_IDENTIFIER,
    CHEAPEST_IDENTIFIER,
    EXPENSIVE_IDENTIFIER,
    create_catalog,
    create_registry,
)
from tests.workflows.test_distinct_models import ANY, CHECK, DRAFT, prompt, workflow

AUTHORIZED = (EXPENSIVE_IDENTIFIER, CHEAPER_IDENTIFIER, CHEAPEST_IDENTIFIER)


def portfolio(
    *identifiers: str,
) -> ModelPortfolio:
    """Return a portfolio authorizing the models given, in that order."""

    return ModelPortfolio(
        entries=tuple(
            ModelPortfolioEntry(
                provider=identifier.split("/")[0], model=identifier.split("/", 1)[1]
            )
            for identifier in identifiers
        )
    )


def drafted_then_checked(
    *,
    distinct: bool,
) -> tuple[WorkflowSpecification, WorkflowCandidate]:
    """Return a workflow, and its candidate drafting expensively and checking cheaply.

    The draft runs on the expensive model and the check on the cheapest. The
    check must differ from the draft when `distinct` says so.
    """

    specification = workflow(
        prompt(DRAFT, ANY),
        prompt(CHECK, ANY, distinct_from=(DRAFT,) if distinct else ()),
    )
    catalog = create_catalog()
    expensive = catalog.get(EXPENSIVE_IDENTIFIER)
    cheapest = catalog.get(CHEAPEST_IDENTIFIER)

    assert expensive is not None and cheapest is not None

    draft_candidate = generate_workflow_candidate(
        specification=workflow(prompt(DRAFT, ANY), prompt(CHECK, ANY)),
        catalog=ModelCatalog(models=(expensive,)),
        registry=create_registry(),
        portfolio=portfolio(EXPENSIVE_IDENTIFIER),
    )
    check_candidate = generate_workflow_candidate(
        specification=workflow(prompt(DRAFT, ANY), prompt(CHECK, ANY)),
        catalog=ModelCatalog(models=(cheapest,)),
        registry=create_registry(),
        portfolio=portfolio(CHEAPEST_IDENTIFIER),
    )

    return specification, replace(
        draft_candidate, steps=(draft_candidate.steps[0], check_candidate.steps[1])
    )


def proposed(
    specification: WorkflowSpecification,
    candidate: WorkflowCandidate,
) -> list[dict[UUID, str | None]]:
    """Return the model each step runs on in each substitution proposed."""

    return [
        {step.id: strategy_model(step.strategy) for step in substitution.steps}
        for substitution in generate_model_substitutions(
            specification=specification,
            candidate=candidate,
            catalog=create_catalog(),
            portfolio=portfolio(*AUTHORIZED),
            registry=create_registry(),
        )
    ]


def test_a_step_that_need_not_differ_is_substituted_by_every_cheaper_model() -> None:
    assert proposed(*drafted_then_checked(distinct=False)) == [
        {DRAFT: CHEAPER_IDENTIFIER, CHECK: CHEAPEST_IDENTIFIER},
        {DRAFT: CHEAPEST_IDENTIFIER, CHECK: CHEAPEST_IDENTIFIER},
    ]


def test_a_step_is_never_substituted_by_the_model_a_step_it_must_differ_from_runs_on() -> None:
    assert proposed(*drafted_then_checked(distinct=True)) == [
        {DRAFT: CHEAPER_IDENTIFIER, CHECK: CHEAPEST_IDENTIFIER},
    ]
