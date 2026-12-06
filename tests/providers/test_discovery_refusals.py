"""Tests that a refused model listing says why.

A provider that refused to list its models was reported only as "model
discovery request failed", so a revoked key, a rate limit and an outage read
alike. A refused listing now names its status and what the provider said, and
a connection that failed names how. A message that repeats the key, or
anything else the request sent, is withheld.
"""

import asyncio
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from azathoth.providers import (
    AIGatewayModelDirectory,
    AnthropicConfiguration,
    AnthropicModelDirectory,
    GoogleModelDirectory,
    MistralModelDirectory,
    ModelDiscoveryError,
    NanoGPTModelDirectory,
    OpenAIModelDirectory,
    OpenRouterConfiguration,
    OpenRouterModelDirectory,
    ProviderModelDirectory,
    XAIModelDirectory,
    ai_gateway_configuration,
    openai_configuration,
)
from azathoth.providers.refusals import WITHHELD

KEY = "test-secret-key-0123456789-abcdefghijklmnopqrstuvwxyz"
"""A key long enough that a provider repeating it is caught."""

DirectoryFor = Callable[[httpx.AsyncBaseTransport], ProviderModelDirectory]

DIRECTORIES: dict[str, DirectoryFor] = {
    "AI Gateway": lambda transport: AIGatewayModelDirectory(
        ai_gateway_configuration(KEY), transport=transport
    ),
    "Anthropic": lambda transport: AnthropicModelDirectory(
        AnthropicConfiguration(api_key=SecretStr(KEY)), transport=transport
    ),
    "Google": lambda transport: GoogleModelDirectory(SecretStr(KEY), transport=transport),
    "Mistral": lambda transport: MistralModelDirectory(SecretStr(KEY), transport=transport),
    "NanoGPT": lambda transport: NanoGPTModelDirectory(SecretStr(KEY), transport=transport),
    "OpenAI": lambda transport: OpenAIModelDirectory(
        openai_configuration(KEY), transport=transport
    ),
    "xAI": lambda transport: XAIModelDirectory(SecretStr(KEY), transport=transport),
    "OpenRouter": lambda transport: OpenRouterModelDirectory(
        OpenRouterConfiguration(api_key=SecretStr(KEY), base_url="https://openrouter.test/api/v1"),
        transport=transport,
    ),
}
"""Every directory that lists a provider's models over HTTP, by the name its errors use."""


def refusing(
    status: int,
    body: object,
) -> httpx.MockTransport:
    """Return a provider that refuses every request with a JSON body."""

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handler)


def unreachable() -> httpx.MockTransport:
    """Return a provider that cannot be connected to."""

    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    return httpx.MockTransport(handler)


def refusal(
    directory: ProviderModelDirectory,
) -> str:
    """Return the error a directory raises when listing its models."""

    with pytest.raises(ModelDiscoveryError) as raised:
        asyncio.run(directory.models())

    return str(raised.value)


@pytest.mark.parametrize("name", list(DIRECTORIES))
def test_a_refused_listing_names_its_status_and_what_the_provider_said(
    name: str,
) -> None:
    body = {"error": {"message": "Incorrect API key provided.", "type": "invalid_api_key"}}

    assert refusal(DIRECTORIES[name](refusing(401, body))) == (
        f"{name} model discovery request failed with status 401. "
        'The provider said: "Incorrect API key provided."'
    )


@pytest.mark.parametrize("name", list(DIRECTORIES))
def test_a_refused_listing_without_a_message_names_its_status(
    name: str,
) -> None:
    assert refusal(DIRECTORIES[name](refusing(503, {"error": {"type": "overloaded"}}))) == (
        f"{name} model discovery request failed with status 503."
    )


@pytest.mark.parametrize("name", list(DIRECTORIES))
def test_a_listing_that_could_not_connect_says_how(
    name: str,
) -> None:
    assert refusal(DIRECTORIES[name](unreachable())) == (
        f"{name} model discovery request failed: ConnectError."
    )


@pytest.mark.parametrize("name", list(DIRECTORIES))
def test_a_message_that_repeats_the_key_is_withheld(
    name: str,
) -> None:
    body = {"error": {"message": f"Key {KEY} is not valid for this project."}}

    error = refusal(DIRECTORIES[name](refusing(403, body)))

    assert error == f"{name} model discovery request failed with status 403.{WITHHELD}"
    assert KEY not in error


def test_the_providers_readme_says_how_a_refused_listing_reads() -> None:
    readme = " ".join(
        (Path(__file__).parents[2] / "src" / "azathoth" / "providers" / "README.md")
        .read_text(encoding="utf-8")
        .split()
    )

    assert "`ModelDiscoveryError` with `discovery_failure`" in readme
