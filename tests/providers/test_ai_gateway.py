"""Tests for the Vercel AI Gateway (ADR 0144).

The Gateway is reached through a stand-in that answers as its documented
API does: the catalog at `GET /v1/models` and completions at
`POST /v1/chat/completions`.
"""

import asyncio
import base64
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from azathoth.inputs import ContentRef, content_bytes_digest
from azathoth.providers import (
    AI_GATEWAY_API_KEY_VARIABLE,
    AI_GATEWAY_BASE_URL,
    AI_GATEWAY_PROVIDER,
    AIGatewayIntegration,
    AIGatewayModelDirectory,
    AIGatewayModelRegistryLoader,
    ContentPart,
    EmbeddingRequest,
    ModelCapability,
    ModelCatalog,
    ModelDiscoveryError,
    ModelMetadata,
    ModelModality,
    ModelPricing,
    OpenAICompatibleConfiguration,
    Prompt,
    ProviderModelDirectory,
    TextPart,
    UnsupportedModelRequestError,
    giving_prompt_content,
    model_metadata_from_provider_model,
)

CONFIGURATION = OpenAICompatibleConfiguration(
    base_url=AI_GATEWAY_BASE_URL,
    api_key=SecretStr("test-gateway-key"),
)

SONNET = {
    "id": "anthropic/claude-sonnet-5",
    "object": "model",
    "owned_by": "anthropic",
    "name": "Claude Sonnet 5",
    "context_window": 200000,
    "max_tokens": 64000,
    "type": "language",
    "tags": ["file-input", "tool-use", "reasoning", "vision"],
    "modalities": {"input": ["text", "image", "pdf"], "output": ["text"]},
    "supported_parameters": ["structured_outputs", "reasoning"],
    "pricing": {
        "input": "0.000003",
        "output": "0.000015",
        "input_cache_read": "0.0000003",
        "input_cache_write": "0.00000375",
    },
}

TIERED = {
    "id": "google/gemini-3.1-pro-preview",
    "object": "model",
    "owned_by": "google",
    "name": "Gemini 3.1 Pro Preview",
    "context_window": 1000000,
    "max_tokens": 64000,
    "type": "language",
    "tags": ["tool-use"],
    "modalities": {"input": ["text"], "output": ["text"]},
    "pricing": {
        "input": "0.000002",
        "output": "0.000012",
        "input_tiers": [
            {"cost": "0.000002", "min": 0, "max": 200000},
            {"cost": "0.000004", "min": 200000},
        ],
    },
}

UNPRICED = {
    "id": "example/router",
    "object": "model",
    "owned_by": "example",
    "name": "Router",
    "context_window": 0,
    "type": "language",
    "tags": [],
    "modalities": {"input": ["text"], "output": ["text"]},
    "pricing": {"input": "-1", "output": "-1"},
}

EMBEDDING = {
    "id": "openai/text-embedding-3-small",
    "object": "model",
    "owned_by": "openai",
    "name": "Text Embedding 3 Small",
    "type": "embedding",
    "pricing": {"input": "0.00000002"},
}

JEV = {
    "id": "typesafe-ai/jev",
    "object": "model",
    "owned_by": "typesafe-ai",
    "name": "Jev",
    "context_window": 32000,
    "type": "decision",
    "pricing": {"input": "0.00000004"},
}

CATALOG = {"object": "list", "data": [SONNET, TIERED, UNPRICED, EMBEDDING, JEV]}

PDF = b"%PDF-1.7\n%%EOF\n"

DOCUMENT = ContentRef(
    digest=content_bytes_digest(PDF),
    media_type="application/pdf",
    size_bytes=len(PDF),
)


def gateway(
    seen: list[httpx.Request],
    *,
    catalog: httpx.Response | None = None,
) -> httpx.MockTransport:
    """Return a stand-in Gateway that records every request."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        if request.url.path.endswith("/models"):
            return catalog if catalog is not None else httpx.Response(200, json=CATALOG)

        return httpx.Response(
            200,
            json={
                "id": "gen_01",
                "model": json.loads(request.content)["model"],
                "choices": [{"message": {"role": "assistant", "content": "positive"}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100},
            },
        )

    return httpx.MockTransport(handler)


def listed(
    seen: list[httpx.Request] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Return the Gateway's models, as the directory lists them, by model."""

    directory = AIGatewayModelDirectory(
        CONFIGURATION,
        transport=gateway(seen if seen is not None else [], **kwargs),
    )

    return {model.model: model for model in asyncio.run(directory.models())}


