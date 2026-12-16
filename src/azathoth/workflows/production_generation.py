"""Generate executable candidates from durable production workflow state."""

from uuid import UUID

from azathoth.prompting import (
    PROMPT_SPECIFICATIONS,
    FixedModelSelection,
)
from azathoth.providers import (
    LanguageModelRegistry,
    ModelCatalog,
    ModelPortfolio,
)
from azathoth.sensitivity import Sensitivity
from azathoth.tools import (
    ToolImplementationResolver,
    ToolResolver,
)
from azathoth.workflows.candidate import WorkflowCandidate
from azathoth.workflows.generation import generate_workflow_candidate
from azathoth.workflows.models import WorkflowSpecification
from azathoth.workflows.production import WorkflowProductionState
from azathoth.workflows.production_model_resolution import (
    resolve_production_models,
)
from azathoth.workflows.steps import WorkflowStepSpecification


def generate_production_workflow_candidate(
    *,
    state: WorkflowProductionState,
    catalog: ModelCatalog,
    registry: LanguageModelRegistry,
    tool_resolver: ToolResolver | None = None,
    tool_implementation_resolver: ToolImplementationResolver | None = None,
    portfolio: ModelPortfolio | None = None,
    sensitivity: Sensitivity | None = None,
) -> WorkflowCandidate:
    """Generate one executable candidate using production model authority.

    The candidate carries the promoted specification revision, so production
    runs name the revision they execute.

    Production chooses its models from the production state, never from the
    portfolio. The portfolio, as it is when the invocation runs, supplies
    only each model's declared data policy: without one, no model may
    receive restricted input. For an invocation labelled `sensitivity`, each
    context prompt step runs on the first approved model that may receive
    it, if there is one (ADR 0123). A step never runs on the model of a step
    it must differ from (ADR 0171).
    """

    policies = portfolio if portfolio is not None else ModelPortfolio()

    specification = _resolve_production_specification(
        state=state,
        catalog=catalog,
        registry=registry,
        portfolio=policies,
        sensitivity=sensitivity,
    )

    return generate_workflow_candidate(
        specification=specification,
        catalog=catalog,
        registry=registry,
        portfolio=policies,
        tool_resolver=tool_resolver,
        tool_implementation_resolver=tool_implementation_resolver,
        revision=state.specification_revision,
    )


def _resolve_production_specification(
    *,
    state: WorkflowProductionState,
    catalog: ModelCatalog,
    registry: LanguageModelRegistry,
    portfolio: ModelPortfolio,
    sensitivity: Sensitivity | None,
) -> WorkflowSpecification:
    """Resolve production prompt steps to their executable fixed models.

    Fixed and context prompts are resolved alike: each runs on its primary
    model when that model is executable, and otherwise on its first
    executable approved substitute, never on the model of a step it must
    differ from (ADR 0171).
    """

    resolved = resolve_production_models(
        state=state,
        catalog=catalog,
        registry=registry,
        portfolio=portfolio,
        sensitivity=sensitivity,
    )

    return state.specification.model_copy(
        update={
            "steps": tuple(_resolved_step(step, resolved) for step in state.specification.steps),
        }
    )


def _resolved_step(
    step: WorkflowStepSpecification,
    resolved: dict[UUID, FixedModelSelection],
) -> WorkflowStepSpecification:
    """Return one step on the model resolved for it, or as it is when it asks none."""

    specification = step.specification
    selection = resolved.get(step.id)

    if selection is None or not isinstance(specification, PROMPT_SPECIFICATIONS):
        return step

    return step.model_copy(
        update={
            "specification": specification.model_copy(update={"model_selection": selection}),
        }
    )
