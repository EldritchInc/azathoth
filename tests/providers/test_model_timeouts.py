"""Tests that a hosted provider gives a model call as long as it is told to, and a listing less.

A model that thinks before it answers can take minutes. Every hosted
provider gives one call `AZATHOTH_MODEL_TIMEOUT_SECONDS`, 600 seconds when
it is not set, and never more than 30 to list its models. A value that is
not a number of seconds above zero stops the provider from being reached,
naming the variable. A server on your own hardware keeps its own timeout.
"""

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from azathoth.api.providers import ProviderSettings
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.providers import (
    HOSTED_MODEL_TIMEOUT_SECONDS,
    MODEL_TIMEOUT_VARIABLE,
    AIGatewayIntegration,
    AnthropicIntegration,
    BedrockConfiguration,
    BedrockDriver,
    BedrockIntegration,
    GoogleIntegration,
    LanguageModelRegistry,
    MistralIntegration,
    ModelCatalog,
    ModelTimeoutError,
    NanoGPTIntegration,
    OllamaIntegration,
    OpenAIIntegration,
    OpenRouterConfiguration,
    OpenRouterIntegration,
    OpenRouterLanguageModel,
    OpenRouterModelDirectory,
    Prompt,
    ProviderIntegration,
    ProviderSetupError,
    XAIIntegration,
    model_timeout_seconds,
    provider_secrets,
)
from azathoth.providers import integration as integrations
from azathoth.providers.ai_gateway import AIGatewayModelDirectory, ai_gateway_configuration
from azathoth.providers.model_timeouts import DISCOVERY_TIMEOUT_SECONDS
from tests.providers.fake_bedrock import FakeBedrockClient

EMPTY = ModelCatalog(models=())

HOSTED: dict[str, tuple[Callable[[], ProviderIntegration], dict[str, str], str]] = {
    "openrouter": (
        OpenRouterIntegration,
        {"OPENROUTER_API_KEY": "sk-or"},
        "OpenRouterModelRegistryLoader",
    ),
    "ai-gateway": (
        AIGatewayIntegration,
        {"AI_GATEWAY_API_KEY": "gw"},
        "AIGatewayModelRegistryLoader",
    ),
    "anthropic": (
        AnthropicIntegration,
        {"ANTHROPIC_API_KEY": "sk-ant"},
        "AnthropicModelRegistryLoader",
    ),
    "openai": (OpenAIIntegration, {"OPENAI_API_KEY": "sk-oa"}, "OpenAIModelRegistryLoader"),
    "google": (GoogleIntegration, {"GEMINI_API_KEY": "gm"}, "GoogleModelRegistryLoader"),
    "mistral": (MistralIntegration, {"MISTRAL_API_KEY": "ms"}, "MistralModelRegistryLoader"),
    "xai": (XAIIntegration, {"XAI_API_KEY": "xa"}, "XAIModelRegistryLoader"),
    "nanogpt": (NanoGPTIntegration, {"NANOGPT_API_KEY": "ng"}, "NanoGPTModelRegistryLoader"),
}
"""Each hosted provider reached over HTTP: its integration, the variable that turns it on,
and the loader its integration hands its timeout to."""

BEDROCK_ON = {"AZATHOTH_BEDROCK": "1", "AWS_REGION": "us-east-1"}


def recorded_timeouts(
    monkeypatch: pytest.MonkeyPatch,
    loader: str,
) -> list[float]:
    """Stand in for one provider's loader, and return the timeouts it is given, as it is made."""

    seen: list[float] = []

    class Loader:
        def __init__(
            self,
            given: Any,
            *,
            timeout_seconds: float | None = None,
        ) -> None:
            seen.append(given.timeout_seconds if timeout_seconds is None else timeout_seconds)

        def load_registry(
            self,
            catalog: ModelCatalog,
        ) -> LanguageModelRegistry:
            return LanguageModelRegistry({})

    monkeypatch.setattr(integrations, loader, Loader)

    return seen


