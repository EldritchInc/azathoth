"""Generate workflow candidates using cheaper eligible language models."""

from dataclasses import replace

from azathoth.prompting import (
    PROMPT_SPECIFICATIONS,
    PortfolioModelSelection,
    PromptSpecification,
    bound_model,
    generate_specification_candidates,
    runs_model,
    shows_run_data,
    strategy_model,
)
from azathoth.providers import (
    LanguageModelRegistry,
    ModelCatalog,
    ModelMetadata,
    ModelPortfolio,
    ModelPortfolioEntry,
    ModelQuery,
    model_catalog_for_portfolio,
    same_model,
)
from azathoth.sensitivity import Sensitivity, may_receive
from azathoth.workflows import (
    WorkflowCandidate,
    WorkflowCandidateStep,
    WorkflowSpecification,
)


def generate_model_substitutions(
    *,
    specification: WorkflowSpecification,
    candidate: WorkflowCandidate,
    catalog: ModelCatalog,
    portfolio: ModelPortfolio,
    registry: LanguageModelRegistry,
    sensitivity: Sensitivity | None = None,
) -> tuple[WorkflowCandidate, ...]:
    """Generate one-step substitutions using strictly cheaper eligible models.

    Every prompt-backed step whose selection is a portfolio selection is
    substituted, one step at a time, in workflow step order; a decision step
    only by decision models (ADR 0150). A substitute keeps its portfolio
    entry's declared data policy, and a step rendered from context, of runs
    labelled `sensitivity`, is substituted only by models that may receive
    input so labelled (ADR 0123). A step is never substituted by the model
    a step it must differ from runs on in the candidate (ADR 0171).
    """

    if specification.metadata.id != candidate.metadata.id:
        raise ValueError("Workflow specification and candidate must share an identifier.")

    candidate_steps = {step.id: step for step in candidate.steps}

    substitutions: list[WorkflowCandidate] = []

    for workflow_step in specification.steps:
        prompt_specification = workflow_step.specification

        if not isinstance(
            prompt_specification,
            PROMPT_SPECIFICATIONS,
        ):
            continue

        selection = prompt_specification.model_selection

        if not isinstance(
            selection,
            PortfolioModelSelection,
        ):
            continue

        candidate_step = candidate_steps[workflow_step.id]

        model_binding = bound_model(prompt_specification, candidate_step.strategy)

        current_model = catalog.get(model_binding.identifier)

        if current_model is None:
            raise ValueError(
                "Workflow candidate model binding must reference the configured model catalog."
            )

        portfolio_catalog = model_catalog_for_portfolio(
            catalog=catalog,
            portfolio=portfolio,
        )

        eligible_models = portfolio_catalog.find(
            ModelQuery.from_requirements(selection.requirements)
        )

        taken = tuple(
            model
            for model in (
                strategy_model(candidate_steps[other].strategy)
                for other in specification.distinct_steps(workflow_step.id)
                if other in candidate_steps
            )
            if model is not None
        )

        for target_model in eligible_models:
            if target_model.identifier == current_model.identifier:
                continue

            if any(same_model(target_model.identifier, model) for model in taken):
                continue

            if not runs_model(prompt_specification, registry, target_model.identifier):
                continue

            if not _is_strictly_cheaper(
                target=target_model,
                current=current_model,
            ):
                continue

            entry = portfolio.get(target_model.identifier)

            assert entry is not None

            if shows_run_data(prompt_specification) and not may_receive(
                entry.data_policy,
                sensitivity,
            ):
                continue

            substitutions.append(
                _replace_prompt_step_model(
                    specification=prompt_specification,
                    candidate=candidate,
                    candidate_step=candidate_step,
                    target_model=target_model,
                    entry=entry,
                    registry=registry,
                )
            )

    return tuple(substitutions)


def _replace_prompt_step_model(
    *,
    specification: PromptSpecification,
    candidate: WorkflowCandidate,
    candidate_step: WorkflowCandidateStep,
    target_model: ModelMetadata,
    entry: ModelPortfolioEntry,
    registry: LanguageModelRegistry,
) -> WorkflowCandidate:
    """Return one candidate with a single prompt step rebound to an authorized model.

    Every other candidate attribute, including the declared result, is kept,
    and the rebound step holds the model's declared data policy.
    """

    catalog = ModelCatalog(models=(target_model,))
    portfolio = ModelPortfolio(entries=(entry,))

    generated = generate_specification_candidates(
        specification,
        catalog,
        registry,
        portfolio=portfolio,
    )

    if len(generated) != 1:
        raise RuntimeError(
            "Eligible executable model substitution did not generate exactly one prompt strategy."
        )

    replacement_step = replace(
        candidate_step,
        strategy=generated[0],
    )

    return replace(
        candidate,
        steps=tuple(
            (replacement_step if step.id == candidate_step.id else step) for step in candidate.steps
        ),
    )


def _is_strictly_cheaper(
    *,
    target: ModelMetadata,
    current: ModelMetadata,
) -> bool:
    """Return whether target pricing strictly dominates current pricing."""

    if target.pricing is None:
        return False

    if current.pricing is None:
        return False

    target_input = target.pricing.input_usd_per_million_tokens
    target_output = target.pricing.output_usd_per_million_tokens

    current_input = current.pricing.input_usd_per_million_tokens
    current_output = current.pricing.output_usd_per_million_tokens

    no_more_expensive = target_input <= current_input and target_output <= current_output

    strictly_cheaper = target_input < current_input or target_output < current_output

    return no_more_expensive and strictly_cheaper
