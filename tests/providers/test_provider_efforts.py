"""Tests that providers list the efforts their models take, and ask for them (ADR 0152).

Each provider says which efforts a model takes as its listing does:
OpenRouter by `reasoning` among its supported parameters, the AI Gateway by
its effort reasoning option's values, Anthropic by its effort capability,
Ollama by a model's `thinking` capability, and a local server's model as
the document declares it. Each sends the effort its own way, and a request
without one is as it always was.
"""

import asyncio
import copy
import json
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

from azathoth.providers import (
    DEFAULT_OLLAMA_URL,
    EVERY_EFFORT,
    AIGatewayModelDirectory,
    AIGatewayModelRegistryLoader,
    AnthropicLanguageModel,
    AnthropicModelRegistryLoader,
    LocalModelDirectory,
    ModelCatalog,
    ModelEffort,
    OllamaModelRegistryLoader,
    OpenAICompatibleConfiguration,
    OpenAICompatibleLanguageModel,
    OpenRouterConfiguration,
    OpenRouterLanguageModel,
    OpenRouterModelDirectory,
    OpenRouterModelRegistryLoader,
    Prompt,
    ProviderModel,
    anthropic_request,
    efforts_named,
    load_local_models,
    model_metadata_from_provider_model,
    openai_compatible_request,
    openrouter_request,
)
from tests.providers import test_ai_gateway as gateway_tests
from tests.providers import test_anthropic as anthropic_tests
from tests.providers import test_anthropic_directory as anthropic_listing
from tests.providers import test_local_servers as local_tests
from tests.providers import test_ollama as ollama_tests
from tests.providers.test_openrouter_directory import create_model_payload

PROMPT = Prompt(text="Classify this.")

CHAT = {
    "model": "example/thinker",
    "choices": [{"message": {"role": "assistant", "content": "positive"}}],
    "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
}


def recording(
    seen: list[dict[str, Any]],
    answer: dict[str, Any],
) -> httpx.MockTransport:
    """Return a stand-in that records every request's body and gives one answer."""

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))

        return httpx.Response(200, json=answer)

    return httpx.MockTransport(handler)


# The efforts a provider names


def test_a_providers_names_for_its_levels_become_the_efforts_azathoth_asks_for() -> None:
    assert efforts_named(["none", "minimal", "low", "medium", "high", "xhigh", "max"]) == (
        EVERY_EFFORT
    )
    assert efforts_named(["low", "turbo"]) == frozenset({ModelEffort.LOW})
    assert efforts_named([]) == frozenset()
    assert frozenset(ModelEffort) == EVERY_EFFORT


# OpenAI-shaped APIs: the AI Gateway, Ollama and local servers


def test_an_openai_shaped_request_asks_for_an_effort_as_reasoning_effort() -> None:
    asked = openai_compatible_request(
        "example/thinker",
        PROMPT,
        identifier="gateway/example/thinker",
        reads_pdfs=False,
        effort=ModelEffort.LOW,
    )
    plain = openai_compatible_request(
        "example/thinker", PROMPT, identifier="gateway/example/thinker", reads_pdfs=False
    )

    assert asked["reasoning_effort"] == "low"
    assert plain == {
        "model": "example/thinker",
        "messages": [{"role": "user", "content": "Classify this."}],
    }


def test_an_openai_shaped_model_at_an_effort_asks_for_it_on_every_request() -> None:
    seen: list[dict[str, Any]] = []
    model = OpenAICompatibleLanguageModel(
        OpenAICompatibleConfiguration(base_url="https://example.test/v1"),
        provider="gateway",
        model="example/thinker",
        transport=recording(seen, CHAT),
    )
    variant = model.at_effort(ModelEffort.HIGH)

    reply = asyncio.run(variant.complete(PROMPT))
    asyncio.run(model.complete(PROMPT))

    assert variant.effort is ModelEffort.HIGH
    assert model.effort is None
    assert [body.get("reasoning_effort") for body in seen] == ["high", None]
    assert (reply.provider, reply.model) == ("gateway", "example/thinker")


