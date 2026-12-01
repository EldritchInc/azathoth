"""Tests for how a model provider plugs into Azathoth (ADR 0143)."""

import sys
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

import pytest
from pydantic import SecretStr

from azathoth.providers import (
    BEDROCK_VARIABLES,
    OPENROUTER_API_KEY_VARIABLE,
    BedrockConfiguration,
    BedrockConfigurationError,
    BedrockDriver,
    BedrockIntegration,
    BedrockUnavailableError,
    ModelCatalog,
    ModelMetadata,
    OpenRouterIntegration,
    ProviderIntegration,
    ProviderSetupError,
    provider_environment,
    provider_integrations,
    provider_secrets,
)
from tests.providers.fake_bedrock import FakeBedrockClient

SOURCE = Path(__file__).resolve().parents[2] / "src" / "azathoth"

OPENROUTER_MODEL = ModelMetadata(
    provider="openrouter",
    model="anthropic/claude-sonnet-4",
    display_name="Claude Sonnet 4",
)

BEDROCK_MODEL = ModelMetadata(
    provider="bedrock",
    model="amazon.nova-pro-v1:0",
    display_name="Nova Pro",
)

CATALOG = ModelCatalog(models=(OPENROUTER_MODEL, BEDROCK_MODEL))

OPENROUTER_ON = {OPENROUTER_API_KEY_VARIABLE: "sk-or-example"}

BEDROCK_ON = {"AZATHOTH_BEDROCK": "1", "AWS_REGION": "us-east-1"}


def fake_driver(
    made: list[BedrockConfiguration],
    *,
    region: str | None = None,
) -> Callable[[], BedrockDriver]:
    """Return a driver factory over a fake client that records each configuration."""

    client = FakeBedrockClient()

    def make(
        configuration: BedrockConfiguration,
    ) -> FakeBedrockClient:
        made.append(configuration)

        return client

    return lambda: BedrockDriver(region=lambda: region, client=make)


def no_boto3() -> NoReturn:
    raise BedrockUnavailableError()


#
# The integrations
#


def test_the_integrations_are_listed_in_the_order_they_were_added() -> None:
    assert tuple(integration.name for integration in provider_integrations()) == (
        "openrouter",
        "bedrock",
        "ai-gateway",
        "local",
        "ollama",
        "anthropic",
        "openai",
        "google",
        "mistral",
        "xai",
        "nanogpt",
    )


def test_each_integration_is_a_provider_integration() -> None:
    integrations: tuple[ProviderIntegration, ...] = (
        OpenRouterIntegration(),
        BedrockIntegration(),
    )

    assert len(integrations) == 2


def test_each_integration_says_which_variables_it_reads() -> None:
    assert OpenRouterIntegration().variables == (OPENROUTER_API_KEY_VARIABLE,)
    assert BedrockIntegration().variables == BEDROCK_VARIABLES


@pytest.mark.parametrize(
    ("environment", "enabled"),
    [
        (OPENROUTER_ON, True),
        ({OPENROUTER_API_KEY_VARIABLE: ""}, False),
        ({}, False),
    ],
)
def test_openrouter_is_on_when_its_key_is_set(
    environment: dict[str, str],
    enabled: bool,
) -> None:
    assert OpenRouterIntegration().enabled(environment) is enabled


@pytest.mark.parametrize(
    ("environment", "enabled"),
    [
        (BEDROCK_ON, True),
        ({"AZATHOTH_BEDROCK": "on"}, True),
        ({"AWS_REGION": "us-east-1"}, False),
        ({}, False),
    ],
)
def test_bedrock_is_on_when_its_variable_turns_it_on(
    environment: dict[str, str],
    enabled: bool,
) -> None:
    assert BedrockIntegration().enabled(environment) is enabled


#
# Discovering and running
#


def test_openrouter_discovers_and_runs_only_its_own_models() -> None:
    integration = OpenRouterIntegration()

    assert integration.directory(OPENROUTER_ON).provider == "openrouter"
    assert integration.registry(OPENROUTER_ON, CATALOG).identifiers == (
        OPENROUTER_MODEL.identifier,
    )


def test_bedrock_reaches_its_region_through_the_driver_it_is_given() -> None:
    made: list[BedrockConfiguration] = []
    integration = BedrockIntegration(driver=fake_driver(made))

    assert integration.directory(BEDROCK_ON).provider == "bedrock"
    assert integration.registry(BEDROCK_ON, CATALOG).identifiers == (BEDROCK_MODEL.identifier,)
    assert [configuration.region for configuration in made] == ["us-east-1", "us-east-1"]


