"""Generate executable workflow candidates."""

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
from azathoth.workflows.distinct import choose_distinct, passed_over, usable_models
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

        _replayable(workflow_step, strategies[0])
        strategies_by_step[workflow_step.id] = strategies

    chosen = choose_distinct(specification, strategies_by_step, strategy_model)

    if chosen is None:
        raise WorkflowGenerationError(
            "No models could be chosen so that each workflow step runs on a model other than "
            "the steps it must differ from: "
            f"{usable_models(specification, strategies_by_step, strategy_model)}."
        )

    passed = passed_over(strategies_by_step, chosen, strategy_model)
    executable_steps: list[WorkflowCandidateStep] = []

    for workflow_step in specification.steps:
        strategy = chosen[workflow_step.id]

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
                passed_over=passed.get(workflow_step.id, ()),
                reads=workflow_step.reads,
            )
        )

    return WorkflowCandidate(
        metadata=specification.metadata,
        steps=tuple(executable_steps),
        result=specification.result,
        revision=revision,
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


def _replayable(
    workflow_step: WorkflowStepSpecification,
    strategy: Strategy,
) -> None:
    """Refuse a tool step that replays a tool whose implementation is not replayable (ADR 0177).

    Raises:
        WorkflowGenerationError: It does.
    """

    if workflow_step.replay is None or not isinstance(strategy, ToolStrategy):
        return

    implementation = strategy.implementation

    if not implementation.replayable:
        raise WorkflowGenerationError(
            f"Workflow step {workflow_step.id} replays its tool's outputs, but implementation "
            f"{implementation.id} of tool {strategy.metadata.name} is not replayable."
        )


def _declared_here(
    resolver: ToolImplementationResolver,
    implementation: ToolImplementation,
) -> tuple[Sensitivity, ...] | None:
    """Return what this instance declares an implementation may be given, if anything."""

    labels, labels_from = resolver.data_labels(implementation)

    return labels if labels_from == "policy" else None
