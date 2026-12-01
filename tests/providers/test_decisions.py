"""Tests for decision models: typed questions, their answers, and what they cost (ADR 0150)."""

import asyncio
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from azathoth.providers import (
    MAXIMUM_CHOICES,
    ChoiceAnswer,
    ChoiceQuestion,
    DecisionAnswer,
    DecisionChoice,
    DecisionLevel,
    DecisionModel,
    DecisionQuestion,
    DecisionRequest,
    DecisionResponse,
    DeterministicDecisionModel,
    PredicateAnswer,
    PredicateQuestion,
    RefusedAnswer,
    ScoreAnswer,
    ScoreQuestion,
    choice_key,
)

QUESTIONS: TypeAdapter[DecisionQuestion] = TypeAdapter(DecisionQuestion)

ANSWERS: TypeAdapter[DecisionAnswer] = TypeAdapter(DecisionAnswer)

DAMAGED = PredicateQuestion(name="damaged", instructions="Does the customer report damage?")

QUEUE = ChoiceQuestion(
    name="queue",
    instructions="Which team should handle this ticket?",
    choices=(
        DecisionChoice(value="billing", description="Refunds and payments"),
        DecisionChoice(value="shipping", description="Delivery and damaged items"),
    ),
)

URGENCY = ScoreQuestion(
    name="urgency",
    instructions="How urgent is this ticket?",
    levels=(DecisionLevel(label="low"), DecisionLevel(label="medium"), DecisionLevel(label="high")),
)

TICKET = "The package arrived with a broken screen. I want my money back."


def response(
    *answers: Any,
    **fields: Any,
) -> DecisionResponse:
    """Return a response of the given answers, as a provider's would be read."""

    return DecisionResponse.model_validate(
        {
            "answers": answers,
            "provider": "ai-gateway",
            "model": "typesafe-ai/jev",
            "prompt_tokens": 96,
            "completion_tokens": 0,
            "total_tokens": 96,
            "latency_ms": 120,
            "estimated_cost_usd": 0.0000096,
            "cost_basis": "billed",
            **fields,
        }
    )


#
# Questions
#


def test_questions_are_read_by_their_type() -> None:
    assert (
        QUESTIONS.validate_python(
            {
                "type": "predicate",
                "name": "damaged",
                "instructions": "Does the customer report damage?",
            }
        )
        == DAMAGED
    )
    assert isinstance(
        QUESTIONS.validate_python(
            {
                "type": "choice",
                "name": "queue",
                "instructions": "Which team?",
                "choices": [{"value": "billing"}, {"value": True}],
            }
        ),
        ChoiceQuestion,
    )
    assert isinstance(
        QUESTIONS.validate_python(
            {
                "type": "score",
                "name": "urgency",
                "instructions": "How urgent?",
                "levels": [{"label": "low"}, {"label": "high"}],
            }
        ),
        ScoreQuestion,
    )


