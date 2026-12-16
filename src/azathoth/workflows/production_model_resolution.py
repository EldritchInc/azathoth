"""Resolve explicitly authorized models for production workflow steps."""

from uuid import UUID

from azathoth.prompting import (
    PROMPT_SPECIFICATIONS,
    FixedModelSelection,
    PromptSpecification,
    runs_model,
    shows_run_data,
)
from azathoth.providers import (
    LanguageModelRegistry,
    ModelCatalog,
    ModelPortfolio,
    same_model,
)
from azathoth.sensitivity import Sensitivity, may_receive
from azathoth.workflows.production import WorkflowProductionState


class ProductionModelResolutionError(RuntimeError):
    """Base error raised when a production model cannot be resolved."""


class ProductionPrimaryModelUnavailableError(ProductionModelResolutionError):
    """Raised when an unavailable primary has no approved substitutes."""


class ProductionModelSubstitutesUnavailableError(ProductionModelResolutionError):
    """Raised when no explicitly approved production model is executable."""


class ProductionDistinctModelUnavailableError(ProductionModelResolutionError):
    """Raised when the steps that must differ cannot each run on an approved model of its own."""


def _ordered_choices(
    *,
    state: WorkflowProductionState,
    step_id: UUID,
    catalog: ModelCatalog,
    registry: LanguageModelRegistry,
    portfolio: ModelPortfolio | None,
    sensitivity: Sensitivity | None,
) -> tuple[FixedModelSelection, ...]:
    """Return every executable approved model of a step, in the order production prefers them.

    Those that may receive the invocation's label come first, then the rest,
    each in the order approved: the primary, then its substitutes.

    Raises:
        ValueError: The step does not exist, asks no model, or does not
            name a fixed model.
        ProductionPrimaryModelUnavailableError: The primary is not
            executable and the step has no approved substitutes.
        ProductionModelSubstitutesUnavailableError: No approved model of
            the step is executable.
    """

    step = next(
        (step for step in state.specification.steps if step.id == step_id),
        None,
    )

    if step is None:
        raise ValueError(f"Workflow step {step_id} does not exist in production state.")

    specification = step.specification

    if not isinstance(
        specification,
        PROMPT_SPECIFICATIONS,
    ):
        raise ValueError(f"Workflow step {step_id} is not prompt-backed.")

    primary = specification.model_selection

    if not isinstance(
        primary,
        FixedModelSelection,
    ):
        raise ValueError("Production workflow prompt steps must use FixedModelSelection.")

    substitution = next(
        (
            substitution
            for substitution in state.model_substitutions
            if substitution.step_id == step_id
        ),
        None,
    )

    #
    # Only a step rendered from context shows a model the run's data; a fixed
    # prompt's text is its own, so its model is chosen as for any invocation.
    #
    label = sensitivity if shows_run_data(specification) else None
    approved = (primary, *(() if substitution is None else substitution.substitutes))
    executable = tuple(
        selection
        for selection in approved
        if _is_executable(
            selection=selection,
            specification=specification,
            catalog=catalog,
            registry=registry,
        )
    )

    if not executable:
        if substitution is None:
            raise ProductionPrimaryModelUnavailableError(
                f"Production primary model {primary.identifier!r} "
                f"is unavailable for workflow step {step_id}."
            )

        raise ProductionModelSubstitutesUnavailableError(
            f"No approved production model substitute is available for workflow step {step_id}."
        )

    receiving = tuple(
        selection
        for selection in executable
        if _receives(selection, portfolio=portfolio, sensitivity=label)
    )

    return (*receiving, *(selection for selection in executable if selection not in receiving))