def test_bedrock_takes_its_region_from_the_driver_when_no_variable_names_one() -> None:
    made: list[BedrockConfiguration] = []
    integration = BedrockIntegration(driver=fake_driver(made, region="eu-west-1"))

    integration.directory({"AZATHOTH_BEDROCK": "1"})

    assert [configuration.region for configuration in made] == ["eu-west-1"]


@pytest.mark.parametrize(
    "integration",
    [OpenRouterIntegration(), BedrockIntegration(driver=no_boto3)],
    ids=["openrouter", "bedrock"],
)
def test_an_integration_that_is_off_is_never_reached(
    integration: ProviderIntegration,
) -> None:
    with pytest.raises(ValueError, match="is off"):
        integration.directory({})

    with pytest.raises(ValueError, match="is off"):
        integration.registry({}, CATALOG)


#
# Setup errors
#


def test_bedrock_without_its_extra_is_a_setup_error() -> None:
    with pytest.raises(ProviderSetupError) as raised:
        BedrockIntegration(driver=no_boto3).directory(BEDROCK_ON)

    assert isinstance(raised.value, BedrockUnavailableError)


def test_bedrock_without_a_region_is_a_setup_error() -> None:
    integration = BedrockIntegration(driver=fake_driver([]))

    with pytest.raises(ProviderSetupError) as raised:
        integration.directory({"AZATHOTH_BEDROCK": "1"})

    assert isinstance(raised.value, BedrockConfigurationError)


def test_bedrocks_errors_are_still_what_they_were() -> None:
    assert issubclass(BedrockUnavailableError, RuntimeError)
    assert issubclass(BedrockConfigurationError, ValueError)


def test_listing_the_integrations_imports_no_provider_library(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "boto3", None)

    bedrock = provider_integrations()[1]

    assert bedrock.enabled(BEDROCK_ON)

    with pytest.raises(BedrockUnavailableError):
        bedrock.directory(BEDROCK_ON)


#
# The environment
#


def test_the_environment_holds_the_key_and_the_variables_given() -> None:
    environment = provider_environment(
        SecretStr("sk-or-example"),
        (("AZATHOTH_BEDROCK", "1"), ("AWS_REGION", "us-east-1")),
    )

    assert environment == {
        "AZATHOTH_BEDROCK": "1",
        "AWS_REGION": "us-east-1",
        OPENROUTER_API_KEY_VARIABLE: "sk-or-example",
    }


def test_the_environment_holds_the_secrets_given() -> None:
    environment = provider_environment(
        None,
        secrets=(("AI_GATEWAY_API_KEY", SecretStr("gw-key")),),
    )

    assert environment == {"AI_GATEWAY_API_KEY": "gw-key"}


def test_the_secrets_kept_are_the_set_variables_of_providers_without_fields_of_their_own() -> None:
    secrets = provider_secrets(
        {
            "AI_GATEWAY_API_KEY": "gw-key",
            OPENROUTER_API_KEY_VARIABLE: "sk-or-example",
            "AZATHOTH_BEDROCK": "1",
            "UNRELATED": "ignored",
        }
    )

    assert [(name, value.get_secret_value()) for name, value in secrets] == [
        ("AI_GATEWAY_API_KEY", "gw-key")
    ]
    assert "gw-key" not in repr(secrets)


def test_an_empty_secret_is_not_kept() -> None:
    assert provider_secrets({"AI_GATEWAY_API_KEY": ""}) == ()


def test_the_environment_without_a_key_leaves_openrouter_off() -> None:
    environment = provider_environment(None)

    assert environment == {}
    assert not OpenRouterIntegration().enabled(environment)


#
# One seam
#


@pytest.mark.parametrize("path", ["cli/bootstrap.py", "api/providers.py"])
def test_the_command_line_and_the_service_api_reach_providers_only_through_integrations(
    path: str,
) -> None:
    text = (SOURCE / path).read_text(encoding="utf-8")

    for name in (
        "OpenRouterConfiguration",
        "OpenRouterModelDirectory",
        "OpenRouterModelRegistryLoader",
        "BedrockModelDirectory",
        "BedrockModelRegistryLoader",
        "configure_bedrock",
    ):
        assert name not in text, f"{path} names {name}; only an integration names a provider."

    assert "provider_integrations(" in text
