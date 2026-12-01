"""Tests for embedding models: texts in, vectors out, and what they cost (ADR 0151)."""

import asyncio
import math
from typing import Any

import pytest
from pydantic import ValidationError

from azathoth.providers import (
    DETERMINISTIC_EMBEDDING_DIMENSIONS,
    KIND_MODALITIES,
    DeterministicEmbeddingModel,
    EmbeddingModel,
    EmbeddingRequest,
    EmbeddingResponse,
    ModelModality,
    cosine_similarity,
    model_kind,
)


def response(
    **fields: Any,
) -> EmbeddingResponse:
    """Return an embedding response, as a provider's would be read."""

    return EmbeddingResponse.model_validate(
        {
            "vectors": [[0.6, 0.8], [1.0, 0.0]],
            "provider": "ai-gateway",
            "model": "openai/text-embedding-3-small",
            "prompt_tokens": 12,
            "latency_ms": 30,
            "estimated_cost_usd": 0.00000024,
            "cost_basis": "billed",
            **fields,
        }
    )


#
# Kinds
#


@pytest.mark.parametrize(
    ("outputs", "kind"),
    [
        pytest.param({ModelModality.TEXT}, None, id="language"),
        pytest.param({ModelModality.TEXT, ModelModality.IMAGE}, None, id="language with images"),
        pytest.param({ModelModality.DECISION}, ModelModality.DECISION, id="decision"),
        pytest.param({ModelModality.EMBEDDINGS}, ModelModality.EMBEDDINGS, id="embedding"),
        pytest.param(set(), None, id="no outputs"),
    ],
)
def test_a_models_outputs_say_its_kind(
    outputs: set[ModelModality],
    kind: ModelModality | None,
) -> None:
    assert model_kind(frozenset(outputs)) == kind


def test_the_kinds_of_their_own_are_decisions_and_embeddings() -> None:
    assert {ModelModality.DECISION, ModelModality.EMBEDDINGS} == KIND_MODALITIES


#
# Requests
#


def test_a_request_embeds_at_least_one_text_with_something_in_it() -> None:
    assert EmbeddingRequest(texts=("Earth is round.",)).dimensions is None
    assert EmbeddingRequest(texts=("Earth is round.",), dimensions=256).dimensions == 256

    with pytest.raises(ValidationError):
        EmbeddingRequest(texts=())

    with pytest.raises(ValidationError, match="besides whitespace"):
        EmbeddingRequest(texts=("Earth is round.", "  "))

    with pytest.raises(ValidationError):
        EmbeddingRequest(texts=("Earth is round.",), dimensions=0)


#
# Responses
#


def test_a_response_holds_one_vector_per_text_of_one_dimension() -> None:
    embedded = response()

    assert embedded.dimensions == 2
    assert embedded.vectors == ((0.6, 0.8), (1.0, 0.0))


@pytest.mark.parametrize(
    "vectors",
    [
        pytest.param([], id="no vectors"),
        pytest.param([[]], id="an empty vector"),
        pytest.param([[0.6, 0.8], [1.0]], id="two dimensions"),
    ],
)
def test_a_response_of_no_vectors_or_ragged_ones_is_refused(
    vectors: list[list[float]],
) -> None:
    with pytest.raises(ValidationError):
        response(vectors=vectors)


def test_a_response_with_no_cost_has_no_basis() -> None:
    assert response(estimated_cost_usd=None, cost_basis=None).estimated_cost_usd is None

    with pytest.raises(ValidationError):
        response(estimated_cost_usd=None, cost_basis="estimated")


#
# Similarity
#


@pytest.mark.parametrize(
    ("first", "second", "similarity"),
    [
        pytest.param([1.0, 0.0], [2.0, 0.0], 1.0, id="the same direction"),
        pytest.param([1.0, 0.0], [0.0, 3.0], 0.0, id="at right angles"),
        pytest.param([1.0, 0.0], [-1.0, 0.0], -1.0, id="opposite"),
        pytest.param([0.6, 0.8], [1.0, 0.0], 0.6, id="between"),
    ],
)
def test_cosine_similarity_is_how_alike_two_vectors_point(
    first: list[float],
    second: list[float],
    similarity: float,
) -> None:
    assert cosine_similarity(first, second) == pytest.approx(similarity)


def test_vectors_of_two_dimensions_or_of_zeros_cannot_be_compared() -> None:
    with pytest.raises(ValueError, match="2 and 3 dimensions"):
        cosine_similarity([1.0, 0.0], [1.0, 0.0, 0.0])

    with pytest.raises(ValueError, match="points nowhere"):
        cosine_similarity([0.0, 0.0], [1.0, 0.0])


#
# The deterministic embedding model
#


def embed(
    *texts: str,
    dimensions: int | None = None,
) -> EmbeddingResponse:
    """Embed texts with the deterministic model."""

    model: EmbeddingModel = DeterministicEmbeddingModel()

    return asyncio.run(model.embed(EmbeddingRequest(texts=texts, dimensions=dimensions)))


def test_the_deterministic_model_gives_each_text_its_own_unit_vector_every_time() -> None:
    first = embed("Earth is round.", "The president is…", "Earth is round.")

    assert first.dimensions == DETERMINISTIC_EMBEDDING_DIMENSIONS
    assert first.vectors[0] == first.vectors[2]
    assert first.vectors[0] != first.vectors[1]
    assert all(
        math.isclose(math.fsum(value * value for value in vector), 1.0) for vector in first.vectors
    )
    assert embed("Earth is round.").vectors[0] == first.vectors[0]
    assert cosine_similarity(first.vectors[0], first.vectors[2]) == pytest.approx(1.0)


def test_the_deterministic_model_gives_the_dimension_asked_and_charges_nothing() -> None:
    embedded = embed("Earth is round.", dimensions=40)

    assert embedded.dimensions == 40
    assert (embedded.estimated_cost_usd, embedded.cost_basis) == (0.0, "billed")
    assert embedded.prompt_tokens == 3
