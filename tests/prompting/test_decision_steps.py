"""Tests for decision steps: their specification, candidates and strategy (ADR 0150)."""

import asyncio
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.context import Context, LineageRun, LineageStep, StepLineage, running_step
from azathoth.prompting import (
    PROMPT_SPECIFICATIONS,
    ContextDecisionStrategy,
    ContextDecisionStrategySpec,
    ContextPromptStrategySpec,
    FixedModelSelection,
    ModelBinding,
    ModelBindingMismatchError,
    PortfolioModelSelection,
    PromptBinding,
    PromptInputBinding,
    PromptStrategySpec,
    PromptTemplate,
    RestrictedInputRefusedError,
    generate_context_decision_candidates,
)
from azathoth.providers import (
    ChoiceQuestion,
    DecisionChoice,
    DecisionLevel,
    DecisionRequest,
    DecisionResponse,
    DeterministicDecisionModel,
    DeterministicLanguageModel,
    LanguageModelRegistry,
    ModelCatalog,
    ModelMetadata,
    ModelModality,
    ModelPortfolio,
    ModelPortfolioEntry,
    ModelRequirements,
    PredicateQuestion,
    Prompt,
    ScoreQuestion,
)
from azathoth.sensitivity import PRIVATE_DATA_POLICY, Sensitivity
from azathoth.strategies import StrategyMetadata
from azathoth.workflows import (
    WorkflowStepSpecification,
    create_workflow_input_event,
)

STRATEGY_ID = UUID("d5000000-0000-4000-8000-000000000001")

STEP_ID = UUID("d5000000-0000-4000-8000-000000000002")

JEV = "ai-gateway/typesafe-ai/jev"

LUNA = "ai-gateway/openai/gpt-6-luna-decisions"

SONNET = "ai-gateway/anthropic/claude-sonnet-5"

DECISIONS = ModelRequirements(required_output_modalities=frozenset({ModelModality.DECISION}))

METADATA = StrategyMetadata(
    id=STRATEGY_ID,
    name="Triage ticket",
    description="Decide how to handle one support ticket.",
    version="1.0.0",
)

TEMPLATE = PromptTemplate(
    text="Ticket: {ticket}",
    bindings=(
        PromptBinding(
            variable_name="ticket",
            event_type="workflow.input.received",
            field_name="input",
        ),
    ),
)

QUESTIONS = (
    PredicateQuestion(name="damaged", instructions="Does the customer report a damaged item?"),
    ChoiceQuestion(
        name="queue",
        instructions="Which team should handle this ticket?",
        choices=(DecisionChoice(value="billing"), DecisionChoice(value="shipping")),
    ),
    ScoreQuestion(
        name="urgency",
        instructions="How urgent is this ticket?",
        levels=(DecisionLevel(label="low"), DecisionLevel(label="high")),
    ),
)

TICKET = "The package arrived with a broken screen. I want my money back."

CONTEXT = Context(events=(create_workflow_input_event(TICKET, producer="test"),))


def specification(
    **fields: Any,
) -> ContextDecisionStrategySpec:
    """Return a decision step's specification, selecting a decision model from the portfolio."""

    return ContextDecisionStrategySpec(
        **{
            "metadata": METADATA,
            "template": TEMPLATE,
            "questions": QUESTIONS,
            "model_selection": PortfolioModelSelection(requirements=DECISIONS),
            **fields,
        }
    )


def decision_model(
    identifier: str,
) -> ModelMetadata:
    """Return a decision model's catalog entry."""

    provider, model = identifier.split("/", 1)

    return ModelMetadata(
        provider=provider,
        model=model,
        display_name=model,
        output_modalities=frozenset({ModelModality.DECISION}),
    )


def language_model(
    identifier: str,
) -> ModelMetadata:
    """Return a language model's catalog entry."""

    provider, model = identifier.split("/", 1)

    return ModelMetadata(provider=provider, model=model, display_name=model)


CATALOG = ModelCatalog(models=(decision_model(JEV), decision_model(LUNA), language_model(SONNET)))

REGISTRY = LanguageModelRegistry(
    models={
        SONNET: DeterministicLanguageModel(provider="ai-gateway", model="anthropic/claude-sonnet-5")
    },
    decision_models={
        JEV: DeterministicDecisionModel(provider="ai-gateway", model="typesafe-ai/jev"),
        LUNA: DeterministicDecisionModel(
            provider="ai-gateway", model="openai/gpt-6-luna-decisions"
        ),
    },
)


def portfolio(
    *entries: ModelPortfolioEntry,
) -> ModelPortfolio:
    """Return a portfolio authorizing every model of the catalog, or the entries given."""

    return ModelPortfolio(
        entries=entries
        or tuple(
            ModelPortfolioEntry(provider=model.provider, model=model.model)
            for model in CATALOG.models
        )
    )


