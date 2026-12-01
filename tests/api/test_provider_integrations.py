"""Tests that the service API reaches providers through their integrations (ADR 0143)."""

from collections.abc import Mapping
from pathlib import Path
from typing import NoReturn

import pytest
from pydantic import SecretStr

from azathoth import api
from azathoth.api.providers import language_models, model_directories
from azathoth.providers import (
    BedrockConfiguration,
    BedrockDriver,
    LanguageModelRegistry,
    ModelCatalog,
    ModelMetadata,
    ProviderModelDirectory,
    ProviderSetupError,
)
from tests.providers.fake_bedrock import FakeBedrockClient
from tests.providers.test_model_prices import ANTHROPIC, DECLARED, listed, write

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

BOTH = api.ProviderSettings(
    openrouter_api_key=SecretStr("sk-or-example"),
    bedrock_environment=(("AZATHOTH_BEDROCK", "1"), ("AWS_REGION", "us-east-1")),
)


@pytest.fixture
def fake_bedrock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reach Bedrock through a fake client in place of boto3's."""

    client = FakeBedrockClient()

    def make(
        configuration: BedrockConfiguration,
    ) -> FakeBedrockClient:
        return client

    monkeypatch.setattr(
        "azathoth.api.providers.boto3_driver",
        lambda: BedrockDriver(region=lambda: None, client=make),
    )


class Misconfigured:
    """An integration that is on, and cannot be used."""

    name = "misconfigured"
    variables: tuple[str, ...] = ()

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        return True

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        raise ProviderSetupError("misconfigured is set up wrong")

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> NoReturn:
        raise ProviderSetupError("misconfigured is set up wrong")


def test_settings_with_no_provider_reach_none() -> None:
    assert model_directories(api.ProviderSettings()) == ()
    assert language_models(api.ProviderSettings(), CATALOG).identifiers == ()


def test_openrouter_alone_is_reached_alone() -> None:
    settings = api.ProviderSettings(openrouter_api_key=SecretStr("sk-or-example"))

    assert tuple(directory.provider for directory in model_directories(settings)) == ("openrouter",)
    assert language_models(settings, CATALOG).identifiers == (OPENROUTER_MODEL.identifier,)


@pytest.mark.usefixtures("fake_bedrock")
def test_every_provider_that_is_on_is_reached_in_order() -> None:
    assert tuple(directory.provider for directory in model_directories(BOTH)) == (
        "openrouter",
        "bedrock",
    )
    assert language_models(BOTH, CATALOG).identifiers == (
        OPENROUTER_MODEL.identifier,
        BEDROCK_MODEL.identifier,
    )


def test_the_settings_give_the_integrations_their_variables() -> None:
    assert BOTH.provider_environment() == {
        "AZATHOTH_BEDROCK": "1",
        "AWS_REGION": "us-east-1",
        "OPENROUTER_API_KEY": "sk-or-example",
    }


def test_the_gateways_key_is_kept_as_a_secret_and_given_to_its_integration() -> None:
    settings = api.ProviderSettings.from_environment(
        {"AI_GATEWAY_API_KEY": "gw-key", "UNRELATED": "ignored"}
    )

    assert "gw-key" not in repr(settings)
    assert settings.provider_environment() == {"AI_GATEWAY_API_KEY": "gw-key"}
    assert tuple(directory.provider for directory in model_directories(settings)) == ("ai-gateway",)


def test_settings_without_the_gateways_key_are_the_empty_settings() -> None:
    assert api.ProviderSettings.from_environment({"AI_GATEWAY_API_KEY": ""}) == (
        api.ProviderSettings()
    )


def test_any_integrations_setup_error_is_a_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "azathoth.api.providers.provider_integrations",
        lambda **_: (Misconfigured(),),
    )

    with pytest.raises(api.ProviderConfigurationError, match="set up wrong"):
        model_directories(api.ProviderSettings())

    with pytest.raises(api.ProviderConfigurationError, match="set up wrong"):
        language_models(api.ProviderSettings(), CATALOG)


def test_no_registry_is_an_empty_one() -> None:
    registry = language_models(api.ProviderSettings(), ModelCatalog())

    assert isinstance(registry, LanguageModelRegistry)
    assert registry.identifiers == ()


def test_the_service_api_prices_models_from_the_prices_document(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "azathoth.api.providers.provider_integrations",
        lambda **_: (ANTHROPIC,),
    )

    settings = api.ProviderSettings.from_environment(
        {"AZATHOTH_MODEL_PRICES": str(write(tmp_path))}
    )

    (directory,) = model_directories(settings)

    assert listed(directory)["anthropic/claude-opus-5-5"].pricing == DECLARED
