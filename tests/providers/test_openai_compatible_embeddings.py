"""Tests for embedding models reached through an OpenAI-shaped embeddings API (ADR 0151).

A stand-in answers `POST /embeddings` as OpenAI's embeddings API does: one
vector per text, each with its index, and the tokens read.
"""

import asyncio
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from azathoth.providers import (
    DEFAULT_EMBEDDING_BATCH_SIZE,
    EmbeddingModel,
    EmbeddingRequest,
    EmbeddingResponse,
    ModelExecutionError,
    ModelPricing,
    OpenAICompatibleConfiguration,
    OpenAICompatibleEmbeddingModel,
)

BASE_URL = "https://embeddings.test/v1"

CONFIGURATION = OpenAICompatibleConfiguration(base_url=BASE_URL, api_key=SecretStr("test-key"))

PRICE = ModelPricing(input_usd_per_million_tokens=0.02, output_usd_per_million_tokens=0.0)

CLAIMS = ("Earth is round.", "The Earth is spherical.", "Paris is in France.")


def vector(
    text: str,
    dimensions: int = 3,
) -> list[float]:
    """Return a stand-in vector for a text: its length, then ones."""

    return [float(len(text)), *([1.0] * (dimensions - 1))]


def server(
    seen: list[httpx.Request],
    *,
    reversed_order: bool = False,
    cost: float | None = None,
    reply: httpx.Response | None = None,
) -> httpx.MockTransport:
    """Return a stand-in embeddings API that records every request."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        if reply is not None:
            return reply

        body = json.loads(request.content)
        texts: list[str] = body["input"]
        dimensions = body.get("dimensions", 3)
        data = [
            {"object": "embedding", "index": index, "embedding": vector(text, dimensions)}
            for index, text in enumerate(texts)
        ]
        usage: dict[str, Any] = {
            "prompt_tokens": sum(len(text.split()) for text in texts),
            "total_tokens": sum(len(text.split()) for text in texts),
        }

        if cost is not None:
            usage["cost"] = cost

        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": list(reversed(data)) if reversed_order else data,
                "model": body["model"],
                "usage": usage,
            },
        )

    return httpx.MockTransport(handler)


def model(
    transport: httpx.MockTransport,
    *,
    pricing: ModelPricing | None = PRICE,
    batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE,
    request_model: str | None = None,
) -> OpenAICompatibleEmbeddingModel:
    """Return an embedding model reached through the stand-in."""

    return OpenAICompatibleEmbeddingModel(
        CONFIGURATION,
        provider="test",
        model="openai/text-embedding-3-small",
        request_model=request_model,
        pricing=pricing,
        batch_size=batch_size,
        transport=transport,
    )


def embed(
    embedder: EmbeddingModel,
    *texts: str,
    dimensions: int | None = None,
) -> EmbeddingResponse:
    """Embed texts."""

    return asyncio.run(embedder.embed(EmbeddingRequest(texts=texts, dimensions=dimensions)))


def sent(
    request: httpx.Request,
) -> Any:
    """Return a request's body."""

    return json.loads(request.content)


def test_texts_are_posted_to_the_embeddings_endpoint_with_the_key() -> None:
    seen: list[httpx.Request] = []

    embedded = embed(model(server(seen)), *CLAIMS)

    (request,) = seen

    assert request.method == "POST"
    assert str(request.url) == f"{BASE_URL}/embeddings"
    assert request.headers["Authorization"] == "Bearer test-key"
    assert sent(request) == {
        "model": "openai/text-embedding-3-small",
        "input": list(CLAIMS),
        "encoding_format": "float",
    }
    assert embedded.vectors == tuple(tuple(vector(text)) for text in CLAIMS)
    assert (embedded.provider, embedded.model, embedded.dimensions) == (
        "test",
        "openai/text-embedding-3-small",
        3,
    )


def test_a_server_that_takes_no_key_is_sent_none_and_a_model_its_own_name() -> None:
    seen: list[httpx.Request] = []
    keyless = OpenAICompatibleEmbeddingModel(
        OpenAICompatibleConfiguration(base_url=BASE_URL),
        provider="local",
        model="studio/nomic-embed",
        request_model="nomic-embed-text-v1.5",
        pricing=None,
        transport=server(seen),
    )

    embed(keyless, CLAIMS[0])

    (request,) = seen

    assert "Authorization" not in request.headers
    assert sent(request)["model"] == "nomic-embed-text-v1.5"


def test_a_dimension_is_sent_only_when_asked_for() -> None:
    seen: list[httpx.Request] = []

    embedded = embed(model(server(seen)), CLAIMS[0], dimensions=5)

    assert sent(seen[0])["dimensions"] == 5
    assert embedded.dimensions == 5


def test_vectors_come_back_in_the_order_the_texts_were_given() -> None:
    embedded = embed(model(server([], reversed_order=True)), *CLAIMS)

    assert embedded.vectors == tuple(tuple(vector(text)) for text in CLAIMS)


