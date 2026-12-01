"""Contract tests for embedding texts through the service API (ADR 0151)."""

from collections.abc import Iterator

import pytest

from azathoth import api
from azathoth.cli.embeddings import render_embeddings
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import (
    DeterministicEmbeddingModel,
    DeterministicLanguageModel,
    EmbeddingModel,
    EmbeddingRequest,
    EmbeddingResponse,
    LanguageModelRegistry,
    ModelExecutionError,
    ModelModality,
    ModelPricing,
    ProviderModel,
    cosine_similarity,
)
from tests.api.test_models import ALPHA, StaticDirectory

EMBEDDER = ProviderModel(
    provider="provider-a",
    model="example/embedder",
    display_name="Embedder",
    output_modalities=frozenset({ModelModality.EMBEDDINGS}),
    pricing=ModelPricing(input_usd_per_million_tokens=0.02, output_usd_per_million_tokens=0.0),
)

UNRUNNABLE = ProviderModel(
    provider="provider-a",
    model="example/unrunnable",
    display_name="Unrunnable",
    output_modalities=frozenset({ModelModality.EMBEDDINGS}),
)

CLAIMS = ("Earth is round.", "Paris is in France.", "Earth is round.")


class FailingEmbeddingModel:
    """An embedding model whose provider refuses every request."""

    async def embed(
        self,
        request: EmbeddingRequest,
    ) -> EmbeddingResponse:
        """Fail as a refused request fails."""

        raise ModelExecutionError(
            "The embedding request for model 'provider-a/example/embedder' failed with status 503."
        )


def instance_of(
    location: str,
    embedder: EmbeddingModel | None = None,
) -> api.Azathoth:
    """Return an instance serving Alpha, the embedder and an unrunnable embedding model."""

    return api.Azathoth(
        open_repositories(location),
        directories=(StaticDirectory("provider-a", (ALPHA, EMBEDDER, UNRUNNABLE)),),
        language_models=LanguageModelRegistry(
            models={ALPHA.identifier: DeterministicLanguageModel()},
            embedding_models={
                EMBEDDER.identifier: embedder
                if embedder is not None
                else DeterministicEmbeddingModel(provider="provider-a", model="example/embedder")
            },
        ),
    )


@pytest.fixture
def embedding(
    location: str,
) -> Iterator[api.Azathoth]:
    """Return an instance whose provider serves an embedding model, closed afterwards."""

    with instance_of(location) as instance:
        yield instance


def test_texts_are_embedded_in_their_order_with_the_tokens_and_cost(
    embedding: api.Azathoth,
) -> None:
    embedded = embedding.models.embed(EMBEDDER.identifier, CLAIMS)

    assert isinstance(embedded, api.Embeddings)
    assert embedded.model == "provider-a/example/embedder"
    assert len(embedded.vectors) == 3
    assert embedded.dimensions == len(embedded.vectors[0])
    assert embedded.vectors[0] == embedded.vectors[2]
    assert cosine_similarity(embedded.vectors[0], embedded.vectors[1]) < 1.0
    assert embedded.prompt_tokens == sum(len(claim.split()) for claim in CLAIMS)
    assert (embedded.cost_usd, embedded.cost_basis) == (0.0, "billed")


def test_a_dimension_is_asked_for(
    embedding: api.Azathoth,
) -> None:
    assert embedding.models.embed(EMBEDDER.identifier, CLAIMS[:1], dimensions=32).dimensions == 32


def test_an_embedding_model_need_not_be_in_the_portfolio(
    embedding: api.Azathoth,
) -> None:
    assert embedding.portfolio.list() == ()
    assert embedding.models.embed(EMBEDDER.identifier, CLAIMS[:1]).vectors


@pytest.mark.parametrize(
    ("texts", "dimensions"),
    [
        pytest.param((), None, id="no text"),
        pytest.param(("Earth is round.", " "), None, id="a blank text"),
        pytest.param(("Earth is round.",), 0, id="no dimensions"),
    ],
)
def test_texts_that_cannot_be_embedded_are_an_invalid_argument(
    embedding: api.Azathoth,
    texts: tuple[str, ...],
    dimensions: int | None,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match="at least one text"):
        embedding.models.embed(EMBEDDER.identifier, texts, dimensions=dimensions)


def test_a_model_that_does_not_embed_is_an_invalid_argument(
    embedding: api.Azathoth,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match="is not an embedding model"):
        embedding.models.embed(ALPHA.identifier, CLAIMS)


def test_a_model_no_provider_serves_is_not_found(
    embedding: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match="not currently available"):
        embedding.models.embed("provider-a/example/missing", CLAIMS)


def test_a_served_embedding_model_that_cannot_be_run_here_says_so(
    embedding: api.Azathoth,
) -> None:
    with pytest.raises(api.ProviderConfigurationError, match="cannot be run here"):
        embedding.models.embed(UNRUNNABLE.identifier, CLAIMS)


def test_a_failed_embedding_is_a_provider_unavailable_error(
    location: str,
) -> None:
    with (
        instance_of(location, FailingEmbeddingModel()) as instance,
        pytest.raises(api.ProviderUnavailableError, match="failed with status 503"),
    ):
        instance.models.embed(EMBEDDER.identifier, CLAIMS)


def test_the_command_line_prints_the_model_the_shape_and_the_cost() -> None:
    embedded = api.Embeddings(
        model="ai-gateway/openai/text-embedding-3-small",
        dimensions=1536,
        vectors=((0.1,) * 1536, (0.2,) * 1536),
        prompt_tokens=11,
        cost_usd=0.00000022,
        cost_basis="billed",
    )

    assert render_embeddings(embedded, texts=2) == (
        "Model: ai-gateway/openai/text-embedding-3-small\n"
        "Texts: 2\n"
        "Dimensions: 1536\n"
        "Prompt Tokens: 11\n"
        "Cost: $0.00000022 (billed)"
    )
    assert render_embeddings(
        embedded.model_copy(update={"cost_usd": None, "cost_basis": None}), texts=2
    ).endswith("Cost: unknown")
