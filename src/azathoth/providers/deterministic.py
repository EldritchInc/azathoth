"""Deterministic language, decision and embedding model implementations."""

import hashlib
import math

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
from azathoth.providers.embeddings import EmbeddingRequest, EmbeddingResponse
from azathoth.providers.models import ModelEffort, ModelResponse, Prompt


class DeterministicLanguageModel:
    """Return deterministic responses for testing and local execution."""

    def __init__(
        self,
        *,
        provider: str = "deterministic",
        model: str = "deterministic",
        response_text: str = "deterministic response",
        effort: ModelEffort | None = None,
    ) -> None:
        self._provider = provider
        self._model = model
        self._response_text = response_text
        self._effort = effort

    @property
    def effort(
        self,
    ) -> ModelEffort | None:
        """Return the effort the model is asked for, if any (ADR 0152)."""

        return self._effort

    def at_effort(
        self,
        effort: ModelEffort,
    ) -> "DeterministicLanguageModel":
        """Return the same model, asked for an effort, which changes nothing it answers."""

        return DeterministicLanguageModel(
            provider=self._provider,
            model=self._model,
            response_text=self._response_text,
            effort=effort,
        )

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


DETERMINISTIC_EMBEDDING_DIMENSIONS = 8
"""How many dimensions a deterministic embedding has, unless a request asks for fewer or more."""


class DeterministicEmbeddingModel:
    """Embed each text by its digest, for testing and local execution (ADR 0151).

    The same text always gets the same unit vector, and different texts
    almost always different ones; nothing is charged.
    """

    def __init__(
        self,
        *,
        provider: str = "deterministic",
        model: str = "deterministic-embeddings",
    ) -> None:
        self._provider = provider
        self._model = model

    async def embed(
        self,
        request: EmbeddingRequest,
    ) -> EmbeddingResponse:
        """Return a deterministic vector per text, of the dimension asked or the default."""

        dimensions = request.dimensions or DETERMINISTIC_EMBEDDING_DIMENSIONS

        return EmbeddingResponse(
            vectors=tuple(_digest_vector(text, dimensions) for text in request.texts),
            provider=self._provider,
            model=self._model,
            prompt_tokens=sum(len(text.split()) for text in request.texts),
            latency_ms=0,
            estimated_cost_usd=0.0,
            cost_basis="billed",
        )


def _digest_vector(
    text: str,
    dimensions: int,
) -> tuple[float, ...]:
    """Return a unit vector drawn from a text's digest."""

    values: list[float] = []
    counter = 0

    while len(values) < dimensions:
        block = hashlib.sha256(f"{counter}:{text}".encode()).digest()
        values.extend((byte - 127.5) / 127.5 for byte in block)
        counter += 1

    vector = values[:dimensions]
    norm = math.sqrt(math.fsum(value * value for value in vector)) or 1.0

    return tuple(value / norm for value in vector)