def test_texts_are_sent_in_batches_and_the_vectors_joined_in_order() -> None:
    seen: list[httpx.Request] = []

    embedded = embed(model(server(seen), batch_size=2), *CLAIMS)

    assert [sent(request)["input"] for request in seen] == [list(CLAIMS[:2]), [CLAIMS[2]]]
    assert embedded.vectors == tuple(tuple(vector(text)) for text in CLAIMS)
    assert embedded.prompt_tokens == sum(len(text.split()) for text in CLAIMS)


def test_a_batch_must_hold_a_text() -> None:
    with pytest.raises(ValueError, match="at least one text"):
        model(server([]), batch_size=0)


#
# Cost
#


def test_without_a_bill_the_cost_is_estimated_from_the_input_price() -> None:
    embedded = embed(model(server([])), *CLAIMS)

    tokens = sum(len(text.split()) for text in CLAIMS)

    assert embedded.estimated_cost_usd == pytest.approx(tokens * 0.02 / 1_000_000)
    assert embedded.cost_basis == "estimated"


def test_a_providers_bill_for_every_batch_is_the_cost() -> None:
    embedded = embed(model(server([], cost=0.000001), batch_size=2), *CLAIMS)

    assert embedded.estimated_cost_usd == pytest.approx(0.000002)
    assert embedded.cost_basis == "billed"


def test_without_a_bill_or_a_price_the_cost_is_unknown() -> None:
    embedded = embed(model(server([]), pricing=None), *CLAIMS)

    assert (embedded.estimated_cost_usd, embedded.cost_basis) == (None, None)


#
# Failures
#


def answering(
    data: list[dict[str, Any]],
) -> httpx.Response:
    """Return a reply of the given vectors."""

    return httpx.Response(200, json={"data": data, "usage": {"prompt_tokens": 3}})


@pytest.mark.parametrize(
    "data",
    [
        pytest.param([{"index": 0, "embedding": [1.0, 0.0]}], id="too few"),
        pytest.param(
            [{"index": index % 2, "embedding": [1.0, 0.0]} for index in range(3)],
            id="an index twice",
        ),
        pytest.param(
            [{"index": index + 1, "embedding": [1.0, 0.0]} for index in range(3)],
            id="indexes past the end",
        ),
    ],
)
def test_a_reply_without_one_vector_per_text_is_refused(
    data: list[dict[str, Any]],
) -> None:
    with pytest.raises(ModelExecutionError, match="one vector for each of the 3 texts"):
        embed(model(server([], reply=answering(data))), *CLAIMS)


def test_vectors_of_two_dimensions_are_refused() -> None:
    ragged = answering(
        [
            {"index": 0, "embedding": [1.0, 0.0]},
            {"index": 1, "embedding": [1.0, 0.0, 0.0]},
            {"index": 2, "embedding": [1.0, 0.0]},
        ]
    )

    with pytest.raises(ModelExecutionError, match="cannot be compared"):
        embed(model(server([], reply=ragged)), *CLAIMS)


def test_vectors_of_another_dimension_than_asked_are_refused() -> None:
    three = answering([{"index": 0, "embedding": [1.0, 0.0, 0.0]}])

    with pytest.raises(ModelExecutionError, match="the 8 asked for"):
        embed(model(server([], reply=three)), CLAIMS[0], dimensions=8)


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param(httpx.Response(200, text="<html>bad gateway</html>"), id="not json"),
        pytest.param(httpx.Response(200, json={"data": []}), id="no usage"),
    ],
)
def test_a_reply_that_is_not_embeddings_is_an_execution_error(
    reply: httpx.Response,
) -> None:
    with pytest.raises(ModelExecutionError, match="invalid response"):
        embed(model(server([], reply=reply)), *CLAIMS)


def test_a_refused_request_names_its_status_and_the_providers_error() -> None:
    refused = httpx.Response(
        400,
        json={
            "error": {
                "message": "This model does not support specifying dimensions.",
                "type": "invalid_request_error",
            }
        },
    )

    with pytest.raises(ModelExecutionError) as raised:
        embed(model(server([], reply=refused)), *CLAIMS)

    assert str(raised.value) == (
        "The embedding request for model 'test/openai/text-embedding-3-small' failed with "
        "status 400: invalid_request_error. "
        'The provider said: "This model does not support specifying dimensions."'
    )


def test_a_refused_request_without_an_error_body_names_its_status() -> None:
    with pytest.raises(ModelExecutionError, match=r"failed with status 503\.$"):
        embed(model(server([], reply=httpx.Response(503, text="unavailable"))), *CLAIMS)


def test_the_ai_gateways_bill_in_its_provider_metadata_is_the_cost() -> None:
    gateway = httpx.Response(
        200,
        json={
            "object": "list",
            "data": [{"object": "embedding", "index": 0, "embedding": [-0.0038, 0.021]}],
            "model": "openai/text-embedding-3-small",
            "usage": {"prompt_tokens": 6, "total_tokens": 6},
            "providerMetadata": {"gateway": {"routing": {}, "cost": "0.00000012"}},
        },
    )

    embedded = embed(model(server([], reply=gateway)), "Sunny day at the beach")

    assert embedded.estimated_cost_usd == pytest.approx(0.00000012)
    assert embedded.cost_basis == "billed"
