"""Tests for decisions through the Vercel AI Gateway (ADR 0150).

The Gateway is reached through a stand-in that answers `POST /v1/decisions`
as its documentation shows, in the shape of OpenAI's Decisions API.
"""

import asyncio
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from azathoth.providers import (
    AI_GATEWAY_BASE_URL,
    AIGatewayDecisionModel,
    AIGatewayModelDirectory,
    AIGatewayModelRegistryLoader,
    ChoiceQuestion,
    DecisionChoice,
    DecisionLevel,
    DecisionModel,
    DecisionRequest,
    ModelCatalog,
    ModelExecutionError,
    ModelMetadata,
    ModelPricing,
    OpenAICompatibleConfiguration,
    PredicateQuestion,
    ScoreQuestion,
    model_metadata_from_provider_model,
)

CONFIGURATION = OpenAICompatibleConfiguration(
    base_url=AI_GATEWAY_BASE_URL,
    api_key=SecretStr("test-gateway-key"),
)

JEV_PRICE = ModelPricing(input_usd_per_million_tokens=0.04, output_usd_per_million_tokens=0.0)

TICKET = "The package arrived with a broken screen. I want my money back."

DAMAGED = PredicateQuestion(name="damaged", instructions="Does the customer report a damaged item?")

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

REQUEST = DecisionRequest(text=TICKET, questions=(DAMAGED, QUEUE, URGENCY))

ANSWERED: dict[str, Any] = {
    "model": "typesafe-ai/jev",
    "answers": [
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
    ],
    "usage": {"input_tokens": 96, "output_tokens": 0, "total_tokens": 96},
    "provider_metadata": {
        "gateway": {
            "routing": {
                "originalModelId": "typesafe-ai/jev",
                "resolvedProvider": "typesafe-ai",
                "canonicalSlug": "typesafe-ai/jev",
                "finalProvider": "typesafe-ai",
            },
            "cost": "0.0000096",
            "generationId": "gen_01",
        }
    },
}
"""The documented response to the documented request, answered by Jev."""


