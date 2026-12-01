"""Tests that a decision step is generated, run, substituted, rebuilt and promoted (ADR 0150).

Each place the core handles a prompt-backed step handles a decision step,
among decision models only.
"""

import asyncio
from uuid import UUID

import pytest

from azathoth.api.running import _step_kind
from azathoth.cli.workflow_configuration import _step_type
from azathoth.context import Context
from azathoth.optimization import generate_model_substitutions
from azathoth.prompting import (
    ContextDecisionStrategy,
    ContextDecisionStrategySpec,
    ContextPromptStrategySpec,
    FixedModelSelection,
    ModelBinding,
    PortfolioModelSelection,
    PromptInputBinding,
    PromptTemplate,
    bound_model,
    strategy_model,
)
from azathoth.providers import (
    ChoiceQuestion,
    DecisionChoice,
    DeterministicDecisionModel,
    DeterministicLanguageModel,
    LanguageModelRegistry,
    ModelCatalog,
    ModelMetadata,
    ModelModality,
    ModelPortfolio,
    ModelPortfolioEntry,
    ModelPricing,
    ModelRequirements,
    PredicateQuestion,
)
from azathoth.sensitivity import PRIVATE_DATA_POLICY, Sensitivity
from azathoth.strategies import StrategyMetadata
from azathoth.workflows import (
    WorkflowCandidate,
    WorkflowContextReference,
    WorkflowGenerationError,
    WorkflowInputBinding,
    WorkflowMetadata,
    WorkflowProductionModelSubstitution,
    WorkflowProductionState,
    WorkflowRunner,
    WorkflowSpecification,
    WorkflowStepSpecification,
    WorkflowValueBinding,
    WorkflowValueReference,
    create_workflow_input_event,
    generate_step_strategies,
    generate_workflow_candidate,
    materialize_workflow_candidate,
    rebuild_workflow_candidate,
    resolve_production_model_selection,
)

WORKFLOW_ID = UUID("d6000000-0000-4000-8000-000000000001")

STEP_ID = UUID("d6000000-0000-4000-8000-000000000011")

STRATEGY_ID = UUID("d6000000-0000-4000-8000-000000000021")

JEV = FixedModelSelection(provider="ai-gateway", model="typesafe-ai/jev")

LUNA = FixedModelSelection(provider="ai-gateway", model="openai/gpt-6-luna-decisions")

SONNET = FixedModelSelection(provider="ai-gateway", model="anthropic/claude-sonnet-5")

DECISIONS = ModelRequirements(required_output_modalities=frozenset({ModelModality.DECISION}))

TICKET = "The package arrived with a broken screen. I want my money back."


def triage(
    selection: FixedModelSelection | None = None,
) -> WorkflowSpecification:
    """Return a workflow of one decision step whose result is the queue it chose.

    The step selects a decision model from the portfolio, or the one given.
    """

    return WorkflowSpecification(
        metadata=WorkflowMetadata(
            id=WORKFLOW_ID,
            name="ticket triage",
            description="Decide which team handles a ticket.",
            version="1.0.0",
        ),
        steps=(
            WorkflowStepSpecification(
                id=STEP_ID,
                specification=ContextDecisionStrategySpec(
                    metadata=StrategyMetadata(
                        id=STRATEGY_ID,
                        name="triage",
                        description="Triage one ticket.",
                        version="1.0.0",
                    ),
                    template=PromptTemplate(
                        text="Ticket: {ticket}",
                        bindings=(PromptInputBinding(variable_name="ticket", input_name="ticket"),),
                    ),
                    questions=(
                        PredicateQuestion(name="damaged", instructions="Is the item damaged?"),
                        ChoiceQuestion(
                            name="queue",
                            instructions="Which team should handle this ticket?",
                            choices=(
                                DecisionChoice(value="shipping"),
                                DecisionChoice(value="billing"),
                            ),
                        ),
                    ),
                    model_selection=selection or PortfolioModelSelection(requirements=DECISIONS),
                ),
                inputs=(
                    WorkflowInputBinding(
                        name="ticket",
                        source=WorkflowContextReference(
                            event_type="workflow.input.received",
                            field_name="input",
                        ),
                    ),
                ),
                outputs=(
                    WorkflowValueBinding(name="queue", path=("queue", "choice")),
                    WorkflowValueBinding(name="damaged", path=("damaged", "probability")),
                ),
                confidence="damaged",
            ),
        ),
        result=WorkflowValueReference(producer_step_id=STEP_ID, name="queue"),
    )


