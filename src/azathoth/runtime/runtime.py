"""Process-local composition of Azathoth runtime dependencies."""

from collections.abc import Mapping
from uuid import UUID

from azathoth.budgets import (
    BudgetRepository,
    ModelSpendRepository,
    SpendMeter,
    catalog_pricing,
    metered_registry,
)
from azathoth.evaluation import (
    JudgeRotation,
    OutcomeEvaluator,
    SemanticEvaluator,
    default_comparison_evaluators,
)
from azathoth.providers import (
    LanguageModel,
    LanguageModelRegistry,
    ModelCatalog,
    ModelPortfolio,
)
from azathoth.runtime.exceptions import (
    JudgeUnavailableError,
    WorkflowNotConfiguredError,
)
from azathoth.sensitivity import (
    RESTRICTED_REFUSAL_HINT,
    Sensitivity,
    may_receive,
    restricted_refusal,
)
from azathoth.strategies import Strategy
from azathoth.tools import (
    SideEffect,
    ToolCatalog,
    ToolImplementationCatalog,
    ToolImplementationResolver,
    ToolResolver,
)
from azathoth.workflows import (
    WorkflowCandidate,
    WorkflowCatalog,
    WorkflowProductionState,
    WorkflowStepSpecification,
    generate_step_strategies,
    generate_workflow_candidate,
)


