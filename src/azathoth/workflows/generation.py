"""Generate executable workflow candidates."""

from collections.abc import Mapping
from uuid import UUID

from azathoth.prompting import (
    ContextDecisionStrategySpec,
    ContextPromptStrategySpec,
    generate_specification_candidates,
    strategy_model,
)
from azathoth.providers import (
    LanguageModelRegistry,
    ModelCatalog,
    ModelPortfolio,
    same_model,
)
from azathoth.sensitivity import Sensitivity
from azathoth.strategies import (
    Strategy,
    StrategyMetadata,
)
from azathoth.tools import (
    RuntimeToolExecutor,
    ToolImplementation,
    ToolImplementationResolver,
    ToolResolver,
    ToolStrategy,
    unsupported_runtime_message,
)
from azathoth.workflows.candidate import (
    WorkflowCandidate,
    WorkflowCandidateStep,
)
from azathoth.workflows.models import WorkflowSpecification
from azathoth.workflows.steps import ToolStepSpecification, WorkflowStepSpecification


class WorkflowGenerationError(Exception):
    """Raised when a workflow specification cannot become executable."""


def generate_workflow_candidate(
    specification: WorkflowSpecification,
    catalog: ModelCatalog,
    registry: LanguageModelRegistry,
    *,
    portfolio: ModelPortfolio,
    tool_resolver: ToolResolver | None = None,
    tool_implementation_resolver: ToolImplementationResolver | None = None,
    revision: int | None = None,
    sensitivity: Sensitivity | None = None,
) -> WorkflowCandidate:
    """Generate one executable candidate from a workflow specification.

    The revision names the imported specification revision being generated,
    and is carried by the candidate into its signature and every run.

    `sensitivity` is the label of the run the candidate is for: a context
    prompt step of a restricted run runs on the first model it may use that
    may receive restricted input, if it has one (ADR 0123).

    Each step runs on the first model it may use, in that order, except that
    a step never runs on the model of a step it must differ from (ADR 0171):
    it takes the first model no such step has taken, and a step chosen
    earlier gives up its first model when that leaves a later one none.

    Raises:
        WorkflowGenerationError: A step has nothing it could run as, or the
            steps that must differ cannot each have a model of their own.
    """

    strategies_by_step: dict[UUID, tuple[Strategy, ...]] = {}

    for workflow_step in specification.steps:
        strategies = generate_step_strategies(
            workflow_step,
            catalog,
            registry,
            portfolio=portfolio,
            tool_resolver=tool_resolver,
            tool_implementation_resolver=tool_implementation_resolver,
            sensitivity=sensitivity,
        )

        if not strategies:
            kind = (
                "context prompt"
                if isinstance(workflow_step.specification, ContextPromptStrategySpec)
                else "decision"
                if isinstance(workflow_step.specification, ContextDecisionStrategySpec)
                else "prompt"
            )

            raise WorkflowGenerationError(
                f"No executable {kind} candidate could be generated for "
                f"workflow step {workflow_step.id}."
            )

        strategies_by_step[workflow_step.id] = strategies

    chosen = _distinct_choice(specification, strategies_by_step)
    executable_steps: list[WorkflowCandidateStep] = []

    for workflow_step in specification.steps:
        strategy = chosen.get(workflow_step.id, strategies_by_step[workflow_step.id][0])

        executable_steps.append(
            WorkflowCandidateStep(
                id=workflow_step.id,
                strategy=strategy,
                depends_on=workflow_step.depends_on,
                inputs=workflow_step.inputs,
                outputs=workflow_step.outputs,
                conditions=workflow_step.conditions,
                retry_policy=workflow_step.retry_policy,
                failure_policy=workflow_step.failure_policy,
                message=workflow_step.message,
                emit_values=workflow_step.emit_values,
                confidence=workflow_step.confidence,
                replay=workflow_step.replay,
                definition_digest=workflow_step.definition_digest,
            )
        )

    return WorkflowCandidate(
        metadata=specification.metadata,
        steps=tuple(executable_steps),
        result=specification.result,
        revision=revision,
    )


def _differs(
    strategy: Strategy,
    others: list[Strategy],
) -> bool:
    """Return whether a strategy runs on a model none of the others runs on."""

    model = strategy_model(strategy)

    if model is None:
        return True

    return not any(
        (other_model := strategy_model(other)) is not None and same_model(model, other_model)
        for other in others
    )