def gateway(
    seen: list[httpx.Request],
    reply: httpx.Response | None = None,
) -> httpx.MockTransport:
    """Return a stand-in Gateway that records every request."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        return reply if reply is not None else httpx.Response(200, json=ANSWERED)

    return httpx.MockTransport(handler)


def jev(
    seen: list[httpx.Request],
    reply: httpx.Response | None = None,
    *,
    pricing: ModelPricing | None = JEV_PRICE,
) -> AIGatewayDecisionModel:
    """Return Jev, reached through the stand-in."""

    return AIGatewayDecisionModel(
        CONFIGURATION,
        model="typesafe-ai/jev",
        pricing=pricing,
        transport=gateway(seen, reply),
    )


def sent(
    seen: list[httpx.Request],
) -> Any:
    """Return the body of the one request sent."""

    (request,) = seen

    return json.loads(request.content)


def with_answers(
    answers: list[dict[str, Any]],
    **fields: Any,
) -> httpx.Response:
    """Return the documented response with other answers or fields."""

    return httpx.Response(200, json={**ANSWERED, "answers": answers, **fields})


#
# The request
#


def test_questions_are_posted_to_the_decisions_endpoint_with_the_key() -> None:
    seen: list[httpx.Request] = []
    model: DecisionModel = jev(seen)

    asyncio.run(model.decide(REQUEST))

    (request,) = seen

    assert request.method == "POST"
    assert str(request.url) == f"{AI_GATEWAY_BASE_URL}/decisions"
    assert request.headers["Authorization"] == "Bearer test-gateway-key"
    assert sent(seen) == {
        "model": "typesafe-ai/jev",
        "input": TICKET,
        "questions": [
            {
                "type": "predicate",
                "name": "damaged",
                "instructions": "Does the customer report a damaged item?",
            },
            {
                "type": "choice",
                "name": "queue",
                "instructions": "Which team should handle this ticket?",
                "choices": [
                    {"value": "billing", "description": "Refunds and payments"},
                    {"value": "shipping", "description": "Delivery and damaged items"},
                ],
            },
            {
                "type": "score",
                "name": "urgency",
                "instructions": "How urgent is this ticket?",
                "levels": [{"label": "low"}, {"label": "medium"}, {"label": "high"}],
            },
        ],
    }


def test_json_beside_the_text_is_sent_as_an_input_json_part() -> None:
    seen: list[httpx.Request] = []

    asyncio.run(
        jev(
            seen, with_answers([{"type": "predicate", "name": "damaged", "probability": 0.1}])
        ).decide(
            DecisionRequest(
                text="Review this order.",
                data={"order": {"id": "A-1", "total": 42.5, "status": "refunded"}},
                questions=(DAMAGED,),
            )
        )
    )

    assert sent(seen)["input"] == [
        {
            "role": "user",
            "content": [
                {"type": "input_text", "text": "Review this order."},
                {
                    "type": "input_json",
                    "data": {"order": {"id": "A-1", "total": 42.5, "status": "refunded"}},
                },
            ],
        }
    ]


def test_a_boolean_choice_is_sent_as_a_boolean() -> None:
    seen: list[httpx.Request] = []
    refund = ChoiceQuestion(
        name="refund",
        instructions="Is a refund owed?",
        choices=(DecisionChoice(value=True), DecisionChoice(value=False)),
    )

    asyncio.run(
        jev(seen, with_answers([{"type": "choice", "name": "refund", "choice": True}])).decide(
            DecisionRequest(text=TICKET, questions=(refund,))
        )
    )

    assert sent(seen)["questions"][0]["choices"] == [{"value": True}, {"value": False}]


#
# The response
#


def test_the_answers_come_back_in_question_order_with_the_gateways_bill() -> None:
    answered = asyncio.run(jev([]).decide(REQUEST))

    assert answered.provider == "ai-gateway"
    assert answered.model == "typesafe-ai/jev"
    assert answered.resolved_model == "typesafe-ai/jev"
    assert [answer.name for answer in answered.answers] == ["damaged", "queue", "urgency"]
    assert answered.answered()["queue"] == {
        "refused": False,
        "choice": "shipping",
        "confidence": 0.81,
        "probabilities": {"billing": 0.19, "shipping": 0.81},
    }
    assert (answered.prompt_tokens, answered.completion_tokens, answered.total_tokens) == (
        96,
        0,
        96,
    )
    assert answered.estimated_cost_usd == pytest.approx(0.0000096)
    assert answered.cost_basis == "billed"
    assert answered.latency_ms >= 0


def test_without_the_gateways_bill_the_cost_is_estimated_from_the_price() -> None:
    no_bill = with_answers(ANSWERED["answers"], provider_metadata={})

    answered = asyncio.run(jev([], no_bill).decide(REQUEST))

    assert answered.estimated_cost_usd == pytest.approx(96 * 0.04 / 1_000_000)
    assert answered.cost_basis == "estimated"


def test_without_a_bill_or_a_price_the_cost_is_unknown() -> None:
    no_bill = with_answers(ANSWERED["answers"], provider_metadata={})

    answered = asyncio.run(jev([], no_bill, pricing=None).decide(REQUEST))

    assert (answered.estimated_cost_usd, answered.cost_basis) == (None, None)


def test_a_refused_question_is_answered_as_refused_and_the_others_are_kept() -> None:
    reply = with_answers(
        [
            ANSWERED["answers"][0],
            {"type": "refusal", "name": "queue"},
            ANSWERED["answers"][2],
        ]
    )

    answered = asyncio.run(jev([], reply).decide(REQUEST)).answered()

    assert answered["queue"] == {"refused": True}
    assert answered["damaged"] == {"refused": False, "probability": 0.95}


@pytest.mark.parametrize(
    "answers",
    [
        pytest.param(ANSWERED["answers"][:2], id="a question unanswered"),
        pytest.param(
            [ANSWERED["answers"][1], ANSWERED["answers"][0], ANSWERED["answers"][2]],
            id="out of order",
        ),
        pytest.param(
            [*ANSWERED["answers"], {"type": "predicate", "name": "fraud", "probability": 0.1}],
            id="an answer to no question",
        ),
        pytest.param(
            [
                {"type": "choice", "name": "damaged", "choice": "yes"},
                *ANSWERED["answers"][1:],
            ],
            id="the wrong type",
        ),
    ],
)
def test_answers_that_do_not_answer_the_questions_asked_are_refused(
    answers: list[dict[str, Any]],
) -> None:
    with pytest.raises(ModelExecutionError, match="did not answer"):
        asyncio.run(jev([], with_answers(answers)).decide(REQUEST))


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param(httpx.Response(200, text="<html>bad gateway</html>"), id="not json"),
        pytest.param(httpx.Response(200, json={"model": "typesafe-ai/jev"}), id="no answers"),
        pytest.param(
            with_answers([{"type": "predicate", "name": "damaged", "probability": 3}]),
            id="a probability above 1",
        ),
    ],
)
def test_a_reply_that_is_not_a_decision_is_an_execution_error(
    reply: httpx.Response,
) -> None:
    with pytest.raises(ModelExecutionError, match="invalid response"):
        asyncio.run(jev([], reply).decide(REQUEST))


def test_a_refused_request_names_its_status_and_the_gateways_error() -> None:
    refused = httpx.Response(
        400,
        json={
            "error": {
                "message": "Images must be base64-encoded image data URLs.",
                "type": "invalid_request_error",
                "param": "input[0].content[1].image_url",
                "code": "invalid_request_error",
            }
        },
    )

    with pytest.raises(ModelExecutionError) as raised:
        asyncio.run(jev([], refused).decide(REQUEST))

    assert str(raised.value) == (
        "The decision request for model 'ai-gateway/typesafe-ai/jev' failed with status 400: "
        "invalid_request_error (input[0].content[1].image_url). "
        'The provider said: "Images must be base64-encoded image data URLs."'
    )


def test_a_refused_request_without_the_gateways_error_names_its_status() -> None:
    with pytest.raises(ModelExecutionError, match=r"failed with status 503\.$"):
        asyncio.run(jev([], httpx.Response(503, text="unavailable")).decide(REQUEST))


def test_a_request_that_cannot_be_sent_is_an_execution_error() -> None:
    async def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    model = AIGatewayDecisionModel(
        CONFIGURATION,
        model="typesafe-ai/jev",
        pricing=JEV_PRICE,
        transport=httpx.MockTransport(unreachable),
    )

    with pytest.raises(ModelExecutionError, match="failed"):
        asyncio.run(model.decide(REQUEST))


#
# The registry
#


def test_the_registry_runs_each_gateway_decision_model_at_its_catalog_price() -> None:
    catalog_reply = {
        "data": [
            {
                "id": "typesafe-ai/jev",
                "name": "Jev",
                "context_window": 32000,
                "type": "decision",
                "pricing": {"input": "0.00000004"},
            },
            {
                "id": "anthropic/claude-sonnet-5",
                "name": "Claude Sonnet 5",
                "type": "language",
                "pricing": {"input": "0.000003", "output": "0.000015"},
            },
        ]
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json=catalog_reply)

        return httpx.Response(200, json=ANSWERED)

    transport = httpx.MockTransport(handler)
    discovered = asyncio.run(AIGatewayModelDirectory(CONFIGURATION, transport=transport).models())
    catalog = ModelCatalog(
        models=(
            *(model_metadata_from_provider_model(model) for model in discovered),
            ModelMetadata(provider="openrouter", model="typesafe-ai/jev", display_name="Elsewhere"),
        )
    )

    registry = AIGatewayModelRegistryLoader(CONFIGURATION, transport=transport).load_registry(
        catalog
    )

    assert registry.identifiers == ("ai-gateway/anthropic/claude-sonnet-5",)
    assert registry.decision_identifiers == ("ai-gateway/typesafe-ai/jev",)

    decider = registry.get_decision("ai-gateway/typesafe-ai/jev")

    assert decider is not None

    answered = asyncio.run(
        decider.decide(
            DecisionRequest(
                text=TICKET,
                questions=(DAMAGED, QUEUE, URGENCY),
            )
        )
    )

    assert answered.answered()["damaged"] == {"refused": False, "probability": 0.95}
