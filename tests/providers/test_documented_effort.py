"""Tests that the guide, the READMEs and the providers' guides describe asking for an effort."""

from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]

GUIDE = ROOT / "docs" / "effort.md"


def text(
    path: Path,
) -> str:
    """Return a document's text, its lines joined."""

    return " ".join(path.read_text(encoding="utf-8").split())


def test_the_guide_says_which_providers_take_efforts_and_how_to_ask_for_them() -> None:
    guide = text(GUIDE)

    for name in (
        "`minimal`, `low`, `medium` and `high`",
        "OpenRouter",
        "AI Gateway",
        "Anthropic",
        "Ollama",
        "Local servers",
        "`reasoning.effort`",
        "`reasoning_effort`",
        "`output_config.effort`",
        '"effort": "low"',
        '"efforts": ["low", "high"]',
        "Effort: low",
        "ADR 0152",
    ):
        assert name in guide, name


def test_the_readme_lists_the_guide() -> None:
    assert "](https://github.com/EldritchInc/azathoth/blob/main/docs/effort.md)" in text(
        ROOT / "README.md"
    )


@pytest.mark.parametrize(
    "guide",
    ["openrouter", "ai-gateway", "anthropic", "openai", "xai", "google"],
)
def test_each_providers_guide_says_what_it_does_with_effort(
    guide: str,
) -> None:
    document = text(ROOT / "docs" / f"{guide}.md")

    assert "## Effort" in document
    assert "(effort.md)" in document


def test_the_local_models_guide_declares_efforts_and_names_ollamas() -> None:
    guide = text(ROOT / "docs" / "local-models.md")

    assert "`efforts`" in guide
    assert "ollama/gemma4:latest@low" in guide


def test_the_providers_readme_describes_effort() -> None:
    readme = text(ROOT / "src" / "azathoth" / "providers" / "README.md")

    for name in (
        "## Effort",
        "`ModelEffort`",
        "`split_effort`",
        "`at_effort`",
        "`EffortLanguageModel`",
        "`ModelQuery.variants`",
        "ADR 0152",
    ):
        assert name in readme, name