def test_the_gateway_lists_the_efforts_its_catalog_gives_a_model() -> None:
    thinking = {
        **gateway_tests.SONNET,
        "tags": ["reasoning"],
        "reasoning_options": [
            {"type": "effort", "values": ["none", "low", "medium", "high", "xhigh", "max"]},
            {"type": "budget_tokens", "min": 1024, "max": 64000},
        ],
    }
    catalog = {"object": "list", "data": [thinking, gateway_tests.UNPRICED]}
    models = gateway_tests.listed(catalog=httpx.Response(200, json=catalog))

    assert models[str(thinking["id"])].efforts == {
        ModelEffort.LOW,
        ModelEffort.MEDIUM,
        ModelEffort.HIGH,
    }
    assert models[str(gateway_tests.UNPRICED["id"])].efforts == frozenset()


def test_the_gateway_runs_a_variant_asking_for_its_effort() -> None:
    seen: list[httpx.Request] = []
    thinking = {
        **gateway_tests.SONNET,
        "reasoning_options": [{"type": "effort", "values": ["low", "high"]}],
    }
    catalog = {"object": "list", "data": [thinking]}
    transport = gateway_tests.gateway(seen, catalog=httpx.Response(200, json=catalog))
    directory = AIGatewayModelDirectory(gateway_tests.CONFIGURATION, transport=transport)
    listed = asyncio.run(directory.models())
    registry = AIGatewayModelRegistryLoader(
        gateway_tests.CONFIGURATION, transport=transport
    ).load_registry(ModelCatalog(models=tuple(map(model_metadata_from_provider_model, listed))))
    variant = registry.get(f"{listed[0].identifier}@low")

    assert variant is not None

    asyncio.run(variant.complete(PROMPT))

    assert json.loads(seen[-1].content)["reasoning_effort"] == "low"


def test_ollama_lists_low_medium_and_high_for_a_model_that_thinks() -> None:
    models = ollama_tests.listed()

    assert models["gemma4:latest"].efforts == {
        ModelEffort.LOW,
        ModelEffort.MEDIUM,
        ModelEffort.HIGH,
    }
    assert models["llama3.3:70b"].efforts == frozenset()


def test_ollama_runs_a_variant_asking_for_its_effort() -> None:
    seen: list[httpx.Request] = []
    transport = ollama_tests.ollama(seen)
    listed = ollama_tests.listed()
    registry = OllamaModelRegistryLoader(DEFAULT_OLLAMA_URL, transport=transport).load_registry(
        ModelCatalog(models=tuple(map(model_metadata_from_provider_model, listed.values())))
    )
    variant = registry.get("ollama/gemma4:latest@medium")

    assert variant is not None

    asyncio.run(variant.complete(PROMPT))

    assert json.loads(seen[-1].content)["reasoning_effort"] == "medium"


def test_a_local_servers_model_takes_the_efforts_the_document_declares(
    tmp_path: Path,
) -> None:
    document = copy.deepcopy(local_tests.DOCUMENT)
    document["servers"]["studio"]["models"]["qwen3-32b"]["efforts"] = ["low", "high"]
    directory = LocalModelDirectory(
        load_local_models(local_tests.write(tmp_path, document)),
        local_tests.environment(tmp_path),
        transport=local_tests.servers([]),
    )
    models = {model.model: model for model in asyncio.run(directory.models())}

    assert models["studio/qwen3-32b"].efforts == {ModelEffort.LOW, ModelEffort.HIGH}
    assert models["studio/phi-4-mini"].efforts == frozenset()
    assert models["gpu-box/Qwen/Qwen3-8B"].efforts == frozenset()


# OpenRouter


def test_openrouter_asks_for_an_effort_as_its_reasoning_effort() -> None:
    assert openrouter_request("example/thinker", PROMPT, effort=ModelEffort.MINIMAL)[
        "reasoning"
    ] == {"effort": "minimal"}
    assert "reasoning" not in openrouter_request("example/thinker", PROMPT)


def test_openrouter_lists_every_effort_for_a_model_that_takes_reasoning() -> None:
    thinking = create_model_payload(model="example/thinker")
    thinking["supported_parameters"] = ["reasoning", "include_reasoning", "tools"]
    plain = create_model_payload(model="example/plain")

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/embeddings/models"):
            return httpx.Response(404)

        return httpx.Response(200, json={"data": [thinking, plain]})

    directory = OpenRouterModelDirectory(
        OpenRouterConfiguration(api_key=SecretStr("test-key")),
        transport=httpx.MockTransport(handler),
    )
    models = {model.model: model for model in asyncio.run(directory.models())}

    assert models["example/thinker"].efforts == EVERY_EFFORT
    assert models["example/plain"].efforts == frozenset()