def bedrock_driver(
    made: list[BedrockConfiguration],
) -> Callable[[], BedrockDriver]:
    """Return a driver over a fake client that keeps each configuration it is given."""

    def client(
        configuration: BedrockConfiguration,
    ) -> FakeBedrockClient:
        made.append(configuration)

        return FakeBedrockClient()

    return lambda: BedrockDriver(region=lambda: "us-east-1", client=client)


# What the variable says


@pytest.mark.parametrize(
    "given", ({}, {MODEL_TIMEOUT_VARIABLE: ""}, {MODEL_TIMEOUT_VARIABLE: "  "})
)
def test_a_call_is_given_600_seconds_when_the_variable_says_nothing(
    given: Mapping[str, str],
) -> None:
    assert HOSTED_MODEL_TIMEOUT_SECONDS == 600.0
    assert model_timeout_seconds(given) == 600.0


@pytest.mark.parametrize(("given", "seconds"), (("900", 900.0), (" 1.5 ", 1.5), ("3600", 3600.0)))
def test_a_call_is_given_the_seconds_the_variable_says(
    given: str,
    seconds: float,
) -> None:
    assert model_timeout_seconds({MODEL_TIMEOUT_VARIABLE: given}) == seconds


@pytest.mark.parametrize("given", ("0", "-5", "ten", "inf", "nan", "1e999"))
def test_a_variable_that_is_not_seconds_above_zero_is_refused_by_name(
    given: str,
) -> None:
    with pytest.raises(ModelTimeoutError) as raised:
        model_timeout_seconds({MODEL_TIMEOUT_VARIABLE: given})

    assert str(raised.value) == (
        f"{MODEL_TIMEOUT_VARIABLE} must be a number of seconds above 0, not {given!r}."
    )
    assert isinstance(raised.value, ProviderSetupError)
    assert isinstance(raised.value, ValueError)


# Every hosted provider


@pytest.mark.parametrize("provider", sorted(HOSTED))
def test_every_hosted_provider_gives_a_call_600_seconds_by_default(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
) -> None:
    made, environment, loader = HOSTED[provider]
    seen = recorded_timeouts(monkeypatch, loader)

    made().registry(environment, EMPTY)

    assert seen == [600.0]


@pytest.mark.parametrize("provider", sorted(HOSTED))
def test_every_hosted_provider_gives_a_call_the_seconds_the_variable_says(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
) -> None:
    made, environment, loader = HOSTED[provider]
    seen = recorded_timeouts(monkeypatch, loader)

    made().registry({**environment, MODEL_TIMEOUT_VARIABLE: "900"}, EMPTY)

    assert seen == [900.0]


@pytest.mark.parametrize("provider", sorted(HOSTED))
def test_no_hosted_provider_is_reached_with_a_variable_that_is_not_seconds(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
) -> None:
    made, environment, loader = HOSTED[provider]
    seen = recorded_timeouts(monkeypatch, loader)

    with pytest.raises(ModelTimeoutError):
        made().registry({**environment, MODEL_TIMEOUT_VARIABLE: "soon"}, EMPTY)

    assert seen == []


def test_bedrock_gives_a_call_600_seconds_or_the_seconds_the_variable_says() -> None:
    made: list[BedrockConfiguration] = []
    bedrock = BedrockIntegration(driver=bedrock_driver(made))

    bedrock.registry(BEDROCK_ON, EMPTY)
    bedrock.registry({**BEDROCK_ON, MODEL_TIMEOUT_VARIABLE: "900"}, EMPTY)

    assert [configuration.timeout_seconds for configuration in made] == [600.0, 900.0]


def test_bedrock_is_not_reached_with_a_variable_that_is_not_seconds() -> None:
    made: list[BedrockConfiguration] = []

    with pytest.raises(ModelTimeoutError):
        BedrockIntegration(driver=bedrock_driver(made)).registry(
            {**BEDROCK_ON, MODEL_TIMEOUT_VARIABLE: "0"}, EMPTY
        )

    assert made == []


