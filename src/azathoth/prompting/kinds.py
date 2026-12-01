"""What every prompt-backed step kind shares: its candidates, its strategies, its models.

Each prompt kind has its own candidates and its own strategy (ADR 0150). Code
that handles any prompt-backed step asks here, so a new kind is added in one
place rather than at every check.
"""

from typing import Final

from azathoth.prompting.candidates import generate_prompt_candidates
from azathoth.prompting.context_candidates import generate_context_prompt_candidates
from azathoth.prompting.context_strategy import ContextPromptStrategy
from azathoth.prompting.decision_candidates import generate_context_decision_candidates
from azathoth.prompting.decision_strategy import ContextDecisionStrategy
from azathoth.prompting.models import ModelBinding
from azathoth.prompting.specifications import (
    TEMPLATED_SPECIFICATIONS,
    ContextDecisionStrategySpec,
    ContextPromptStrategySpec,
    PromptSpecification,
    PromptStrategySpec,
)
from azathoth.prompting.strategy import PromptStrategy
from azathoth.providers import LanguageModelRegistry, ModelCatalog, ModelPortfolio
from azathoth.sensitivity import Sensitivity
from azathoth.strategies import Strategy

PromptBackedStrategy = PromptStrategy | ContextPromptStrategy | ContextDecisionStrategy
"""Any strategy a prompt-backed step runs as."""

PROMPT_STRATEGIES: Final = (PromptStrategy, ContextPromptStrategy, ContextDecisionStrategy)
"""Every strategy a prompt-backed step runs as, for `isinstance` checks."""


def generate_specification_candidates(
    specification: PromptSpecification,
    catalog: ModelCatalog,
    registry: LanguageModelRegistry,
    *,
    portfolio: ModelPortfolio,
    sensitivity: Sensitivity | None = None,
) -> tuple[PromptBackedStrategy, ...]:
    """Return a prompt-backed step's candidates, one per model it may run on, in order.

    A step that shows a model its run's data, one rendered from a template,
    puts the models that may receive a run labelled `sensitivity` first (ADR
    0123); a fixed prompt's text is its own.
    """

    if isinstance(specification, PromptStrategySpec):
        return generate_prompt_candidates(
            specification=specification,
            catalog=catalog,
            registry=registry,
            portfolio=portfolio,
        )

    if isinstance(specification, ContextPromptStrategySpec):
        return generate_context_prompt_candidates(
            specification=specification,
            catalog=catalog,
            registry=registry,
            portfolio=portfolio,
            sensitivity=sensitivity,
        )

    return generate_context_decision_candidates(
        specification,
        catalog,
        registry,
        portfolio=portfolio,
        sensitivity=sensitivity,
    )


def runs_model(
    specification: PromptSpecification,
    registry: LanguageModelRegistry,
    identifier: str,
) -> bool:
    """Return whether the registry can run a model of the kind the step needs."""

    if isinstance(specification, ContextDecisionStrategySpec):
        return registry.get_decision(identifier) is not None

    return registry.get(identifier) is not None


def shows_run_data(
    specification: PromptSpecification,
) -> bool:
    """Return whether the step shows its model the run's data, so its label matters (ADR 0123)."""

    return isinstance(specification, TEMPLATED_SPECIFICATIONS)


def bound_model(
    specification: PromptSpecification,
    strategy: Strategy,
) -> ModelBinding:
    """Return the model a prompt-backed step's strategy is bound to.

    Raises:
        ValueError: The strategy is not the kind the step runs as, or is
            bound to no model.
    """

    expected = _strategy_of(specification)

    if not isinstance(strategy, expected):
        raise ValueError(
            f"{_kind_of(specification)} workflow steps must use {expected.__name__} candidates."
        )

    if strategy.model_binding is None:
        raise ValueError("Prompt-backed workflow candidates must retain model bindings.")

    return strategy.model_binding


def strategy_model(
    strategy: Strategy,
) -> str | None:
    """Return the model a prompt-backed strategy runs on, or None for any other strategy."""

    if isinstance(strategy, PROMPT_STRATEGIES) and strategy.model_binding is not None:
        return strategy.model_binding.identifier

    return None


def _strategy_of(
    specification: PromptSpecification,
) -> type[PromptBackedStrategy]:
    """Return the strategy a prompt kind runs as."""

    if isinstance(specification, PromptStrategySpec):
        return PromptStrategy

    if isinstance(specification, ContextPromptStrategySpec):
        return ContextPromptStrategy

    return ContextDecisionStrategy


def _kind_of(
    specification: PromptSpecification,
) -> str:
    """Return a prompt kind's name, as messages give it."""

    if isinstance(specification, PromptStrategySpec):
        return "Prompt-backed"

    if isinstance(specification, ContextPromptStrategySpec):
        return "Context-prompt"

    return "Decision"


__all__ = [
    "PROMPT_STRATEGIES",
    "PromptBackedStrategy",
    "bound_model",
    "generate_specification_candidates",
    "runs_model",
    "shows_run_data",
    "strategy_model",
]