@pytest.mark.parametrize(
    "question",
    [
        pytest.param({"type": "box", "name": "x", "instructions": "Where?"}, id="unknown type"),
        pytest.param({"type": "predicate", "name": "", "instructions": "Is it?"}, id="no name"),
        pytest.param({"type": "predicate", "name": "x", "instructions": ""}, id="no instructions"),
        pytest.param(
            {"type": "predicate", "name": "x", "instructions": "Is it?", "criteria": {}},
            id="unknown field",
        ),
        pytest.param(
            {"type": "choice", "name": "x", "instructions": "Which?", "choices": []},
            id="no choices",
        ),
        pytest.param(
            {
                "type": "choice",
                "name": "x",
                "instructions": "Which?",
                "choices": [{"value": str(n)} for n in range(MAXIMUM_CHOICES + 1)],
            },
            id="too many choices",
        ),
        pytest.param(
            {
                "type": "choice",
                "name": "x",
                "instructions": "Which?",
                "choices": [{"value": "a"}, {"value": "a"}],
            },
            id="a value twice",
        ),
        pytest.param(
            {
                "type": "choice",
                "name": "x",
                "instructions": "Which?",
                "choices": [{"value": True}, {"value": "true"}],
            },
            id="a string and a boolean of one text",
        ),
        pytest.param(
            {
                "type": "choice",
                "name": "x",
                "instructions": "Which?",
                "choices": [{"value": 1}],
            },
            id="a number",
        ),
        pytest.param(
            {"type": "score", "name": "x", "instructions": "How?", "levels": [{"label": "one"}]},
            id="one level",
        ),
        pytest.param(
            {
                "type": "score",
                "name": "x",
                "instructions": "How?",
                "levels": [{"label": str(n)} for n in range(11)],
            },
            id="eleven levels",
        ),
        pytest.param(
            {
                "type": "score",
                "name": "x",
                "instructions": "How?",
                "levels": [{"label": "low"}, {"label": "low"}],
            },
            id="a label twice",
        ),
    ],
)
def test_a_question_outside_the_apis_limits_is_refused(
    question: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        QUESTIONS.validate_python(question)


def test_a_request_asks_at_least_one_question_and_names_each_once() -> None:
    DecisionRequest(text=TICKET, questions=(DAMAGED, QUEUE, URGENCY))

    with pytest.raises(ValidationError):
        DecisionRequest(text=TICKET, questions=())

    with pytest.raises(ValidationError, match="name of its own"):
        DecisionRequest(text=TICKET, questions=(DAMAGED, DAMAGED))

    with pytest.raises(ValidationError):
        DecisionRequest(text="", questions=(DAMAGED,))


def test_a_request_may_carry_a_json_object_beside_its_text() -> None:
    request = DecisionRequest(
        text="Review this order.",
        data={"order": {"id": "A-1", "total": 42.5}},
        questions=(DAMAGED,),
    )

    assert request.data == {"order": {"id": "A-1", "total": 42.5}}


def test_a_choice_is_keyed_by_its_text_and_a_boolean_as_true_or_false() -> None:
    assert (choice_key("billing"), choice_key(True), choice_key(False)) == (
        "billing",
        "true",
        "false",
    )


#
# Answers
#


def test_answers_are_read_by_their_type_and_a_refusal_is_one() -> None:
    assert isinstance(
        ANSWERS.validate_python({"type": "predicate", "name": "damaged", "probability": 0.95}),
        PredicateAnswer,
    )
    assert isinstance(
        ANSWERS.validate_python(
            {
                "type": "choice",
                "name": "queue",
                "choice": "shipping",
                "confidence": 0.81,
                "probabilities": [
                    {"value": "billing", "probability": 0.19},
                    {"value": "shipping", "probability": 0.81},
                ],
            }
        ),
        ChoiceAnswer,
    )
    assert isinstance(
        ANSWERS.validate_python({"type": "score", "name": "urgency", "score": 1.3}),
        ScoreAnswer,
    )
    assert ANSWERS.validate_python({"type": "refusal", "name": "urgency"}) == RefusedAnswer(
        name="urgency"
    )


@pytest.mark.parametrize(
    "answer",
    [
        {"type": "predicate", "name": "x", "probability": 1.5},
        {"type": "predicate", "name": "x", "probability": -0.1},
        {"type": "score", "name": "x", "score": -1.0},
        {"type": "choice", "name": "x", "choice": "a", "confidence": 2.0},
    ],
)
def test_a_probability_is_between_0_and_1_and_a_score_is_not_negative(
    answer: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        ANSWERS.validate_python(answer)


def test_answers_become_one_object_keyed_by_question_name() -> None:
    answered = response(
        {"type": "predicate", "name": "damaged", "probability": 0.95},
        {
            "type": "choice",
            "name": "queue",
            "choice": "shipping",
            "confidence": 0.81,
            "probabilities": [
                {"value": "billing", "probability": 0.19},
                {"value": "shipping", "probability": 0.81},
            ],
        },
        {
            "type": "score",
            "name": "urgency",
            "score": 1.3,
            "confidence": 0.62,
            "probabilities": [
                {"value": 0, "label": "low", "probability": 0.08},
                {"value": 1, "label": "medium", "probability": 0.54},
                {"value": 2, "label": "high", "probability": 0.38},
            ],
        },
        {"type": "refusal", "name": "fraud"},
        {"type": "choice", "name": "refund", "choice": True},
    ).answered()

    assert answered == {
        "damaged": {"refused": False, "probability": 0.95},
        "queue": {
            "refused": False,
            "choice": "shipping",
            "confidence": 0.81,
            "probabilities": {"billing": 0.19, "shipping": 0.81},
        },
        "urgency": {
            "refused": False,
            "score": 1.3,
            "confidence": 0.62,
            "probabilities": {"low": 0.08, "medium": 0.54, "high": 0.38},
        },
        "fraud": {"refused": True},
        "refund": {"refused": False, "choice": True, "confidence": None, "probabilities": {}},
    }


def test_a_response_with_no_cost_has_no_basis() -> None:
    assert response(estimated_cost_usd=None, cost_basis=None).estimated_cost_usd is None

    with pytest.raises(ValidationError):
        response(estimated_cost_usd=None, cost_basis="billed")


#
# The deterministic decision model
#


def test_the_deterministic_model_answers_every_question_with_certainty() -> None:
    model: DecisionModel = DeterministicDecisionModel()

    answered = asyncio.run(
        model.decide(DecisionRequest(text=TICKET, questions=(DAMAGED, QUEUE, URGENCY)))
    )

    assert answered.answered() == {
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
            "probabilities": {"low": 1.0, "medium": 0.0, "high": 0.0},
        },
    }
    assert (answered.estimated_cost_usd, answered.cost_basis) == (0.0, "billed")
    assert answered.prompt_tokens == len(TICKET.split())


def test_a_choice_or_level_without_a_description_is_written_without_one() -> None:
    assert QUEUE.model_dump(mode="json")["choices"][0] == {
        "value": "billing",
        "description": "Refunds and payments",
    }
    assert URGENCY.model_dump(mode="json")["levels"][0] == {"label": "low"}


def test_given_the_questions_a_refusal_holds_its_types_fields_none_of_them_given() -> None:
    answered = response(
        {"type": "refusal", "name": "damaged"},
        {"type": "refusal", "name": "queue"},
        {"type": "refusal", "name": "urgency"},
    ).answered((DAMAGED, QUEUE, URGENCY))

    assert answered == {
        "damaged": {"refused": True, "probability": None},
        "queue": {"refused": True, "choice": None, "confidence": None, "probabilities": {}},
        "urgency": {"refused": True, "score": None, "confidence": None, "probabilities": {}},
    }