#
# Discovery
#


def test_the_directory_is_the_gateways() -> None:
    directory: ProviderModelDirectory = AIGatewayModelDirectory(CONFIGURATION)

    assert directory.provider == AI_GATEWAY_PROVIDER == "ai-gateway"


def test_the_catalog_is_read_with_the_key() -> None:
    seen: list[httpx.Request] = []

    listed(seen)

    (request,) = seen

    assert request.method == "GET"
    assert str(request.url) == f"{AI_GATEWAY_BASE_URL}/models"
    assert request.headers["Authorization"] == "Bearer test-gateway-key"


def test_language_decision_and_embedding_models_are_listed() -> None:
    assert sorted(listed()) == [
        "anthropic/claude-sonnet-5",
        "example/router",
        "google/gemini-3.1-pro-preview",
        "openai/text-embedding-3-small",
        "typesafe-ai/jev",
    ]


def test_an_embedding_model_takes_text_gives_embeddings_and_is_priced_by_its_input() -> None:
    embedding = listed()["openai/text-embedding-3-small"]

    assert embedding.identifier == "ai-gateway/openai/text-embedding-3-small"
    assert embedding.display_name == "Text Embedding 3 Small"
    assert embedding.input_modalities == {ModelModality.TEXT}
    assert embedding.output_modalities == {ModelModality.EMBEDDINGS}
    assert embedding.pricing is not None
    assert embedding.pricing.input_usd_per_million_tokens == pytest.approx(0.02)
    assert embedding.pricing.output_usd_per_million_tokens == 0.0


def test_a_decision_model_takes_text_gives_decisions_and_is_priced_by_its_input() -> None:
    jev = listed()["typesafe-ai/jev"]

    assert jev.identifier == "ai-gateway/typesafe-ai/jev"
    assert jev.display_name == "Jev"
    assert jev.input_modalities == {ModelModality.TEXT}
    assert jev.output_modalities == {ModelModality.DECISION}
    assert jev.capabilities == frozenset()
    assert jev.context_window_tokens == 32000
    assert jev.maximum_output_tokens is None
    assert jev.pricing is not None
    assert jev.pricing.input_usd_per_million_tokens == pytest.approx(0.04)
    assert jev.pricing.output_usd_per_million_tokens == 0.0


def test_a_language_model_priced_for_its_input_alone_is_unpriced() -> None:
    half = {**SONNET, "id": "example/half-priced", "pricing": {"input": "0.000001"}}

    assert (
        listed(catalog=httpx.Response(200, json={"data": [half]}))["example/half-priced"].pricing
        is None
    )


def test_a_model_is_described_as_the_gateway_describes_it() -> None:
    model = listed()["anthropic/claude-sonnet-5"]

    assert model.provider == "ai-gateway"
    assert model.display_name == "Claude Sonnet 5"
    assert model.input_modalities == {ModelModality.TEXT, ModelModality.IMAGE, ModelModality.FILE}
    assert model.output_modalities == {ModelModality.TEXT}
    assert model.capabilities == {
        ModelCapability.TOOL_USE,
        ModelCapability.VISION,
        ModelCapability.STRUCTURED_OUTPUT,
    }
    assert model.context_window_tokens == 200000
    assert model.maximum_output_tokens == 64000


def test_prices_per_token_become_prices_per_million_with_the_cached_rate() -> None:
    pricing = listed()["anthropic/claude-sonnet-5"].pricing

    assert pricing is not None
    assert pricing.input_usd_per_million_tokens == pytest.approx(3.0)
    assert pricing.output_usd_per_million_tokens == pytest.approx(15.0)
    assert pricing.cached_input_usd_per_million_tokens == pytest.approx(0.3)


