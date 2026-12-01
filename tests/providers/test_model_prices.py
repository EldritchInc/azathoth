"""Tests for the prices document: prices for models their provider does not price (ADR 0146)."""

import asyncio
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from azathoth.providers import (
    MODEL_PRICES_VARIABLE,
    LanguageModelRegistry,
    ModelCatalog,
    ModelPrices,
    ModelPricesConfigurationError,
    ModelPricing,
    PricedModelDirectory,
    ProviderModel,
    ProviderModelDirectory,
    ProviderSetupError,
    load_model_prices,
    provider_directories,
    provider_secrets,
)

SOURCE = Path(__file__).resolve().parents[2] / "src" / "azathoth"

DECLARED = ModelPricing(input_usd_per_million_tokens=5.0, output_usd_per_million_tokens=25.0)

PROVIDERS_OWN = ModelPricing(input_usd_per_million_tokens=1.0, output_usd_per_million_tokens=2.0)

DOCUMENT: dict[str, Any] = {
    "version": 1,
    "models": {
        "anthropic/claude-opus-5-5": {
            "input_usd_per_million_tokens": 5.0,
            "output_usd_per_million_tokens": 25.0,
        },
        "anthropic/claude-haiku-5-5": {
            "input_usd_per_million_tokens": 1.0,
            "output_usd_per_million_tokens": 5.0,
            "cached_input_usd_per_million_tokens": 0.1,
        },
        "example/priced": {
            "input_usd_per_million_tokens": 9.0,
            "output_usd_per_million_tokens": 9.0,
        },
    },
}


def write(
    tmp_path: Path,
    content: object = DOCUMENT,
) -> Path:
    """Write one document, and return its path."""

    path = tmp_path / "model-prices.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")

    return path


class StaticDirectory:
    """A provider's directory that lists the models it is given."""

    def __init__(
        self,
        provider: str,
        models: tuple[ProviderModel, ...],
    ) -> None:
        self._provider = provider
        self._models = models

    @property
    def provider(
        self,
    ) -> str:
        return self._provider

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        return self._models

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        return next((model for model in self._models if model.model == identifier), None)


class StaticIntegration:
    """An integration that is always on, and lists the models it is given."""

    variables: tuple[str, ...] = ()

    def __init__(
        self,
        name: str,
        *models: ProviderModel,
    ) -> None:
        self.name = name
        self._models = models

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        return True

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        return StaticDirectory(self.name, self._models)

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        return LanguageModelRegistry()


def model(
    provider: str,
    name: str,
    pricing: ModelPricing | None = None,
) -> ProviderModel:
    """Return one model a provider lists."""

    return ProviderModel(provider=provider, model=name, display_name=name, pricing=pricing)


ANTHROPIC = StaticIntegration(
    "anthropic",
    model("anthropic", "claude-opus-5-5"),
    model("anthropic", "claude-haiku-5-5"),
    model("anthropic", "claude-unlisted-1"),
)

EXAMPLE = StaticIntegration("example", model("example", "priced", PROVIDERS_OWN))


def listed(
    directory: ProviderModelDirectory,
) -> dict[str, ProviderModel]:
    """Return what a directory lists, by identifier."""

    return {found.identifier: found for found in asyncio.run(directory.models())}


#
# The document
#


def test_the_document_is_named_by_one_variable() -> None:
    assert MODEL_PRICES_VARIABLE == "AZATHOTH_MODEL_PRICES"


def test_a_document_prices_models_by_their_identifier(
    tmp_path: Path,
) -> None:
    prices = load_model_prices(write(tmp_path))

    assert isinstance(prices, ModelPrices)
    assert prices.price("anthropic/claude-opus-5-5") == DECLARED
    assert prices.price("anthropic/claude-haiku-5-5") == ModelPricing(
        input_usd_per_million_tokens=1.0,
        output_usd_per_million_tokens=5.0,
        cached_input_usd_per_million_tokens=0.1,
    )
    assert prices.price("anthropic/claude-unlisted-1") is None


def test_a_refusal_is_a_setup_error_naming_the_variable_and_the_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "missing.json"

    with pytest.raises(ProviderSetupError) as raised:
        load_model_prices(path)

    assert isinstance(raised.value, ModelPricesConfigurationError)
    assert isinstance(raised.value, ValueError)
    assert str(raised.value).startswith(f"{MODEL_PRICES_VARIABLE} {path} is not a valid")