def test_openrouter_runs_a_variant_asking_for_its_effort() -> None:
    seen: list[dict[str, Any]] = []
    configuration = OpenRouterConfiguration(api_key=SecretStr("test-key"))
    model = OpenRouterLanguageModel(
        configuration, "example/thinker", transport=recording(seen, CHAT)
    )
    variant = model.at_effort(ModelEffort.HIGH)

    asyncio.run(variant.complete(PROMPT))

    assert variant.effort is ModelEffort.HIGH
    assert seen[0]["reasoning"] == {"effort": "high"}


def test_openrouters_registry_runs_a_variant_of_a_model_in_its_catalog() -> None:
    catalog = ModelCatalog(
        models=(
            model_metadata_from_provider_model(
                ProviderModel(
                    provider="openrouter",
                    model="example/thinker",
                    display_name="Thinker",
                    efforts=EVERY_EFFORT,
                )
            ),
        )
    )
    registry = OpenRouterModelRegistryLoader(
        OpenRouterConfiguration(api_key=SecretStr("test-key"))
    ).load_registry(catalog)
    variant = registry.get("openrouter/example/thinker@low")

    assert isinstance(variant, OpenRouterLanguageModel)
    assert variant.effort is ModelEffort.LOW


# Anthropic


def test_anthropic_asks_for_an_effort_as_output_config_effort() -> None:
    asked = anthropic_request("claude-sonnet-5", PROMPT, max_tokens=1000, effort=ModelEffort.LOW)

    assert asked["output_config"] == {"effort": "low"}
    assert "output_config" not in anthropic_request("claude-sonnet-5", PROMPT, max_tokens=1000)


def test_anthropic_lists_the_efforts_its_effort_capability_supports() -> None:
    def effort(supported: bool, **levels: bool) -> dict[str, Any]:
        return {
            "supported": supported,
            **{level: {"supported": levels.get(level, False)} for level in ("low", "medium")},
            "high": {"supported": levels.get("high", False)},
            "xhigh": {"supported": True},
            "max": {"supported": True},
        }

    opus = anthropic_listing.listed_model("claude-opus-5-5", name="Claude Opus 5.5")
    opus["capabilities"]["effort"] = effort(True, low=True, medium=True, high=True)
    partial = anthropic_listing.listed_model("claude-partial-1", name="Partial")
    partial["capabilities"]["effort"] = effort(True, low=True, high=True)
    off = anthropic_listing.listed_model("claude-off-1", name="Off")
    off["capabilities"]["effort"] = effort(False, low=True)
    pages = {"data": [opus, partial, off, anthropic_listing.BARE], "has_more": False}
    models = anthropic_listing.listed(answer=httpx.Response(200, json=pages))

    assert models["claude-opus-5-5"].efforts == {
        ModelEffort.LOW,
        ModelEffort.MEDIUM,
        ModelEffort.HIGH,
    }
    assert models["claude-partial-1"].efforts == {ModelEffort.LOW, ModelEffort.HIGH}
    assert models["claude-off-1"].efforts == frozenset()
    assert models["claude-bare-1"].efforts == frozenset()


def test_anthropic_runs_a_variant_asking_for_its_effort() -> None:
    seen: list[dict[str, Any]] = []
    model = AnthropicLanguageModel(
        anthropic_tests.CONFIGURATION,
        model=anthropic_tests.MODEL,
        transport=recording(seen, anthropic_tests.message()),
    )
    variant = model.at_effort(ModelEffort.MEDIUM)

    reply = asyncio.run(variant.complete(PROMPT))
    asyncio.run(model.complete(PROMPT))

    assert variant.effort is ModelEffort.MEDIUM
    assert [body.get("output_config") for body in seen] == [{"effort": "medium"}, None]
    assert reply.text == "positive"


def test_anthropics_registry_runs_a_variant_of_a_model_in_its_catalog() -> None:
    catalog = ModelCatalog(
        models=(
            model_metadata_from_provider_model(
                ProviderModel(
                    provider="anthropic",
                    model="claude-opus-5-5",
                    display_name="Claude Opus 5.5",
                    efforts=frozenset({ModelEffort.LOW}),
                )
            ),
        )
    )
    registry = AnthropicModelRegistryLoader(anthropic_tests.CONFIGURATION).load_registry(catalog)
    variant = registry.get("anthropic/claude-opus-5-5@low")

    assert isinstance(variant, AnthropicLanguageModel)
    assert variant.effort is ModelEffort.LOW