def strategy(
    model: Any = None,
    *,
    binding: str | None = JEV,
    data_policy: Any = None,
    template: PromptTemplate = TEMPLATE,
) -> ContextDecisionStrategy:
    """Return a decision strategy asking Jev, or the model given."""

    return ContextDecisionStrategy(
        metadata=METADATA,
        template=template,
        questions=QUESTIONS,
        decision_model=model
        if model is not None
        else DeterministicDecisionModel(provider="ai-gateway", model="typesafe-ai/jev"),
        model_binding=ModelBinding(identifier=binding) if binding is not None else None,
        data_policy=data_policy,
    )


class RecordingDecisionModel:
    """A decision model that records each request it is sent."""

    def __init__(self) -> None:
        self.requests: list[DecisionRequest] = []
        self._model = DeterministicDecisionModel(provider="ai-gateway", model="typesafe-ai/jev")

    async def decide(
        self,
        request: DecisionRequest,
    ) -> DecisionResponse:
        """Record the request and answer it with certainty."""

        self.requests.append(request)

        return await self._model.decide(request)


#
# The specification
#


def test_a_decision_step_is_a_prompt_backed_specification() -> None:
    assert isinstance(specification(), PROMPT_SPECIFICATIONS)


def test_a_decision_step_must_require_decision_output_of_the_portfolio() -> None:
    with pytest.raises(ValidationError, match="must require decision output"):
        specification(model_selection=PortfolioModelSelection(requirements=ModelRequirements()))

    fixed = specification(
        model_selection=FixedModelSelection(provider="ai-gateway", model="typesafe-ai/jev")
    )

    assert isinstance(fixed.model_selection, FixedModelSelection)


def test_a_decision_step_asks_at_least_one_question_and_names_each_once() -> None:
    with pytest.raises(ValidationError):
        specification(questions=())

    with pytest.raises(ValidationError, match="name of its own"):
        specification(questions=(QUESTIONS[0], QUESTIONS[0]))


@pytest.mark.parametrize("kind", [PromptStrategySpec, ContextPromptStrategySpec])
def test_a_prompt_step_cannot_require_decision_output(
    kind: type[PromptStrategySpec] | type[ContextPromptStrategySpec],
) -> None:
    fields: dict[str, Any] = (
        {"prompt": Prompt(text="Classify this.")}
        if kind is PromptStrategySpec
        else {"template": TEMPLATE}
    )

    with pytest.raises(ValidationError, match="only a decision step takes"):
        kind(
            metadata=METADATA,
            model_selection=PortfolioModelSelection(requirements=DECISIONS),
            **fields,
        )


def step_document(
    strategy_specification: dict[str, Any],
    **fields: Any,
) -> dict[str, Any]:
    """Return one workflow step's document."""

    return {"id": str(STEP_ID), "specification": strategy_specification, **fields}


def test_a_decision_step_is_read_from_its_document_and_written_back_the_same() -> None:
    written = WorkflowStepSpecification(id=STEP_ID, specification=specification()).model_dump(
        mode="json"
    )

    read = WorkflowStepSpecification.model_validate(written)

    assert isinstance(read.specification, ContextDecisionStrategySpec)
    assert read.specification == specification()
    assert read.model_dump(mode="json") == written
    assert written["specification"]["questions"][1] == {
        "name": "queue",
        "instructions": "Which team should handle this ticket?",
        "type": "choice",
        "choices": [{"value": "billing"}, {"value": "shipping"}],
    }


def test_a_prompt_steps_document_is_still_read_as_a_prompt_step() -> None:
    prompt_step = ContextPromptStrategySpec(
        metadata=METADATA,
        template=TEMPLATE,
        model_selection=PortfolioModelSelection(requirements=ModelRequirements()),
    )
    written = WorkflowStepSpecification(id=STEP_ID, specification=prompt_step).model_dump(
        mode="json"
    )

    read = WorkflowStepSpecification.model_validate(written)

    assert type(read.specification) is ContextPromptStrategySpec
    assert read.model_dump(mode="json") == written


def test_a_decision_steps_input_bindings_must_name_declared_inputs() -> None:
    bound = PromptTemplate(
        text="Ticket: {ticket}",
        bindings=(PromptInputBinding(variable_name="ticket", input_name="ticket"),),
    )

    with pytest.raises(ValidationError, match="does not declare"):
        WorkflowStepSpecification(id=STEP_ID, specification=specification(template=bound))


#
# Candidates
#


