"""What a model call may cost, worked out before it is asked (ADR 0164).

A call's ceiling is its prompt's tokens at the input price, and the output
allowance's tokens at the output price, at the price in effect now. A
reply's length cannot yet be capped, so the allowance stands in for it: a
reply longer than the allowance costs more than its ceiling said.

Tokens are not counted by any provider's tokenizer, which Azathoth does not
hold. English and most text in the Latin alphabet run about four characters
a token, so each ASCII character is taken to be a third of a token, and the
ASCII of a text its count divided by three, rounded up. Text in other scripts
can run a token a character, or more than one, so every other character is
taken to be a whole token. Either way the ceiling errs high. A decision
request is counted as the JSON it is, and an embedding as each of its texts,
with no output.

A ceiling is unknown when the model has no price, or when the prompt shows
content, an image or a document, whose tokens cannot be counted before it
is sent. Unknown is never free.
"""

import math
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from azathoth.providers import (
    DecisionRequest,
    EmbeddingRequest,
    ModelPricing,
    Prompt,
    TextPart,
)

ASCII_CHARACTERS_PER_TOKEN: Final = 3
"""The ASCII characters a prompt is taken to make a token of: fewer than any tokenizer does."""

UNPRICED: Final = "the model has no price"
"""Why a ceiling is unknown when the model is not priced."""

SHOWS_CONTENT: Final = "the prompt shows content, whose tokens cannot be counted before it is sent"
"""Why a ceiling is unknown when its prompt shows an image or a document."""


class CallCeiling(BaseModel):
    """What one call may cost, worked out before it is asked.

    `prompt_tokens` is None when the prompt shows content. `cost_usd` is None
    when either the prompt's tokens or the model's price is unknown, and
    `unknown_because` then says why.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    prompt_tokens: int | None = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: float | None = Field(ge=0.0)
    unknown_because: str | None = None

    @model_validator(mode="after")
    def validate_unknown(self) -> Self:
        """Require a reason exactly when the cost is unknown.

        Raises:
            ValueError: An unknown cost gives no reason, or a known one gives one.
        """

        if (self.cost_usd is None) != (self.unknown_because is not None):
            raise ValueError("A ceiling says why exactly when its cost is unknown.")

        return self


def tokens_at_most(
    text: str,
) -> int:
    """Return the most tokens a text is taken to be.

    Its ASCII characters divided by three, rounded up, and a token for every
    other character.
    """

    ascii_characters = sum(1 for character in text if character.isascii())

    return math.ceil(ascii_characters / ASCII_CHARACTERS_PER_TOKEN) + (len(text) - ascii_characters)


def cost_at_most(
    prompt_tokens: int,
    output_tokens: int,
    pricing: ModelPricing,
) -> float:
    """Return what tokens cost at a price: prompt tokens at the input rate, output at the output."""

    return (
        prompt_tokens * pricing.input_usd_per_million_tokens
        + output_tokens * pricing.output_usd_per_million_tokens
    ) / 1_000_000


def _ceiling(
    prompt_tokens: int | None,
    output_tokens: int,
    pricing: ModelPricing | None,
) -> CallCeiling:
    """Return the ceiling of a call's tokens at a price, or why it is unknown."""

    if prompt_tokens is None:
        return CallCeiling(
            prompt_tokens=None,
            output_tokens=output_tokens,
            cost_usd=None,
            unknown_because=SHOWS_CONTENT,
        )

    if pricing is None:
        return CallCeiling(
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            cost_usd=None,
            unknown_because=UNPRICED,
        )

    return CallCeiling(
        prompt_tokens=prompt_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_at_most(prompt_tokens, output_tokens, pricing),
    )


def completion_ceiling(
    prompt: Prompt,
    pricing: ModelPricing | None,
    output_allowance: int,
) -> CallCeiling:
    """Return what completing a prompt may cost: its text, and the allowance of output."""

    if prompt.contents():
        return _ceiling(None, output_allowance, pricing)

    text = "".join(part.text for part in prompt.parts if isinstance(part, TextPart))

    return _ceiling(tokens_at_most(prompt.text + text), output_allowance, pricing)


def decision_ceiling(
    request: DecisionRequest,
    pricing: ModelPricing | None,
    output_allowance: int,
) -> CallCeiling:
    """Return what answering a decision request may cost: its JSON, and the allowance."""

    return _ceiling(tokens_at_most(request.model_dump_json()), output_allowance, pricing)


def embedding_ceiling(
    request: EmbeddingRequest,
    pricing: ModelPricing | None,
) -> CallCeiling:
    """Return what embedding texts may cost: every text, and no output."""

    return _ceiling(sum(tokens_at_most(text) for text in request.texts), 0, pricing)


__all__ = [
    "ASCII_CHARACTERS_PER_TOKEN",
    "SHOWS_CONTENT",
    "UNPRICED",
    "CallCeiling",
    "completion_ceiling",
    "cost_at_most",
    "decision_ceiling",
    "embedding_ceiling",
    "tokens_at_most",
]