def test_a_model_priced_in_tiers_takes_its_base_price() -> None:
    assert listed()["google/gemini-3.1-pro-preview"].pricing == ModelPricing(
        input_usd_per_million_tokens=2.0,
        output_usd_per_million_tokens=12.0,
    )


def test_a_model_with_no_usable_price_or_limits_is_unpriced_and_unlimited() -> None:
    model = listed()["example/router"]

    assert model.pricing is None
    assert model.context_window_tokens is None
    assert model.maximum_output_tokens is None


def test_one_model_is_found_by_its_identifier() -> None:
    directory = AIGatewayModelDirectory(CONFIGURATION, transport=gateway([]))

    found = asyncio.run(directory.model("anthropic/claude-sonnet-5"))

    assert found is not None
    assert found.display_name == "Claude Sonnet 5"
    jev = asyncio.run(directory.model("typesafe-ai/jev"))

    assert jev is not None
    assert jev.output_modalities == {ModelModality.DECISION}
    assert asyncio.run(directory.model("nobody/nothing")) is None


@pytest.mark.parametrize(
    "catalog",
    [
        httpx.Response(401, json={"error": {"message": "bad key"}}),
        httpx.Response(200, text="<html>bad gateway</html>"),
        httpx.Response(200, json={"object": "list"}),
    ],
    ids=["refused", "not json", "no data"],
)
def test_a_catalog_that_cannot_be_read_is_a_discovery_error(
    catalog: httpx.Response,
) -> None:
    with pytest.raises(ModelDiscoveryError, match="AI Gateway"):
        listed(catalog=catalog)


#
# Running
#


def catalog_of(
    *models: dict[str, Any],
) -> ModelCatalog:
    """Return a catalog of Gateway models, as discovery would record them."""

    directory = AIGatewayModelDirectory(CONFIGURATION, transport=gateway([]))
    discovered = {model.model: model for model in asyncio.run(directory.models())}
    other = ModelMetadata(provider="openrouter", model="openai/gpt-test", display_name="Test")

    return ModelCatalog(
        models=(
            *(model_metadata_from_provider_model(discovered[model["id"]]) for model in models),
            other,
        )
    )


def test_the_registry_builds_a_decision_model_not_a_language_model_for_jev() -> None:
    registry = AIGatewayModelRegistryLoader(CONFIGURATION).load_registry(catalog_of(SONNET, JEV))

    assert registry.identifiers == ("ai-gateway/anthropic/claude-sonnet-5",)
    assert registry.get("ai-gateway/typesafe-ai/jev") is None
    assert registry.decision_identifiers == ("ai-gateway/typesafe-ai/jev",)


def test_the_registry_builds_an_embedding_model_for_an_embedding_model() -> None:
    registry = AIGatewayModelRegistryLoader(CONFIGURATION).load_registry(
        catalog_of(SONNET, JEV, EMBEDDING)
    )

    assert registry.identifiers == ("ai-gateway/anthropic/claude-sonnet-5",)
    assert registry.decision_identifiers == ("ai-gateway/typesafe-ai/jev",)
    assert registry.embedding_identifiers == ("ai-gateway/openai/text-embedding-3-small",)


def test_a_gateway_embedding_model_embeds_at_the_gateways_bill() -> None:
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        if request.url.path.endswith("/models"):
            return httpx.Response(200, json=CATALOG)

        return httpx.Response(
            200,
            json={
                "object": "list",
                "data": [{"object": "embedding", "index": 0, "embedding": [-0.0038, 0.021]}],
                "model": "openai/text-embedding-3-small",
                "usage": {"prompt_tokens": 6, "total_tokens": 6},
                "providerMetadata": {"gateway": {"routing": {}, "cost": "0.00000012"}},
            },
        )

    registry = AIGatewayModelRegistryLoader(
        CONFIGURATION, transport=httpx.MockTransport(handler)
    ).load_registry(catalog_of(EMBEDDING))
    embedder = registry.get_embedding("ai-gateway/openai/text-embedding-3-small")

    assert embedder is not None

    embedded = asyncio.run(embedder.embed(EmbeddingRequest(texts=("Sunny day at the beach",))))

    (request,) = seen

    assert str(request.url) == f"{AI_GATEWAY_BASE_URL}/embeddings"
    assert embedded.vectors == ((-0.0038, 0.021),)
    assert embedded.estimated_cost_usd == pytest.approx(0.00000012)
    assert embedded.cost_basis == "billed"


