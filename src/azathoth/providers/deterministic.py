"""Deterministic language and decision model implementations."""

from azathoth.providers.content import prompt_content_bytes
from azathoth.providers.decisions import (
    ChoiceAnswer,
    ChoiceProbability,
    ChoiceQuestion,
    DecisionRequest,
    DecisionResponse,
    LevelProbability,
    PredicateAnswer,
    PredicateQuestion,
    ScoreAnswer,
    ScoreQuestion,
)
from azathoth.providers.models import ModelResponse, Prompt


class DeterministicLanguageModel:
    """Return deterministic responses for testing and local execution."""

    def __init__(
        self,
        *,
        provider: str = "deterministic",
        model: str = "deterministic",
        response_text: str = "deterministic response",
    ) -> None:
        self._provider = provider
        self._model = model
        self._response_text = response_text

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Return a deterministic completion.

        Content the prompt shows is read as a provider reads it, so a prompt
        whose content was not given fails here as it would anywhere.

        Raises:
            PromptContentError: The bytes of content the prompt shows were
                not given.
        """

        for content in prompt.contents():
            prompt_content_bytes(content, model=f"{self._provider}/{self._model}")

        prompt_tokens = len(" ".join(prompt.text_parts()).split())
        completion_tokens = len(self._response_text.split())

        return ModelResponse(
            text=self._response_text,
            provider=self._provider,
            model=self._model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            latency_ms=0,
            #
            # Nothing is charged, and that is known exactly, so it is a bill.
            #
            estimated_cost_usd=0.0,
            cost_basis="billed",
        )


class DeterministicDecisionModel:
    """Answer every question the same way, for testing and local execution (ADR 0150).

    A predicate holds; a choice is its first value; a score is its lowest
    level. Each is answered with certainty, and nothing is charged.
    """

    def __init__(
        self,
        *,
        provider: str = "deterministic",
        model: str = "deterministic-decisions",
    ) -> None:
        self._provider = provider
        self._model = model

    async def decide(
        self,
        request: DecisionRequest,
    ) -> DecisionResponse:
        """Return a deterministic answer to every question."""

        prompt_tokens = len(request.text.split())

        return DecisionResponse(
            answers=tuple(_certain(question) for question in request.questions),
            provider=self._provider,
            model=self._model,
            prompt_tokens=prompt_tokens,
            completion_tokens=0,
            total_tokens=prompt_tokens,
            latency_ms=0,
            estimated_cost_usd=0.0,
            cost_basis="billed",
        )


def _certain(
    question: PredicateQuestion | ChoiceQuestion | ScoreQuestion,
) -> PredicateAnswer | ChoiceAnswer | ScoreAnswer:
    """Return a certain answer to one question."""

    if isinstance(question, PredicateQuestion):
        return PredicateAnswer(name=question.name, probability=1.0)

    if isinstance(question, ChoiceQuestion):
        return ChoiceAnswer(
            name=question.name,
            choice=question.choices[0].value,
            confidence=1.0,
            probabilities=tuple(
                ChoiceProbability(value=choice.value, probability=1.0 if index == 0 else 0.0)
                for index, choice in enumerate(question.choices)
            ),
        )

    return ScoreAnswer(
        name=question.name,
        score=0.0,
        confidence=1.0,
        probabilities=tuple(
            LevelProbability(value=index, label=level.label, probability=1.0 if index == 0 else 0.0)
            for index, level in enumerate(question.levels)
        ),
    )
