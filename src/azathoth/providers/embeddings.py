"""Embedding models: texts in, vectors out (ADR 0151).

An embedding model turns each text into a vector, so texts can be compared
by what they say: two claims about the same thing lie close together. 1.8's
wiki matches claims this way.

An embedding model's output modality is `embeddings`. A model query that
does not ask for embeddings never finds one, and one that does finds
nothing else, as for decision models (ADR 0150).
"""

import math
from collections.abc import Sequence
from typing import Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from azathoth.costs import CostBasis, require_cost_for_basis


class EmbeddingRequest(BaseModel):
    """Texts to embed, and, when the model can shorten its vectors, the dimension wanted."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    texts: tuple[str, ...] = Field(min_length=1)
    dimensions: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def refuse_empty_texts(self) -> Self:
        """Refuse an empty text, which has nothing to embed.

        Raises:
            ValueError: A text is empty or only whitespace.
        """

        if any(not text.strip() for text in self.texts):
            raise ValueError("Every text to embed must hold something besides whitespace.")

        return self


class EmbeddingResponse(BaseModel):
    """One vector per text, in the order the texts were given, and what they cost.

    Every vector has the same dimension. The cost is unknown when the model
    is unpriced and its provider did not say what it charged; unknown is
    never free (ADR 0132).
    """

    model_config = ConfigDict(frozen=True)

    vectors: tuple[tuple[float, ...], ...] = Field(min_length=1)

    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)

    prompt_tokens: int = Field(ge=0)

    latency_ms: int = Field(ge=0)

    estimated_cost_usd: float | None
    cost_basis: CostBasis | None = None

    @model_validator(mode="after")
    def validate_vectors(self) -> Self:
        """Require vectors of one dimension, none of them empty.

        Raises:
            ValueError: A vector is empty, or the vectors differ in dimension.
        """

        dimensions = {len(vector) for vector in self.vectors}

        if 0 in dimensions:
            raise ValueError("An embedding vector cannot be empty.")

        if len(dimensions) != 1:
            raise ValueError("Every embedding vector of one response must have one dimension.")

        return self

    @model_validator(mode="after")
    def validate_cost_basis(self) -> Self:
        """Refuse a basis for a response with no cost."""

        require_cost_for_basis(self.estimated_cost_usd, self.cost_basis)

        return self

    @property
    def dimensions(
        self,
    ) -> int:
        """Return the dimension of every vector."""

        return len(self.vectors[0])


class EmbeddingModel(Protocol):
    """A service that turns texts into vectors."""

    async def embed(
        self,
        request: EmbeddingRequest,
    ) -> EmbeddingResponse:
        """Return one vector per text of the request, in its order."""

        ...


def cosine_similarity(
    first: Sequence[float],
    second: Sequence[float],
) -> float:
    """Return how alike two vectors point, from -1 (opposite) to 1 (the same direction).

    Raises:
        ValueError: The vectors differ in dimension, or either is all zeros.
    """

    if len(first) != len(second):
        raise ValueError(
            f"Vectors of {len(first)} and {len(second)} dimensions cannot be compared."
        )

    first_norm = math.sqrt(math.fsum(value * value for value in first))
    second_norm = math.sqrt(math.fsum(value * value for value in second))

    if first_norm == 0 or second_norm == 0:
        raise ValueError("A vector of zeros points nowhere, so it has no similarity.")

    dot = math.fsum(left * right for left, right in zip(first, second, strict=True))

    return max(-1.0, min(1.0, dot / (first_norm * second_norm)))


__all__ = [
    "EmbeddingModel",
    "EmbeddingRequest",
    "EmbeddingResponse",
    "cosine_similarity",
]