@pytest.mark.parametrize(
    ("content", "says"),
    [
        ('{\n  "version": 1,,\n}', "invalid JSON at line 2"),
        ({"version": 2, "models": {}}, "version"),
        ({"version": 1, "models": {"claude-opus-5-5": {}}}, "models"),
        ({"version": 1, "models": {"/claude": {}}}, "models"),
        ({"version": 1, "models": {"anthropic/": {}}}, "models"),
        (
            {
                "version": 1,
                "models": {
                    "anthropic/claude": {
                        "input_usd_per_million_tokens": -1,
                        "output_usd_per_million_tokens": 1,
                    }
                },
            },
            "input_usd_per_million_tokens",
        ),
        ({"version": 1, "models": {}, "unexpected": 1}, "unexpected"),
        (
            '{"version": 1, "models": {"a/b": {"input_usd_per_million_tokens": 1, '
            '"output_usd_per_million_tokens": 1}, "a/b": {"input_usd_per_million_tokens": 2, '
            '"output_usd_per_million_tokens": 2}}}',
            '"a/b" twice',
        ),
    ],
    ids=[
        "not json",
        "version",
        "no provider",
        "empty provider",
        "empty model",
        "negative price",
        "unknown field",
        "named twice",
    ],
)
def test_a_document_that_cannot_be_used_is_refused_naming_where(
    tmp_path: Path,
    content: object,
    says: str,
) -> None:
    with pytest.raises(ModelPricesConfigurationError) as raised:
        load_model_prices(write(tmp_path, content))

    assert says in str(raised.value)


#
# Filling in prices
#


def test_a_price_is_filled_in_where_the_provider_gives_none(
    tmp_path: Path,
) -> None:
    directory = PricedModelDirectory(
        StaticDirectory("anthropic", ANTHROPIC._models),
        load_model_prices(write(tmp_path)),
    )
    models = listed(directory)

    assert directory.provider == "anthropic"
    assert models["anthropic/claude-opus-5-5"].pricing == DECLARED
    assert models["anthropic/claude-unlisted-1"].pricing is None


def test_a_providers_own_price_is_never_overridden(
    tmp_path: Path,
) -> None:
    directory = PricedModelDirectory(
        StaticDirectory("example", EXAMPLE._models),
        load_model_prices(write(tmp_path)),
    )

    assert listed(directory)["example/priced"].pricing == PROVIDERS_OWN


def test_one_model_is_found_priced(
    tmp_path: Path,
) -> None:
    directory = PricedModelDirectory(
        StaticDirectory("anthropic", ANTHROPIC._models),
        load_model_prices(write(tmp_path)),
    )

    found = asyncio.run(directory.model("claude-opus-5-5"))

    assert found is not None
    assert found.pricing == DECLARED
    assert asyncio.run(directory.model("claude-missing")) is None


#
# Through the seam
#


def test_every_provider_that_is_on_is_priced_from_the_document(
    tmp_path: Path,
) -> None:
    directories = provider_directories(
        {MODEL_PRICES_VARIABLE: str(write(tmp_path))},
        (ANTHROPIC, EXAMPLE),
    )

    assert [directory.provider for directory in directories] == ["anthropic", "example"]
    assert listed(directories[0])["anthropic/claude-opus-5-5"].pricing == DECLARED
    assert listed(directories[1])["example/priced"].pricing == PROVIDERS_OWN


def test_without_a_document_the_directories_are_the_providers_own() -> None:
    (directory,) = provider_directories({}, (ANTHROPIC,))

    assert isinstance(directory, StaticDirectory)


def test_a_document_that_cannot_be_used_stops_discovery(
    tmp_path: Path,
) -> None:
    with pytest.raises(ModelPricesConfigurationError):
        provider_directories({MODEL_PRICES_VARIABLE: str(tmp_path / "missing.json")}, (ANTHROPIC,))


def test_a_document_is_not_read_when_no_provider_is_on(
    tmp_path: Path,
) -> None:
    assert provider_directories({MODEL_PRICES_VARIABLE: str(tmp_path / "missing.json")}, ()) == ()


def test_the_documents_variable_is_kept_with_the_settings() -> None:
    kept = dict(provider_secrets({MODEL_PRICES_VARIABLE: "/prices.json"}))

    assert kept[MODEL_PRICES_VARIABLE] == SecretStr("/prices.json")


@pytest.mark.parametrize("path", ["cli/bootstrap.py", "api/providers.py"])
def test_the_command_line_and_the_service_api_discover_through_provider_directories(
    path: str,
) -> None:
    assert "provider_directories(" in (SOURCE / path).read_text(encoding="utf-8")