def test_the_registry_runs_only_the_gateways_models() -> None:
    registry = AIGatewayModelRegistryLoader(CONFIGURATION).load_registry(catalog_of(SONNET, TIERED))

    assert registry.identifiers == (
        "ai-gateway/anthropic/claude-sonnet-5",
        "ai-gateway/google/gemini-3.1-pro-preview",
    )


def test_a_gateway_model_completes_through_chat_completions_at_its_price() -> None:
    seen: list[httpx.Request] = []
    registry = AIGatewayModelRegistryLoader(CONFIGURATION, transport=gateway(seen)).load_registry(
        catalog_of(SONNET)
    )
    model = registry.get("ai-gateway/anthropic/claude-sonnet-5")

    assert model is not None

    reply = asyncio.run(model.complete(Prompt(text="Classify this.")))

    (request,) = seen

    assert str(request.url) == f"{AI_GATEWAY_BASE_URL}/chat/completions"
    assert json.loads(request.content)["model"] == "anthropic/claude-sonnet-5"
    assert reply.provider == "ai-gateway"
    assert reply.model == "anthropic/claude-sonnet-5"
    assert reply.estimated_cost_usd == pytest.approx((1000 * 3.0 + 100 * 15.0) / 1_000_000)
    assert reply.cost_basis == "estimated"


def test_a_model_that_reads_pdfs_is_sent_them_and_one_that_does_not_is_not() -> None:
    registry = AIGatewayModelRegistryLoader(CONFIGURATION, transport=gateway([])).load_registry(
        catalog_of(SONNET, TIERED)
    )
    prompt = Prompt(parts=(TextPart(text="Summarize."), ContentPart(content=DOCUMENT)))
    reads = registry.get("ai-gateway/anthropic/claude-sonnet-5")
    does_not = registry.get("ai-gateway/google/gemini-3.1-pro-preview")

    assert reads is not None
    assert does_not is not None

    with giving_prompt_content({DOCUMENT.digest: PDF}):
        assert asyncio.run(reads.complete(prompt)).text == "positive"

        with pytest.raises(UnsupportedModelRequestError):
            asyncio.run(does_not.complete(prompt))


def test_a_pdf_is_sent_to_the_gateway_as_a_file() -> None:
    seen: list[httpx.Request] = []
    registry = AIGatewayModelRegistryLoader(CONFIGURATION, transport=gateway(seen)).load_registry(
        catalog_of(SONNET)
    )
    model = registry.get("ai-gateway/anthropic/claude-sonnet-5")

    assert model is not None

    with giving_prompt_content({DOCUMENT.digest: PDF}):
        asyncio.run(
            model.complete(Prompt(parts=(TextPart(text="Read."), ContentPart(content=DOCUMENT))))
        )

    content = json.loads(seen[0].content)["messages"][0]["content"]
    encoded = base64.b64encode(PDF).decode("ascii")

    assert content[1] == {
        "type": "file",
        "file": {
            "filename": "document-1.pdf",
            "file_data": f"data:application/pdf;base64,{encoded}",
        },
    }


#
# The integration
#


@pytest.mark.parametrize(
    ("environment", "enabled"),
    [
        ({AI_GATEWAY_API_KEY_VARIABLE: "gw-key"}, True),
        ({AI_GATEWAY_API_KEY_VARIABLE: ""}, False),
        ({}, False),
    ],
)
def test_the_gateway_is_on_when_its_key_is_set(
    environment: dict[str, str],
    enabled: bool,
) -> None:
    assert AIGatewayIntegration().enabled(environment) is enabled


def test_the_integration_reaches_the_gateway_with_its_key() -> None:
    integration = AIGatewayIntegration()

    assert integration.name == "ai-gateway"
    assert integration.variables == (AI_GATEWAY_API_KEY_VARIABLE,)
    assert integration.directory({AI_GATEWAY_API_KEY_VARIABLE: "gw-key"}).provider == "ai-gateway"

    with pytest.raises(ValueError, match="is off"):
        integration.directory({})