def test_a_decision_step_is_offered_only_the_decision_models_of_the_portfolio() -> None:
    candidates = generate_context_decision_candidates(
        specification(), CATALOG, REGISTRY, portfolio=portfolio()
    )

    assert [
        candidate.model_binding.identifier for candidate in candidates if candidate.model_binding
    ] == [
        JEV,
        LUNA,
    ]
    assert all(isinstance(candidate, ContextDecisionStrategy) for candidate in candidates)
    assert candidates[0].metadata.name == f"Triage ticket [{JEV}]"
    assert candidates[0].questions == QUESTIONS


def test_a_decision_step_is_offered_no_model_outside_the_portfolio() -> None:
    candidates = generate_context_decision_candidates(
        specification(),
        CATALOG,
        REGISTRY,
        portfolio=portfolio(ModelPortfolioEntry(provider="ai-gateway", model="typesafe-ai/jev")),
    )

    assert [
        candidate.model_binding.identifier for candidate in candidates if candidate.model_binding
    ] == [JEV]


def test_a_fixed_decision_step_is_offered_its_model_only_when_it_decides() -> None:
    fixed = specification(
        model_selection=FixedModelSelection(provider="ai-gateway", model="typesafe-ai/jev")
    )
    wrong_kind = specification(
        model_selection=FixedModelSelection(
            provider="ai-gateway", model="anthropic/claude-sonnet-5"
        )
    )

    assert (
        len(generate_context_decision_candidates(fixed, CATALOG, REGISTRY, portfolio=portfolio()))
        == 1
    )
    assert (
        generate_context_decision_candidates(wrong_kind, CATALOG, REGISTRY, portfolio=portfolio())
        == ()
    )


def test_a_restricted_run_is_offered_models_that_may_receive_it_first() -> None:
    candidates = generate_context_decision_candidates(
        specification(),
        CATALOG,
        REGISTRY,
        portfolio=portfolio(
            ModelPortfolioEntry(provider="ai-gateway", model="typesafe-ai/jev"),
            ModelPortfolioEntry(
                provider="ai-gateway",
                model="openai/gpt-6-luna-decisions",
                data_policy=PRIVATE_DATA_POLICY,
            ),
        ),
        sensitivity=Sensitivity.RESTRICTED,
    )

    assert [
        candidate.model_binding.identifier for candidate in candidates if candidate.model_binding
    ] == [
        LUNA,
        JEV,
    ]


#
# Running
#


def test_a_decision_step_asks_its_questions_of_the_rendered_input() -> None:
    model = RecordingDecisionModel()

    outcome = asyncio.run(strategy(model).run(CONTEXT))

    assert model.requests == [DecisionRequest(text=f"Ticket: {TICKET}", questions=QUESTIONS)]
    assert outcome.output == {
        "damaged": {"refused": False, "probability": 1.0},
        "queue": {
            "refused": False,
            "choice": "billing",
            "confidence": 1.0,
            "probabilities": {"billing": 1.0, "shipping": 0.0},
        },
        "urgency": {
            "refused": False,
            "score": 0.0,
            "confidence": 1.0,
            "probabilities": {"low": 1.0, "high": 0.0},
        },
    }
    assert [(resource.kind, resource.identifier) for resource in outcome.resources] == [
        ("model", JEV)
    ]
    assert outcome.metrics is not None
    assert (outcome.metrics.provider, outcome.metrics.model) == ("ai-gateway", "typesafe-ai/jev")
    assert outcome.metrics.prompt_tokens == len(f"Ticket: {TICKET}".split())
    assert (outcome.metrics.estimated_cost_usd, outcome.metrics.cost_basis) == (0.0, "billed")


def test_answers_from_another_model_are_refused() -> None:
    with pytest.raises(ModelBindingMismatchError):
        asyncio.run(strategy(binding=LUNA).run(CONTEXT))


def restricted() -> StepLineage:
    """Return the lineage of a step of a restricted run."""

    return StepLineage(
        step=LineageStep(workflow_id=UUID(int=10), run_id=UUID(int=11), step_id=STEP_ID, attempt=1),
        depth=0,
        root=LineageRun(workflow_id=UUID(int=10), run_id=UUID(int=11)),
        sensitivity=Sensitivity.RESTRICTED,
    )


def test_a_restricted_steps_input_reaches_only_a_model_that_may_receive_it() -> None:
    model = RecordingDecisionModel()

    async def run(target: ContextDecisionStrategy) -> object:
        with running_step(restricted()):
            return (await target.run(CONTEXT)).output

    with pytest.raises(RestrictedInputRefusedError, match=f"Step {STEP_ID} sent nothing"):
        asyncio.run(run(strategy(model)))

    assert model.requests == []

    asyncio.run(run(strategy(model, data_policy=PRIVATE_DATA_POLICY)))

    assert len(model.requests) == 1
