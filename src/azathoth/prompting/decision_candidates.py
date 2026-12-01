"""Generate executable decision strategy candidates (ADR 0150)."""

from uuid import uuid5

from azathoth.prompting.decision_strategy import ContextDecisionStrategy
from azathoth.prompting.model_selection import PortfolioModelSelection
from azathoth.prompting.models import ModelBinding
from azathoth.prompting.specifications import ContextDecisionStrategySpec
from azathoth.providers import (
    LanguageModelRegistry,
    ModelCatalog,
    ModelPortfolio,
    ModelQuery,
    ModelRequirements,
    model_catalog_for_portfolio,
)
from azathoth.sensitivity import Sensitivity, may_receive
from azathoth.strategies import StrategyMetadata


def generate_context_decision_candidates(
    specification: ContextDecisionStrategySpec,
    catalog: ModelCatalog,
    registry: LanguageModelRegistry,
    *,
    portfolio: ModelPortfolio,
    sensitivity: Sensitivity | None = None,
) -> tuple[ContextDecisionStrategy, ...]:
    """Generate executable decision candidates allowed by authority.

    A selection from the portfolio finds decision models only. A fixed model
    is a candidate only when the registry holds it as a decision model. As
    for prompt steps (ADR 0123), for a run labelled `sensitivity` the
    candidates whose model may receive it come first.
    """

    selection = specification.model_selection
    model_requirements: ModelRequirements | None

    if isinstance(selection, PortfolioModelSelection):
        eligible_models = model_catalog_for_portfolio(catalog=catalog, portfolio=portfolio).find(
            ModelQuery.from_requirements(selection.requirements)
        )
        model_requirements = selection.requirements
    else:
        fixed_model = catalog.get(selection.identifier)
        eligible_models = (fixed_model,) if fixed_model is not None else ()
        model_requirements = None

    candidates: list[ContextDecisionStrategy] = []

    for model_metadata in eligible_models:
        decision_model = registry.get_decision(model_metadata.identifier)

        if decision_model is None:
            continue

        entry = portfolio.get(model_metadata.identifier)

        candidates.append(
            ContextDecisionStrategy(
                metadata=StrategyMetadata(
                    id=uuid5(specification.metadata.id, model_metadata.identifier),
                    name=f"{specification.metadata.name} [{model_metadata.identifier}]",
                    description=specification.metadata.description,
                    version=specification.metadata.version,
                ),
                template=specification.template,
                questions=specification.questions,
                decision_model=decision_model,
                model_requirements=model_requirements,
                model_binding=ModelBinding(identifier=model_metadata.identifier),
                data_policy=None if entry is None else entry.data_policy,
            )
        )

    return (
        *(candidate for candidate in candidates if may_receive(candidate.data_policy, sensitivity)),
        *(
            candidate
            for candidate in candidates
            if not may_receive(candidate.data_policy, sensitivity)
        ),
    )


__all__ = ["generate_context_decision_candidates"]