def test_a_server_on_your_own_hardware_keeps_its_own_timeout() -> None:
    environment = {"AZATHOTH_OLLAMA": "1", MODEL_TIMEOUT_VARIABLE: "soon"}

    registry = OllamaIntegration().registry(environment, EMPTY)

    assert isinstance(registry, LanguageModelRegistry)


# How long a call and a listing wait, as sent


def test_an_openrouter_call_waits_as_long_as_it_is_given() -> None:
    waited: list[dict[str, float]] = []

    async def handler(
        request: httpx.Request,
    ) -> httpx.Response:
        waited.append(request.extensions["timeout"])

        return httpx.Response(
            200,
            json={
                "model": "openai/gpt-test",
                "choices": [{"message": {"role": "assistant", "content": "four"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            },
        )

    model = OpenRouterLanguageModel(
        OpenRouterConfiguration(api_key=SecretStr("sk-or"), timeout_seconds=900.0),
        "openai/gpt-test",
        transport=httpx.MockTransport(handler),
    )

    asyncio.run(model.complete(Prompt(text="Two and two?")))

    assert waited[0]["read"] == 900.0


def test_listing_openrouters_models_waits_30_seconds_at_most() -> None:
    waited: list[dict[str, float]] = []

    async def handler(
        request: httpx.Request,
    ) -> httpx.Response:
        waited.append(request.extensions["timeout"])

        return httpx.Response(200, json={"data": []})

    directory = OpenRouterModelDirectory(
        OpenRouterConfiguration(api_key=SecretStr("sk-or"), timeout_seconds=900.0),
        transport=httpx.MockTransport(handler),
    )

    asyncio.run(directory.models())

    assert waited
    assert {each["read"] for each in waited} == {DISCOVERY_TIMEOUT_SECONDS}


def test_listing_the_gateways_models_waits_30_seconds_at_most() -> None:
    waited: list[dict[str, float]] = []

    async def handler(
        request: httpx.Request,
    ) -> httpx.Response:
        waited.append(request.extensions["timeout"])

        return httpx.Response(200, json={"data": []})

    directory = AIGatewayModelDirectory(
        ai_gateway_configuration("gw", timeout_seconds=900.0),
        transport=httpx.MockTransport(handler),
    )

    asyncio.run(directory.models())

    assert [each["read"] for each in waited] == [DISCOVERY_TIMEOUT_SECONDS]


def test_a_shorter_timeout_than_30_seconds_shortens_a_listing_too() -> None:
    waited: list[dict[str, float]] = []

    async def handler(
        request: httpx.Request,
    ) -> httpx.Response:
        waited.append(request.extensions["timeout"])

        return httpx.Response(200, json={"data": []})

    directory = AIGatewayModelDirectory(
        ai_gateway_configuration("gw", timeout_seconds=5.0),
        transport=httpx.MockTransport(handler),
    )

    asyncio.run(directory.models())

    assert [each["read"] for each in waited] == [5.0]


# The command line and the service API carry it


def test_the_variable_is_kept_with_the_providers_secrets() -> None:
    kept = dict(provider_secrets({MODEL_TIMEOUT_VARIABLE: "900"}))

    assert kept[MODEL_TIMEOUT_VARIABLE].get_secret_value() == "900"


def test_the_command_line_and_the_service_api_hand_the_variable_to_their_providers() -> None:
    environment = {MODEL_TIMEOUT_VARIABLE: "900", "OPENROUTER_API_KEY": "sk-or"}

    for held in (
        CliRuntimeConfiguration.from_environment(environment).provider_environment(),
        ProviderSettings.from_environment(environment).provider_environment(),
    ):
        assert held[MODEL_TIMEOUT_VARIABLE] == "900"