def resolve_production_model_selection(
    *,
    state: WorkflowProductionState,
    step_id: UUID,
    catalog: ModelCatalog,
    registry: LanguageModelRegistry,
    portfolio: ModelPortfolio | None = None,
    sensitivity: Sensitivity | None = None,
) -> FixedModelSelection:
    """Resolve the first executable model explicitly authorized for a step.

    For an invocation labelled `sensitivity`, the first executable of the
    primary and its approved substitutes whose portfolio entry may receive
    input so labelled is resolved, if there is one (ADR 0123). Otherwise the
    primary is, when executable, and then the first executable substitute,
    so a restricted invocation with no such model is refused, saying why,
    when it sends. Only a context prompt step's choice depends on the label.

    It resolves one step alone; `resolve_production_models` resolves every
    step, each on a model other than the steps it must differ from.
    """

    return _ordered_choices(
        state=state,
        step_id=step_id,
        catalog=catalog,
        registry=registry,
        portfolio=portfolio,
        sensitivity=sensitivity,
    )[0]


def resolve_production_models(
    *,
    state: WorkflowProductionState,
    catalog: ModelCatalog,
    registry: LanguageModelRegistry,
    portfolio: ModelPortfolio | None = None,
    sensitivity: Sensitivity | None = None,
) -> dict[UUID, FixedModelSelection]:
    """Resolve the model of every prompt-backed production step.

    Each step runs on the model `resolve_production_model_selection` would
    give it, except that a step never runs on the model of a step it must
    differ from (ADR 0171). Steps are chosen in the workflow's order, each
    taking its first approved model no such step has taken; when that
    leaves a later step none, the earlier step takes its next instead. A
    workflow whose preferred models already differ runs on them.

    Raises:
        ProductionPrimaryModelUnavailableError: A step's primary is not
            executable and it has no approved substitutes.
        ProductionModelSubstitutesUnavailableError: No approved model of a
            step is executable.
        ProductionDistinctModelUnavailableError: No choice of approved
            models gives each step that must differ a model of its own.
    """

    specification = state.specification
    choices = {
        step.id: _ordered_choices(
            state=state,
            step_id=step.id,
            catalog=catalog,
            registry=registry,
            portfolio=portfolio,
            sensitivity=sensitivity,
        )
        for step in specification.steps
        if isinstance(step.specification, PROMPT_SPECIFICATIONS)
    }
    constrained = [step_id for step_id in choices if specification.distinct_steps(step_id)]
    chosen: dict[UUID, FixedModelSelection] = {}

    def choose(position: int) -> bool:
        if position == len(constrained):
            return True

        step_id = constrained[position]
        taken = [
            chosen[other] for other in specification.distinct_steps(step_id) if other in chosen
        ]

        for selection in choices[step_id]:
            if any(same_model(selection.identifier, other.identifier) for other in taken):
                continue

            chosen[step_id] = selection

            if choose(position + 1):
                return True

            del chosen[step_id]

        return False

    if not choose(0):
        usable = "; ".join(
            f"step {step_id} may use "
            + ", ".join(selection.identifier for selection in choices[step_id])
            for step_id in constrained
        )

        raise ProductionDistinctModelUnavailableError(
            "No approved production models could be chosen so that each workflow step runs on "
            f"a model other than the steps it must differ from: {usable}."
        )

    return {step_id: chosen.get(step_id, ordered[0]) for step_id, ordered in choices.items()}


def _receives(
    selection: FixedModelSelection,
    *,
    portfolio: ModelPortfolio | None,
    sensitivity: Sensitivity | None,
) -> bool:
    """Return whether one model's portfolio entry may receive input with a label (ADR 0123)."""

    entry = None if portfolio is None else portfolio.get(selection.identifier)

    return may_receive(None if entry is None else entry.data_policy, sensitivity)


def _is_executable(
    *,
    selection: FixedModelSelection,
    specification: PromptSpecification,
    catalog: ModelCatalog,
    registry: LanguageModelRegistry,
) -> bool:
    """Return whether one fixed model is current, and executable as the step's kind of model."""

    identifier = selection.identifier

    return catalog.get(identifier) is not None and runs_model(specification, registry, identifier)
