"""Decisions through the Vercel AI Gateway (ADR 0150).

The Gateway answers `POST /v1/decisions` in the shape of OpenAI's Decisions
API, with any decision model answering. The input is sent as text, or, with
a JSON object beside it, as one user message of an `input_text` part and an
`input_json` part. Answers come back in question order, a refused question
answered as a refusal.

A response's cost is the Gateway's own bill, its `cost`, when it gives one,
and otherwise the model's catalog price; with neither, it is unknown, never
free.
"""

from decimal import Decimal, InvalidOperation
from time import perf_counter

import httpx
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from azathoth.costs import CostBasis
from azathoth.providers.decisions import (
    ChoiceAnswer,
    ChoiceQuestion,
    DecisionAnswer,
    DecisionRequest,
    DecisionResponse,
    PredicateAnswer,
    PredicateQuestion,
    RefusedAnswer,
    ScoreAnswer,
    ScoreQuestion,
)
from azathoth.providers.exceptions import ModelExecutionError
from azathoth.providers.models import ModelPricing
from azathoth.providers.openai_compatible import OpenAICompatibleConfiguration
from azathoth.providers.pricing import estimated_cost
from azathoth.providers.refusals import refusal_message

AI_GATEWAY_DECISIONS_PROVIDER = "ai-gateway"
"""The provider of every decision model the Gateway serves."""


class _Usage(BaseModel):
    """The tokens a decision read and wrote."""

    model_config = ConfigDict(frozen=True)

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)


class _Gateway(BaseModel):
    """What the Gateway says about a call it routed."""

    model_config = ConfigDict(frozen=True)

    cost: str | None = None


class _Metadata(BaseModel):
    """A response's provider metadata."""

    model_config = ConfigDict(frozen=True)

    gateway: _Gateway | None = None


class _Decision(BaseModel):
    """A decision, as the Gateway answers it."""

    model_config = ConfigDict(frozen=True)

    model: str | None = None
    answers: tuple[DecisionAnswer, ...]
    usage: _Usage
    provider_metadata: _Metadata | None = None


class _Error(BaseModel):
    """What a refused request says went wrong."""

    model_config = ConfigDict(frozen=True)

    type: str | None = None
    param: JsonValue = None


class _Refusal(BaseModel):
    """A refused request's body."""

    model_config = ConfigDict(frozen=True)

    error: _Error


class AIGatewayDecisionModel:
    """One decision model the Gateway serves, at its catalog price."""

    def __init__(
        self,
        configuration: OpenAICompatibleConfiguration,
        *,
        model: str,
        pricing: ModelPricing | None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._configuration = configuration
        self._model = model
        self._pricing = pricing
        self._transport = transport

    @property
    def identifier(
        self,
    ) -> str:
        """Return the provider-qualified model identifier."""

        return f"{AI_GATEWAY_DECISIONS_PROVIDER}/{self._model}"

    async def decide(
        self,
        request: DecisionRequest,
    ) -> DecisionResponse:
        """Answer every question of a request.

        Raises:
            ModelExecutionError: The request failed, or its reply is not a
                decision that answers the questions asked, in order.
        """

        started_at = perf_counter()

        body = decisions_request(self._model, request)

        try:
            response = await self._send(body)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ModelExecutionError(
                f"The decision request for model {self.identifier!r} failed with status "
                f"{exc.response.status_code}{_what_went_wrong(exc.response)}."
                f"{refusal_message(exc.response, sent=body)}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ModelExecutionError(
                f"The decision request for model {self.identifier!r} failed."
            ) from exc

        latency_ms = round((perf_counter() - started_at) * 1000)

        try:
            decision = _Decision.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ModelExecutionError(
                f"Decision model {self.identifier!r} returned an invalid response."
            ) from exc

        if not _answers_each_question(request, decision.answers):
            raise ModelExecutionError(
                f"Decision model {self.identifier!r} did not answer the questions asked, in order."
            )

        usage = decision.usage
        cost = _billed(decision)
        basis: CostBasis | None = "billed"

        if cost is None:
            cost = estimated_cost(
                self._pricing,
                prompt_tokens=usage.input_tokens,
                completion_tokens=usage.output_tokens,
            )
            basis = None if cost is None else "estimated"

        return DecisionResponse(
            answers=decision.answers,
            provider=AI_GATEWAY_DECISIONS_PROVIDER,
            model=self._model,
            resolved_model=decision.model,
            prompt_tokens=usage.input_tokens,
            completion_tokens=usage.output_tokens,
            total_tokens=(
                usage.total_tokens
                if usage.total_tokens is not None
                else usage.input_tokens + usage.output_tokens
            ),
            latency_ms=latency_ms,
            estimated_cost_usd=cost,
            cost_basis=basis,
        )

    async def _send(
        self,
        body: dict[str, JsonValue],
    ) -> httpx.Response:
        """Send one decision request."""

        headers: dict[str, str] = {}

        if self._configuration.api_key is not None:
            headers["Authorization"] = f"Bearer {self._configuration.api_key.get_secret_value()}"

        async with httpx.AsyncClient(
            base_url=f"{self._configuration.base_url.rstrip('/')}/",
            timeout=self._configuration.timeout_seconds,
            transport=self._transport,
            headers=headers,
        ) as client:
            return await client.post("decisions", json=body)


def decisions_request(
    model: str,
    request: DecisionRequest,
) -> dict[str, JsonValue]:
    """Return the body of a decision request, as the Decisions API takes it."""

    input_: JsonValue = request.text

    if request.data is not None:
        input_ = [
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": request.text},
                    {"type": "input_json", "data": request.data},
                ],
            }
        ]

    return {
        "model": model,
        "input": input_,
        "questions": [
            question.model_dump(mode="json", exclude_none=True) for question in request.questions
        ],
    }


_ANSWERS_BY_QUESTION: dict[type[BaseModel], type[BaseModel]] = {
    PredicateQuestion: PredicateAnswer,
    ChoiceQuestion: ChoiceAnswer,
    ScoreQuestion: ScoreAnswer,
}
"""The answer each type of question takes."""


def _answers_each_question(
    request: DecisionRequest,
    answers: tuple[PredicateAnswer | ChoiceAnswer | ScoreAnswer | RefusedAnswer, ...],
) -> bool:
    """Return whether the answers answer each question, in order, by its type or a refusal."""

    if len(answers) != len(request.questions):
        return False

    return all(
        answer.name == question.name
        and isinstance(answer, (RefusedAnswer, _ANSWERS_BY_QUESTION[type(question)]))
        for question, answer in zip(request.questions, answers, strict=True)
    )


def _billed(
    decision: _Decision,
) -> float | None:
    """Return what the Gateway says it charged, or None when it does not say."""

    gateway = decision.provider_metadata.gateway if decision.provider_metadata else None

    if gateway is None or gateway.cost is None:
        return None

    try:
        cost = Decimal(gateway.cost)
    except InvalidOperation:
        return None

    if not cost.is_finite() or cost < 0:
        return None

    return float(cost)


def _what_went_wrong(
    response: httpx.Response,
) -> str:
    """Return the Gateway's error type and parameter, when its refusal names them."""

    try:
        error = _Refusal.model_validate(response.json()).error
    except (ValueError, ValidationError):
        return ""

    if error.type is None:
        return ""

    if isinstance(error.param, str) and error.param:
        return f": {error.type} ({error.param})"

    return f": {error.type}"


__all__ = [
    "AIGatewayDecisionModel",
    "decisions_request",
]
