"""Tests that every provider Azathoth reaches has a guide, and the guide its variables."""

from pathlib import Path

import pytest

from azathoth.providers import AI_GATEWAY_BASE_URL, ProviderIntegration, provider_integrations

PROJECT_ROOT = Path(__file__).parents[2]

README = PROJECT_ROOT / "README.md"

PROVIDERS_README = PROJECT_ROOT / "src" / "azathoth" / "providers" / "README.md"

GUIDES = {
    "openrouter": "docs/openrouter.md",
    "bedrock": "docs/bedrock.md",
    "ai-gateway": "docs/ai-gateway.md",
    "local": "docs/local-models.md",
    "ollama": "docs/local-models.md",
    "anthropic": "docs/anthropic.md",
    "openai": "docs/openai.md",
    "google": "docs/google.md",
    "mistral": "docs/mistral.md",
    "xai": "docs/xai.md",
    "nanogpt": "docs/nanogpt.md",
}
"""The guide that connects each provider, by the provider's name."""

REPOSITORY = "https://github.com/EldritchInc/azathoth/blob/main"


def text(
    path: Path,
) -> str:
    """Return a document's text."""

    return path.read_text(encoding="utf-8")


def test_every_provider_has_a_guide() -> None:
    assert {integration.name for integration in provider_integrations()} == set(GUIDES)


@pytest.mark.parametrize("integration", provider_integrations(), ids=lambda i: i.name)
def test_each_guide_names_every_variable_its_provider_reads(
    integration: ProviderIntegration,
) -> None:
    guide = text(PROJECT_ROOT / GUIDES[integration.name])

    for variable in integration.variables:
        assert f"`{variable}`" in guide, (integration.name, variable)


@pytest.mark.parametrize("guide", list(GUIDES.values()))
def test_the_readme_lists_each_guide(
    guide: str,
) -> None:
    assert f"]({REPOSITORY}/{guide})" in text(README)


def test_the_gateway_guide_names_its_models_and_where_they_come_from() -> None:
    guide = " ".join(text(PROJECT_ROOT / GUIDES["ai-gateway"]).split())

    assert "ai-gateway/<creator>/<model>" in guide
    assert "AI_GATEWAY_API_KEY" in guide
    assert "base price" in guide
    assert "cached" in guide


def test_the_providers_readme_describes_declared_prices_and_anthropic() -> None:
    readme = text(PROVIDERS_README)

    for name in (
        "## Declared Prices",
        "## Anthropic",
        "`PricedModelDirectory`",
        "`provider_directories`",
        "`ModelPricesConfigurationError`",
        "`cache_write_prompt_tokens`",
        "`AnthropicModelDirectory`",
        "`AnthropicLanguageModel`",
        "anthropic/<id>",
        "ADR 0146",
        "ADR 0147",
    ):
        assert name in readme, name


def test_the_prices_guide_says_how_a_declared_price_is_used() -> None:
    guide = " ".join(text(PROJECT_ROOT / "docs" / "model-prices.md").split())

    for name in (
        "`AZATHOTH_MODEL_PRICES`",
        "never overrides",
        "cached_input_usd_per_million_tokens",
        "cache_write_input_usd_per_million_tokens",
        "free at the margin",
        "AZATHOTH_LOCAL_MODELS",
        "AZATHOTH_BEDROCK_PRICING",
    ):
        assert name in guide, name

    assert f"]({REPOSITORY}/docs/model-prices.md)" in text(README)


def test_the_providers_readme_describes_models_on_your_own_hardware() -> None:
    readme = text(PROVIDERS_README)

    for name in (
        "## Models on Your Own Hardware",
        "### The local models document",
        "### Local servers",
        "### Ollama",
        "`LocalModelsConfigurationError`",
        "`LocalModelDirectory`",
        "`OllamaModelDirectory`",
        "`FREE_AT_THE_MARGIN`",
        "local/<server>/<model>",
        "ollama/<model:tag>",
        "free at the margin",
        "ADR 0145",
    ):
        assert name in readme, name


def test_the_local_models_guide_covers_every_server_and_ollama() -> None:
    guide = text(PROJECT_ROOT / GUIDES["local"])

    for name in (
        "LM Studio",
        "vLLM",
        "llama.cpp",
        "## Ollama",
        "`OLLAMA_HOST`",
        "free at the margin",
        "`api_key_variable`",
        "could not be reached",
    ):
        assert name in guide, name


def test_the_providers_readme_describes_the_seam_and_the_gateway() -> None:
    readme = text(PROVIDERS_README)

    for name in (
        "## Provider Integrations",
        "## OpenAI-Shaped APIs",
        "## The Vercel AI Gateway",
        "`ProviderIntegration`",
        "`provider_integrations()`",
        "`ProviderSetupError`",
        "`OpenAICompatibleLanguageModel`",
        "`AIGatewayModelDirectory`",
        "`cached_prompt_tokens`",
        AI_GATEWAY_BASE_URL,
        "ADR 0143",
        "ADR 0144",
    ):
        assert name in readme, name