class AzathothRuntime:
    """Compose durable catalogs with process-local runtime implementations."""

    def __init__(
        self,
        *,
        workflows: WorkflowCatalog,
        models: ModelCatalog,
        portfolio: ModelPortfolio,
        language_models: LanguageModelRegistry,
        production_states: tuple[WorkflowProductionState, ...] = (),
        tools: ToolCatalog | None = None,
        tool_implementations: ToolImplementationCatalog | None = None,
        judges: JudgeRotation | None = None,
        tool_data_labels: Mapping[UUID, tuple[Sensitivity, ...]] | None = None,
        refused_tool_side_effects: frozenset[SideEffect] = frozenset(),
        model_spend: ModelSpendRepository | None = None,
        budgets: BudgetRepository | None = None,
    ) -> None:
        """Compose a runtime.

        `tool_data_labels` holds the labels this instance's operator declares
        each tool implementation may be given, by implementation, and
        `refused_tool_side_effects` what it refuses tools do (ADR 0163).

        Given `model_spend`, every model the runtime's steps and judges ask
        is asked through a `SpendMeter`, which writes each call there as it
        is answered, with what it was taken to be able to cost at the
        catalog's price now and the output allowance `budgets` keeps (ADR
        0164).
        """

        self._workflows = workflows

        production_workflow_ids = tuple(
            state.specification.metadata.id for state in production_states
        )

        if len(production_workflow_ids) != len(set(production_workflow_ids)):
            raise ValueError("Runtime production states must contain unique workflow identifiers.")

        self._production_states = production_states

        self._models = models
        self._portfolio = portfolio
        self._language_models = (
            language_models
            if model_spend is None
            else metered_registry(
                language_models,
                SpendMeter(model_spend, pricing=catalog_pricing(models), budgets=budgets),
            )
        )

        self._tools = tools if tools is not None else ToolCatalog()

        self._tool_implementations = (
            tool_implementations
            if tool_implementations is not None
            else ToolImplementationCatalog()
        )

        self._tool_resolver = ToolResolver(self._tools)

        self._tool_implementation_resolver = ToolImplementationResolver(
            self._tool_implementations, tool_data_labels, refused_tool_side_effects
        )

        self._judges = judges if judges is not None else JudgeRotation()

    @property
    def workflows(self) -> WorkflowCatalog:
        """Return configured durable workflow specifications."""

        return self._workflows

    @property
    def production_states(
        self,
    ) -> tuple[WorkflowProductionState, ...]:
        """Return durable workflow states currently active in production."""

        return self._production_states

    def production_state(
        self,
        workflow_id: UUID,
    ) -> WorkflowProductionState | None:
        """Return active production state for one workflow."""

        return next(
            (
                state
                for state in self._production_states
                if state.specification.metadata.id == workflow_id
            ),
            None,
        )

    @property
    def models(self) -> ModelCatalog:
        """Return configured durable model metadata."""

        return self._models

    @property
    def language_models(self) -> LanguageModelRegistry:
        """Return executable language-model implementations, metered when spend is kept."""

        return self._language_models

    @property
    def tools(self) -> ToolCatalog:
        """Return configured durable tool definitions."""

        return self._tools

    @property
    def tool_implementations(self) -> ToolImplementationCatalog:
        """Return configured durable tool implementations."""

        return self._tool_implementations

    @property
    def tool_resolver(self) -> ToolResolver:
        """Return capability resolution over configured tools."""

        return self._tool_resolver

    @property
    def tool_implementation_resolver(
        self,
    ) -> ToolImplementationResolver:
        """Return implementation resolution over configured tools."""

        return self._tool_implementation_resolver

    @property
    def portfolio(
        self,
    ) -> ModelPortfolio:
        """Return organizational model-selection authorization."""

        return self._portfolio

    @property
    def judges(
        self,
    ) -> JudgeRotation:
        """Return the durable rotation of semantic judges."""

        return self._judges

    def outcome_evaluator(
        self,
        *,
        semantic: bool = False,
        sensitivity: Sensitivity | None = None,
    ) -> OutcomeEvaluator:
        """Return the evaluator that judges benchmark and experiment outcomes.

        Deterministic comparisons are always supported. With `semantic`, the
        judge rotation is resolved as well, and every judge must be authorized
        in the model portfolio and currently available, so a semantic benchmark
        never starts with a judge it cannot use. Without `semantic`, judges are
        not resolved, so an unusable judge never blocks deterministic work.

        A judge is sent what a case's run returned, so judging a benchmark
        labelled `sensitivity` also requires every judge to be allowed to
        receive it: for a restricted benchmark, declared to neither retain
        nor train on data (ADR 0123).

        Raises:
            JudgeUnavailableError: Semantic judging was requested and the
                rotation is empty, a judge is not authorized or not currently
                available, or a judge may not receive the benchmark's label.
        """

        if not semantic:
            return OutcomeEvaluator()

        if not self._judges.entries:
            raise JudgeUnavailableError("No semantic judges are configured.")

        models: dict[str, LanguageModel] = {}

        for identifier in self._judges.identifiers:
            entry = self._portfolio.get(identifier)

            if entry is None:
                raise JudgeUnavailableError(f"Judge model {identifier} is not authorized.")

            if not may_receive(entry.data_policy, sensitivity):
                raise JudgeUnavailableError(
                    f"Judge model {restricted_refusal(identifier, entry.data_policy)} "
                    f"{RESTRICTED_REFUSAL_HINT.format(model=identifier)}"
                )

            language_model = self._language_models.get(identifier)

            if self._models.get(identifier) is None or language_model is None:
                raise JudgeUnavailableError(f"Judge model {identifier} is not currently available.")

            models[identifier] = language_model

        return OutcomeEvaluator(
            default_comparison_evaluators(
                semantic=SemanticEvaluator(
                    rotation=self._judges,
                    models=models,
                ),
            )
        )

    def generate_step_strategies(
        self,
        step: WorkflowStepSpecification,
        *,
        sensitivity: Sensitivity | None = None,
    ) -> tuple[Strategy, ...]:
        """Return the strategies one step could run as here, in the order they are tried.

        For a run labelled `sensitivity`, those that may be given data so
        labelled come first (ADRs 0123 and 0163).

        Raises:
            WorkflowGenerationError: A tool step's tool cannot be resolved,
                or its implementation cannot be run.
        """

        return generate_step_strategies(
            step,
            self._models,
            self._language_models,
            portfolio=self._portfolio,
            tool_resolver=self._tool_resolver,
            tool_implementation_resolver=self._tool_implementation_resolver,
            sensitivity=sensitivity,
        )

    def generate_workflow_candidate(
        self,
        workflow_id: UUID,
        *,
        sensitivity: Sensitivity | None = None,
    ) -> WorkflowCandidate:
        """Generate an executable candidate for one configured workflow.

        The candidate carries the catalogued revision of the specification,
        so its signature and every run of it name the revision executed.
        For runs labelled `sensitivity`, each context prompt step runs on
        the first model it may use that may receive input so labelled, if it
        has one (ADR 0123).
        """

        specification = self._workflows.get(workflow_id)

        if specification is None:
            raise WorkflowNotConfiguredError(f"Workflow {workflow_id} is not configured.")

        return generate_workflow_candidate(
            specification=specification,
            catalog=self._models,
            registry=self._language_models,
            portfolio=self._portfolio,
            tool_resolver=self._tool_resolver,
            tool_implementation_resolver=(self._tool_implementation_resolver),
            revision=self._workflows.revision_number(workflow_id),
            sensitivity=sensitivity,
        )
