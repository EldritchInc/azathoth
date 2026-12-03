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

LISTED_AS = {
    "openrouter": "OpenRouter",
    "bedrock": "Bedrock",
    "ai-gateway": "the AI Gateway",
    "local": "local servers",
    "ollama": "Ollama",
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "google": "Google",
    "mistral": "Mistral",
    "xai": "xAI",
    "nanogpt": "NanoGPT",
}
"""How the providers README names each provider in the order they are listed."""

ORDER = "in the order their models are listed:"
"""What opens the providers README's sentence listing the integrations in order."""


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


def test_the_providers_readme_lists_the_integrations_in_their_order() -> None:
    readme = " ".join(text(PROVIDERS_README).split())
    start = readme.index(ORDER) + len(ORDER)
    sentence = readme[start : readme.index(".", start)]

    assert set(LISTED_AS) == {integration.name for integration in provider_integrations()}

    position = 0

    for integration in provider_integrations():
        found = sentence.find(LISTED_AS[integration.name], position)

        assert found >= position, (integration.name, sentence)

        position = found + len(LISTED_AS[integration.name])


def test_the_providers_readme_describes_the_providers_reached_directly() -> None:
    readme = text(PROVIDERS_README)

    for name in (
        "## Providers Reached Directly",
        "### OpenAI",
        "### Google",
        "### Mistral",
        "### xAI",
        "### NanoGPT",
        "`OpenAIModelDirectory`",
        "`GoogleModelDirectory`",
        "`MistralModelDirectory`",
        "`XAIModelDirectory`",
        "`NanoGPTModelDirectory`",
        "`openai_chats`",
        "`google_chats`",
        "`xai_chats`",
        "`GOOGLE_OPENAI_BASE_URL`",
        "openai/<id>",
        "google/<id>",
        "mistral/<id>",
        "xai/<id>",
        "nanogpt/<id>",
        "ADR 0148",
    ):
        assert name in readme, name

    for integration in provider_integrations():
        if integration.name in ("openai", "google", "mistral", "xai", "nanogpt"):
            for variable in integration.variables:
                assert f"`{variable}`" in readme, variable


def test_the_providers_readme_says_xai_prices_its_models() -> None:
    readme = " ".join(text(PROVIDERS_README).split())

    for name in (
        "`GET /v1/language-models`",
        "`PRICE_UNITS_PER_USD`",
        "ten-thousandths of a dollar per million tokens",
        "| xAI | `XAI_API_KEY` | `xai/<id>` | Its own listing |",
        "ADR 0157",
    ):
        assert name in readme, name

    assert "units not yet confirmed" not in readme


def test_the_xai_guide_says_xai_prices_its_models() -> None:
    guide = " ".join(text(PROJECT_ROOT / GUIDES["xai"]).split())

    for name in (
        "at xAI's own prices",
        "cached rate",
        "200,000 tokens",
        "never overrides",
        "[Pricing Models](model-prices.md)",
    ):
        assert name in guide, name

    assert "Price the Models" not in guide
    assert "(step 3)" not in guide


def test_the_record_of_providers_reached_directly_is_amended_for_xais_prices() -> None:
    record = text(PROJECT_ROOT / "docs" / "adrs" / "0148-providers-reached-directly.md")

    assert "- Status: Accepted; amended by ADR 0157" in record.splitlines()


def test_the_prices_guide_names_xai_among_the_providers_that_price_their_models() -> None:
    rows = [
        line
        for line in text(PROJECT_ROOT / "docs" / "model-prices.md").splitlines()
        if line.startswith("| ")
    ]
    (own,) = [row for row in rows if "The provider's own catalog" in row]
    (declared,) = [row for row in rows if "`AZATHOTH_MODEL_PRICES`" in row]

    assert "xAI" in own
    assert "xAI" not in declared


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
