"""Decision models: typed questions about one input, answered with probabilities (ADR 0150).

A decision model answers questions rather than completing a prompt. Each
question is a `predicate`, answered with the probability that it holds; a
`choice` among values, answered with the chosen one and each value's
probability; or a `score` on an ordered scale of levels, answered with the
probability-weighted average of the level indexes, from 0, and each level's
probability. A model may refuse a question, and answers the others.

A decision model's output modality is `decision`. A model query that does
not ask for decisions never finds one, and one that does finds nothing else,
so a prompt step is never given a decision model, nor a decision step a
language model.
"""

from typing import Annotated, Any, Final, Literal, Protocol, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SerializerFunctionWrapHandler,
    StrictBool,
    model_serializer,
    model_validator,
)

from azathoth.costs import CostBasis, require_cost_for_basis

MAXIMUM_CHOICES: Final = 255
"""The most values a choice question offers."""

MINIMUM_LEVELS: Final = 2
"""The fewest levels a score question has."""

MAXIMUM_LEVELS: Final = 10
"""The most levels a score question has."""

ChoiceValue = StrictBool | str
"""A value a choice question offers: a string or a boolean."""

Probability = Annotated[float, Field(ge=0.0, le=1.0)]
"""A probability, between 0 and 1."""


class _Question(BaseModel):
    """What every question has: a name its answer is keyed by, and what to decide."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    instructions: str = Field(min_length=1)


class PredicateQuestion(_Question):
    """Ask whether something holds."""

    type: Literal["predicate"] = "predicate"


class DecisionChoice(BaseModel):
    """One value a choice question offers, with what it means."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: ChoiceValue
    description: str | None = Field(default=None, min_length=1)

    @model_serializer(mode="wrap")
    def serialize_without_no_description(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the choice, leaving out a description it does not have."""

        return _without_no_description(handler(self))


class ChoiceQuestion(_Question):
    """Ask which of several values fits."""

    type: Literal["choice"] = "choice"
    choices: tuple[DecisionChoice, ...] = Field(min_length=1, max_length=MAXIMUM_CHOICES)

    @model_validator(mode="after")
    def validate_choices(self) -> Self:
        """Refuse a value offered twice, or a string and a boolean of the same text.

        Raises:
            ValueError: Two choices cannot be told apart.
        """

        seen: set[str] = set()

        for choice in self.choices:
            key = choice_key(choice.value)

            if key in seen:
                raise ValueError(
                    f"Choice question {self.name!r} offers {key!r} more than once; a string "
                    "and a boolean of the same text cannot both be offered."
                )

            seen.add(key)

        return self


class DecisionLevel(BaseModel):
    """One level of a score question's scale, with what it means."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str = Field(min_length=1)
    description: str | None = Field(default=None, min_length=1)

    @model_serializer(mode="wrap")
    def serialize_without_no_description(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the level, leaving out a description it does not have."""

        return _without_no_description(handler(self))


class ScoreQuestion(_Question):
    """Ask where something falls on an ordered scale, lowest level first."""

    type: Literal["score"] = "score"
    levels: tuple[DecisionLevel, ...] = Field(
        min_length=MINIMUM_LEVELS,
        max_length=MAXIMUM_LEVELS,
    )

    @model_validator(mode="after")
    def validate_levels(self) -> Self:
        """Refuse a label given twice.

        Raises:
            ValueError: Two levels share a label.
        """

        labels = [level.label for level in self.levels]

        if len(set(labels)) != len(labels):
            raise ValueError(f"Score question {self.name!r} names a level more than once.")

        return self


DecisionQuestion = Annotated[
    PredicateQuestion | ChoiceQuestion | ScoreQuestion,
    Field(discriminator="type"),
]
"""One typed question."""


class DecisionRequest(BaseModel):
    """Questions about one input: its text, and optionally a JSON object beside it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(min_length=1)
    data: dict[str, JsonValue] | None = None
    questions: tuple[DecisionQuestion, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_question_names(self) -> Self:
        """Refuse two questions of one name, since answers are keyed by name.

        Raises:
            ValueError: A name is used twice.
        """

        names = [question.name for question in self.questions]

        if len(set(names)) != len(names):
            raise ValueError("Each question of a decision must have a name of its own.")

        return self


class ChoiceProbability(BaseModel):
    """How likely one value of a choice is."""

    model_config = ConfigDict(frozen=True)

    value: ChoiceValue
    probability: Probability


class LevelProbability(BaseModel):
    """How likely one level of a score is, by its index from 0 and its label."""

    model_config = ConfigDict(frozen=True)

    value: int = Field(ge=0)
    label: str = Field(min_length=1)
    probability: Probability


class PredicateAnswer(BaseModel):
    """The probability that a predicate holds."""

    model_config = ConfigDict(frozen=True)

    type: Literal["predicate"] = "predicate"
    name: str = Field(min_length=1)
    probability: Probability


class ChoiceAnswer(BaseModel):
    """The value chosen, how sure the model is, and each value's probability."""

    model_config = ConfigDict(frozen=True)

    type: Literal["choice"] = "choice"
    name: str = Field(min_length=1)
    choice: ChoiceValue
    confidence: Probability | None = None
    probabilities: tuple[ChoiceProbability, ...] = ()


class ScoreAnswer(BaseModel):
    """The score, how sure the model is, and each level's probability."""

    model_config = ConfigDict(frozen=True)

    type: Literal["score"] = "score"
    name: str = Field(min_length=1)
    score: float = Field(ge=0.0)
    confidence: Probability | None = None
    probabilities: tuple[LevelProbability, ...] = ()


class RefusedAnswer(BaseModel):
    """A question the model declined to answer."""

    model_config = ConfigDict(frozen=True)

    type: Literal["refusal"] = "refusal"
    name: str = Field(min_length=1)


DecisionAnswer = Annotated[
    PredicateAnswer | ChoiceAnswer | ScoreAnswer | RefusedAnswer,
    Field(discriminator="type"),
]
"""One question's answer, or its refusal."""


class DecisionResponse(BaseModel):
    """What a decision model answered, in question order, and what it cost.

    The cost is unknown when the model is unpriced and its provider did not
    say what it charged; unknown is never free (ADR 0132).
    """

    model_config = ConfigDict(frozen=True)

    answers: tuple[DecisionAnswer, ...]

    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    resolved_model: str | None = None

    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)

    latency_ms: int = Field(ge=0)

    estimated_cost_usd: float | None
    cost_basis: CostBasis | None = None

    @model_validator(mode="after")
    def validate_cost_basis(self) -> Self:
        """Refuse a basis for a response with no cost."""

        require_cost_for_basis(self.estimated_cost_usd, self.cost_basis)

        return self

    def answered(
        self,
        questions: tuple[PredicateQuestion | ChoiceQuestion | ScoreQuestion, ...] = (),
    ) -> dict[str, JsonValue]:
        """Return the answers as one JSON object keyed by question name.

        Every answer says whether it was `refused`. A predicate gives its
        `probability`; a choice its `choice`, `confidence` and `probabilities`
        by value; a score its `score`, `confidence` and `probabilities` by
        label. A confidence the model did not give is null.

        Given the questions asked, a refused answer holds its question type's
        fields too, null, with no probabilities, so a step's outputs bind to
        a refused answer as to any other.
        """

        types = {question.name: question.type for question in questions}

        return {answer.name: _answered(answer, types.get(answer.name)) for answer in self.answers}


class DecisionModel(Protocol):
    """A service that answers typed questions about one input."""

    async def decide(
        self,
        request: DecisionRequest,
    ) -> DecisionResponse:
        """Answer every question of a request."""

        ...


def _without_no_description(
    serialized: dict[str, Any],
) -> dict[str, Any]:
    """Drop a description that is not there."""

    if serialized.get("description") is None:
        serialized.pop("description", None)

    return serialized


def choice_key(
    value: ChoiceValue,
) -> str:
    """Return a choice's value as the text that keys it: `true` and `false` for booleans."""

    if isinstance(value, bool):
        return "true" if value else "false"

    return value


def _refused(
    question_type: str | None,
) -> dict[str, JsonValue]:
    """Return a refused answer, with the fields its type of question has, none of them given."""

    if question_type == "predicate":
        return {"refused": True, "probability": None}

    if question_type == "choice":
        return {"refused": True, "choice": None, "confidence": None, "probabilities": {}}

    if question_type == "score":
        return {"refused": True, "score": None, "confidence": None, "probabilities": {}}

    return {"refused": True}


def _answered(
    answer: PredicateAnswer | ChoiceAnswer | ScoreAnswer | RefusedAnswer,
    question_type: str | None,
) -> JsonValue:
    """Return one answer as JSON; a refusal with its question type's fields, when known."""

    if isinstance(answer, RefusedAnswer):
        return _refused(question_type)

    if isinstance(answer, PredicateAnswer):
        return {"refused": False, "probability": answer.probability}

    if isinstance(answer, ChoiceAnswer):
        return {
            "refused": False,
            "choice": answer.choice,
            "confidence": answer.confidence,
            "probabilities": {
                choice_key(item.value): item.probability for item in answer.probabilities
            },
        }

    return {
        "refused": False,
        "score": answer.score,
        "confidence": answer.confidence,
        "probabilities": {item.label: item.probability for item in answer.probabilities},
    }


__all__ = [
    "MAXIMUM_CHOICES",
    "MAXIMUM_LEVELS",
    "MINIMUM_LEVELS",
    "ChoiceAnswer",
    "ChoiceProbability",
    "ChoiceQuestion",
    "ChoiceValue",
    "DecisionAnswer",
    "DecisionChoice",
    "DecisionLevel",
    "DecisionModel",
    "DecisionQuestion",
    "DecisionRequest",
    "DecisionResponse",
    "LevelProbability",
    "PredicateAnswer",
    "PredicateQuestion",
    "RefusedAnswer",
    "ScoreAnswer",
    "ScoreQuestion",
    "choice_key",
]
