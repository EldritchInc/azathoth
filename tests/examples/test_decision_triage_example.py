"""Tests proving the checked-in decision triage workflow runs, and its guide describes it.

The workflow asks a decision model three questions about a support ticket
(ADR 0150). A stand-in decision model answers them, refusing one, as the
AI Gateway's Decisions API may.
"""

import asyncio
from pathlib import Path
from uuid import UUID

from azathoth.context import Context
from azathoth.prompting import ContextDecisionStrategySpec, PortfolioModelSelection
from azathoth.providers import (
    ChoiceAnswer,
    ChoiceProbability,
    DecisionRequest,
    DecisionResponse,
    LanguageModelRegistry,
    ModelCatalog,
    ModelMetadata,
    ModelModality,
    ModelPortfolio,
    ModelPortfolioEntry,
    PredicateAnswer,
    RefusedAnswer,
)
from azathoth.workflows import (
    WorkflowRunner,
    create_workflow_input_event,
    decode_workflow_document,
    encode_workflow_document,
    generate_workflow_candidate,
)

PROJECT_ROOT = Path(__file__).parents[2]

WORKFLOW_DOCUMENT = PROJECT_ROOT / "examples" / "workflows" / "decision-triage.json"

GUIDE = PROJECT_ROOT / "docs" / "decisions.md"

README = PROJECT_ROOT / "README.md"

EXAMPLES_README = PROJECT_ROOT / "examples" / "workflows" / "README.md"

EXAMPLES_TOUR = PROJECT_ROOT / "docs" / "examples.md"

PROMPTING_README = PROJECT_ROOT / "src" / "azathoth" / "prompting" / "README.md"

PROVIDERS_README = PROJECT_ROOT / "src" / "azathoth" / "providers" / "README.md"

WORKFLOW_ID = UUID("de000000-0000-4000-8000-000000000001")

JEV = "ai-gateway/typesafe-ai/jev"

TICKET = "The package arrived with a broken screen. I want my money back."


class TriageModel:
    """Answer the triage questions as a decision model might, refusing the urgency."""

    def __init__(self) -> None:
        self.requests: list[DecisionRequest] = []

    async def decide(
        self,
        request: DecisionRequest,
    ) -> DecisionResponse:
        """Record the request and answer it."""

        self.requests.append(request)

        return DecisionResponse(
            answers=(
                PredicateAnswer(name="damaged", probability=0.95),
                ChoiceAnswer(
                    name="queue",
                    choice="shipping",
                    confidence=0.81,
                    probabilities=(
                        ChoiceProbability(value="billing", probability=0.17),
                        ChoiceProbability(value="shipping", probability=0.81),
                        ChoiceProbability(value="technical", probability=0.02),
                    ),
                ),
                RefusedAnswer(name="urgency"),
            ),
            provider="ai-gateway",
            model="typesafe-ai/jev",
            prompt_tokens=96,
            completion_tokens=0,
            total_tokens=96,
            latency_ms=40,
            estimated_cost_usd=0.0000096,
            cost_basis="billed",
        )


def text(
    path: Path,
) -> str:
    """Return a document's text, its lines joined."""

    return " ".join(path.read_text(encoding="utf-8").split())


def test_the_example_is_a_canonical_workflow_document_of_one_decision_step() -> None:
    document = WORKFLOW_DOCUMENT.read_text(encoding="utf-8")
    workflow = decode_workflow_document(document)

    assert encode_workflow_document(workflow).strip() == document.strip()
    assert workflow.metadata.id == WORKFLOW_ID

    (step,) = workflow.steps

    assert isinstance(step.specification, ContextDecisionStrategySpec)
    assert isinstance(step.specification.model_selection, PortfolioModelSelection)
    assert [question.name for question in step.specification.questions] == [
        "damaged",
        "queue",
        "urgency",
    ]


def test_the_example_runs_and_a_refused_question_still_binds() -> None:
    workflow = decode_workflow_document(WORKFLOW_DOCUMENT.read_text(encoding="utf-8"))
    model = TriageModel()
    catalog = ModelCatalog(
        models=(
            ModelMetadata(
                provider="ai-gateway",
                model="typesafe-ai/jev",
                display_name="Jev",
                output_modalities=frozenset({ModelModality.DECISION}),
            ),
        )
    )
    candidate = generate_workflow_candidate(
        specification=workflow,
        catalog=catalog,
        registry=LanguageModelRegistry(decision_models={JEV: model}),
        portfolio=ModelPortfolio(
            entries=(ModelPortfolioEntry(provider="ai-gateway", model="typesafe-ai/jev"),)
        ),
    )

    run = asyncio.run(
        WorkflowRunner().run(
            candidate,
            Context(events=(create_workflow_input_event(TICKET, producer="test"),)),
        )
    )

    (step,) = run.steps
    values = {value.name: value.value for value in step.values}

    assert [request.text for request in model.requests] == [f"Support ticket:\n\n{TICKET}"]
    assert values["queue"] == "shipping"
    assert values["damaged"] == 0.95
    assert values["urgency"] is None
    assert values["answers"] == {
        "damaged": {"refused": False, "probability": 0.95},
        "queue": {
            "refused": False,
            "choice": "shipping",
            "confidence": 0.81,
            "probabilities": {"billing": 0.17, "shipping": 0.81, "technical": 0.02},
        },
        "urgency": {"refused": True, "score": None, "confidence": None, "probabilities": {}},
    }


def test_the_guide_explains_decision_steps_on_jev() -> None:
    guide = text(GUIDE)

    for name in (
        "`AI_GATEWAY_API_KEY`",
        "ai-gateway/typesafe-ai/jev",
        "`decision`",
        "predicate",
        "choice",
        "score",
        '"refused": true',
        "examples/workflows/decision-triage.json",
        "de000000-0000-4000-8000-000000000001",
        "ADR 0150",
    ):
        assert name in guide, name


def test_the_guide_and_the_example_are_listed_where_readers_look() -> None:
    assert "](https://github.com/EldritchInc/azathoth/blob/main/docs/decisions.md)" in text(README)
    assert "decision-triage.json" in text(EXAMPLES_README)
    assert "decision-triage.json" in text(EXAMPLES_TOUR)


def test_the_package_readmes_describe_decisions() -> None:
    prompting = text(PROMPTING_README)
    providers = text(PROVIDERS_README)

    for name in (
        "## Decision Steps",
        "`ContextDecisionStrategySpec`",
        "`ContextDecisionStrategy`",
        "`generate_context_decision_candidates`",
        "`TEMPLATED_SPECIFICATIONS`",
        "`azathoth.prompting.kinds`",
        "ADR 0150",
    ):
        assert name in prompting, name

    for name in (
        "## Decision Models",
        "`DecisionModel`",
        "`DecisionRequest`",
        "`DecisionResponse`",
        "`AIGatewayDecisionModel`",
        "`get_decision`",
        "`decision`",
        "/decisions",
        "ADR 0150",
    ):
        assert name in providers, name