def decision_model(
    selection: FixedModelSelection,
    price: float,
) -> ModelMetadata:
    """Return a decision model's catalog entry at a price per million input tokens."""

    return ModelMetadata(
        provider=selection.provider,
        model=selection.model,
        display_name=selection.model,
        output_modalities=frozenset({ModelModality.DECISION}),
        pricing=ModelPricing(input_usd_per_million_tokens=price, output_usd_per_million_tokens=0.0),
    )


CATALOG = ModelCatalog(
    models=(
        decision_model(LUNA, 0.5),
        decision_model(JEV, 0.04),
        ModelMetadata(
            provider=SONNET.provider,
            model=SONNET.model,
            display_name="Claude Sonnet 5",
            pricing=ModelPricing(
                input_usd_per_million_tokens=0.01, output_usd_per_million_tokens=0.01
            ),
        ),
    )
)

REGISTRY = LanguageModelRegistry(
    models={
        SONNET.identifier: DeterministicLanguageModel(provider=SONNET.provider, model=SONNET.model)
    },
    decision_models={
        selection.identifier: DeterministicDecisionModel(
            provider=selection.provider, model=selection.model
        )
        for selection in (JEV, LUNA)
    },
)

PORTFOLIO = ModelPortfolio(
    entries=tuple(
        ModelPortfolioEntry(provider=model.provider, model=model.model) for model in CATALOG.models
    )
)


def candidate_of(
    workflow: WorkflowSpecification,
    catalog: ModelCatalog = CATALOG,
) -> WorkflowCandidate:
    """Return the candidate generated for revision 1 of a workflow from the whole portfolio."""

    return generate_workflow_candidate(
        specification=workflow,
        catalog=catalog,
        registry=REGISTRY,
        portfolio=PORTFOLIO,
        revision=1,
    )


def model_of(
    candidate: WorkflowCandidate,
) -> str | None:
    """Return the model a candidate's one step runs on."""

    (step,) = candidate.steps

    return strategy_model(step.strategy)


#
# Generation and running
#


def test_a_decision_step_is_generated_on_the_portfolios_first_decision_model() -> None:
    candidate = candidate_of(triage())

    (step,) = candidate.steps

    assert isinstance(step.strategy, ContextDecisionStrategy)
    assert model_of(candidate) == LUNA.identifier


def test_a_decision_steps_strategies_are_its_decision_models_never_a_language_model() -> None:
    (step,) = triage().steps

    strategies = generate_step_strategies(step, CATALOG, REGISTRY, portfolio=PORTFOLIO)

    assert [strategy_model(strategy) for strategy in strategies] == [
        LUNA.identifier,
        JEV.identifier,
    ]


def test_a_decision_step_with_no_decision_model_says_so() -> None:
    only_sonnet = ModelCatalog(models=(CATALOG.models[2],))

    with pytest.raises(WorkflowGenerationError, match="No executable decision candidate"):
        candidate_of(triage(), only_sonnet)


def test_a_decision_steps_answers_bind_by_path_and_give_the_steps_confidence() -> None:
    run = asyncio.run(
        WorkflowRunner().run(
            candidate_of(triage()),
            Context(events=(create_workflow_input_event(TICKET, producer="test"),)),
        )
    )

    (step,) = run.steps

    assert {value.name: value.value for value in step.values} == {
        "queue": "shipping",
        "damaged": 1.0,
    }
    assert step.confidence == 1.0
    assert step.execution is not None
    assert step.execution.metrics is not None
    assert step.execution.metrics.model == LUNA.model


#
# Optimization, rebuilding and promotion
#


def test_a_decision_step_is_substituted_only_by_cheaper_decision_models() -> None:
    substitutions = generate_model_substitutions(
        specification=triage(),
        candidate=candidate_of(triage()),
        catalog=CATALOG,
        portfolio=PORTFOLIO,
        registry=REGISTRY,
    )

    assert [model_of(substitution) for substitution in substitutions] == [JEV.identifier]


def test_a_restricted_decision_step_is_substituted_only_by_a_model_that_may_receive_it() -> None:
    portfolio = ModelPortfolio(
        entries=(
            ModelPortfolioEntry(provider=LUNA.provider, model=LUNA.model),
            ModelPortfolioEntry(provider=JEV.provider, model=JEV.model),
        )
    )

    substitutions = generate_model_substitutions(
        specification=triage(),
        candidate=candidate_of(triage()),
        catalog=CATALOG,
        portfolio=portfolio,
        registry=REGISTRY,
        sensitivity=Sensitivity.RESTRICTED,
    )

    assert substitutions == ()