def _distinct_choice(
    specification: WorkflowSpecification,
    strategies_by_step: Mapping[UUID, tuple[Strategy, ...]],
) -> dict[UUID, Strategy]:
    """Return the strategy of each step that must differ from another, each on a model of its own.

    The steps are chosen in the workflow's order, each taking the first of
    its strategies whose model no step it must differ from has taken; when
    that leaves a later step none, the earlier one takes its next instead.
    The first choice that works is the one a candidate uses, so a workflow
    whose first models already differ runs on them (ADR 0171).

    Raises:
        WorkflowGenerationError: No choice gives each such step a model of
            its own.
    """

    constrained = [step.id for step in specification.steps if specification.distinct_steps(step.id)]
    chosen: dict[UUID, Strategy] = {}

    def choose(position: int) -> bool:
        if position == len(constrained):
            return True

        step_id = constrained[position]
        taken = [
            chosen[other] for other in specification.distinct_steps(step_id) if other in chosen
        ]

        for strategy in strategies_by_step[step_id]:
            if not _differs(strategy, taken):
                continue

            chosen[step_id] = strategy

            if choose(position + 1):
                return True

            del chosen[step_id]

        return False

    if choose(0):
        return chosen

    usable = "; ".join(
        f"step {step_id} may use "
        + ", ".join(
            model
            for model in (strategy_model(strategy) for strategy in strategies_by_step[step_id])
            if model is not None
        )
        for step_id in constrained
    )

    raise WorkflowGenerationError(
        "No models could be chosen so that each workflow step runs on a model other than "
        f"the steps it must differ from: {usable}."
    )


def generate_step_strategies(
    workflow_step: WorkflowStepSpecification,
    catalog: ModelCatalog,
    registry: LanguageModelRegistry,
    *,
    portfolio: ModelPortfolio,
    tool_resolver: ToolResolver | None = None,
    tool_implementation_resolver: ToolImplementationResolver | None = None,
    sensitivity: Sensitivity | None = None,
) -> tuple[Strategy, ...]:
    """Return the executable strategies one step could run as, in the order they are tried.

    A tool step resolves to the one implementation it would run. A prompt
    step's strategies are one per model it could run on, the first being the
    one a candidate uses; there are none when no model it may use is served.
    A decision step's are its decision models (ADR 0150). For a run labelled
    `sensitivity`, the models of a step rendered from context that may
    receive input so labelled come first (ADR 0123).

    Raises:
        WorkflowGenerationError: A tool step's tool cannot be resolved, or
            its implementation cannot be run.
    """

    step_specification = workflow_step.specification

    if isinstance(step_specification, ToolStepSpecification):
        return (
            _generate_tool_strategy(
                step_specification,
                tool_resolver=tool_resolver,
                tool_implementation_resolver=tool_implementation_resolver,
                sensitivity=sensitivity,
            ),
        )

    return generate_specification_candidates(
        step_specification,
        catalog,
        registry,
        portfolio=portfolio,
        sensitivity=sensitivity,
    )


def _generate_tool_strategy(
    specification: ToolStepSpecification,
    *,
    tool_resolver: ToolResolver | None,
    tool_implementation_resolver: ToolImplementationResolver | None,
    sensitivity: Sensitivity | None = None,
) -> ToolStrategy:
    """Resolve one tool-backed step into an executable strategy.

    For a run labelled `sensitivity`, an implementation that may be given
    data so labelled is chosen before one that may not (ADR 0163); the
    strategy carries what this instance declares the one chosen may be given.
    """

    if tool_resolver is None:
        raise WorkflowGenerationError("Tool-backed workflow steps require a tool resolver.")

    if tool_implementation_resolver is None:
        raise WorkflowGenerationError(
            "Tool-backed workflow steps require a tool implementation resolver."
        )

    definitions = tool_resolver.resolve(
        specification.requirement,
    )

    if not definitions:
        raise WorkflowGenerationError(
            f"No tool definition satisfies requirement {specification.requirement.name!r}."
        )

    for definition in definitions:
        implementations = tool_implementation_resolver.resolve_for_requirement(
            definition,
            specification.requirement,
            sensitivity,
        )

        if not implementations:
            continue

        implementation = implementations[0]

        executor = RuntimeToolExecutor()

        #
        # Fail fast: an implementation no executor can run is rejected
        # before any workflow step executes.
        #
        if not executor.supports(implementation.runtime):
            raise WorkflowGenerationError(
                unsupported_runtime_message(implementation),
            )

        return ToolStrategy(
            metadata=StrategyMetadata(
                id=definition.id,
                name=definition.name,
                description=definition.description,
                version=definition.version,
            ),
            implementation=implementation,
            executor=executor,
            declared_here=_declared_here(tool_implementation_resolver, implementation),
            refused=tool_implementation_resolver.refused,
        )

    raise WorkflowGenerationError(
        "No executable tool implementation satisfies requirement "
        f"{specification.requirement.name!r}."
    )


def _declared_here(
    resolver: ToolImplementationResolver,
    implementation: ToolImplementation,
) -> tuple[Sensitivity, ...] | None:
    """Return what this instance declares an implementation may be given, if anything."""

    labels, labels_from = resolver.data_labels(implementation)

    return labels if labels_from == "policy" else None