def test_a_decision_step_is_rebuilt_from_its_signature() -> None:
    configured = candidate_of(triage())
    (substitution,) = generate_model_substitutions(
        specification=triage(),
        candidate=configured,
        catalog=CATALOG,
        portfolio=PORTFOLIO,
        registry=REGISTRY,
    )

    rebuilt = rebuild_workflow_candidate(
        specification=triage(),
        configured=configured,
        signature=substitution.signature,
        catalog=CATALOG,
        registry=REGISTRY,
        portfolio=PORTFOLIO,
    )

    assert model_of(rebuilt) == JEV.identifier


def test_a_promoted_decision_step_is_pinned_to_the_model_it_ran_on() -> None:
    promoted = materialize_workflow_candidate(
        specification=triage(), candidate=candidate_of(triage())
    )

    (step,) = promoted.steps

    assert isinstance(step.specification, ContextDecisionStrategySpec)
    assert step.specification.model_selection == LUNA
    assert step.specification.questions[1].name == "queue"


def test_a_decision_steps_strategy_must_be_a_decision_strategy() -> None:
    (step,) = triage().steps
    (generated,) = candidate_of(triage()).steps
    (language,) = candidate_of(
        WorkflowSpecification(
            metadata=triage().metadata,
            steps=(
                WorkflowStepSpecification(
                    id=STEP_ID,
                    specification=ContextPromptStrategySpec(
                        metadata=StrategyMetadata(
                            id=STRATEGY_ID,
                            name="classify",
                            description="Classify one ticket.",
                            version="1.0.0",
                        ),
                        template=PromptTemplate(text="Classify this ticket."),
                        model_selection=SONNET,
                    ),
                ),
            ),
        )
    ).steps

    assert isinstance(step.specification, ContextDecisionStrategySpec)
    assert bound_model(step.specification, generated.strategy) == ModelBinding(
        identifier=LUNA.identifier
    )

    with pytest.raises(
        ValueError, match="Decision workflow steps must use ContextDecisionStrategy"
    ):
        bound_model(step.specification, language.strategy)


#
# Production
#


def production(
    *substitutes: FixedModelSelection,
) -> WorkflowProductionState:
    """Return production state pinning the decision step to Luna."""

    return WorkflowProductionState(
        specification=triage(LUNA),
        model_substitutions=(
            (WorkflowProductionModelSubstitution(step_id=STEP_ID, substitutes=substitutes),)
            if substitutes
            else ()
        ),
    )


def test_production_resolves_a_decision_steps_pinned_decision_model() -> None:
    assert (
        resolve_production_model_selection(
            state=production(JEV), step_id=STEP_ID, catalog=CATALOG, registry=REGISTRY
        )
        == LUNA
    )


def test_production_falls_back_to_a_decision_substitute_and_never_a_language_model() -> None:
    without_luna = LanguageModelRegistry(
        models={SONNET.identifier: DeterministicLanguageModel()},
        decision_models={JEV.identifier: DeterministicDecisionModel()},
    )

    assert (
        resolve_production_model_selection(
            state=production(SONNET, JEV), step_id=STEP_ID, catalog=CATALOG, registry=without_luna
        )
        == JEV
    )


def test_a_restricted_production_decision_prefers_a_model_that_may_receive_it() -> None:
    portfolio = ModelPortfolio(
        entries=(
            ModelPortfolioEntry(provider=LUNA.provider, model=LUNA.model),
            ModelPortfolioEntry(
                provider=JEV.provider, model=JEV.model, data_policy=PRIVATE_DATA_POLICY
            ),
        )
    )

    assert (
        resolve_production_model_selection(
            state=production(JEV),
            step_id=STEP_ID,
            catalog=CATALOG,
            registry=REGISTRY,
            portfolio=portfolio,
            sensitivity=Sensitivity.RESTRICTED,
        )
        == JEV
    )


#
# How a decision step is named
#


def test_a_decision_step_is_named_a_decision_by_the_api_and_the_command_line() -> None:
    (step,) = triage().steps

    assert _step_kind(step) == "decision"
    assert _step_type(step.specification) == "decision"
