"""Tests that the guide, the READMEs and every provider's guide describe embedding models."""

from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]

GUIDE = ROOT / "docs" / "embeddings.md"


def text(
    path: Path,
) -> str:
    """Return a document's text, its lines joined."""

    return " ".join(path.read_text(encoding="utf-8").split())


def test_the_guide_says_where_embedding_models_come_from_and_how_to_use_them() -> None:
    guide = text(GUIDE)

    for name in (
        "AI Gateway",
        "OpenRouter",
        "OpenAI",
        "Google",
        "Mistral",
        "Ollama",
        "Local servers",
        "azathoth model embed",
        "--dimensions",
        "--output json",
        "models.embed",
        "cosine_similarity",
        "`run_workflow`",
        "ADR 0151",
    ):
        assert name in guide, name


def test_the_readme_lists_the_guide() -> None:
    assert "](https://github.com/EldritchInc/azathoth/blob/main/docs/embeddings.md)" in text(
        ROOT / "README.md"
    )


@pytest.mark.parametrize(
    "guide",
    ["ai-gateway", "openrouter", "openai", "google", "mistral", "local-models"],
)
def test_each_providers_guide_has_its_embedding_models(
    guide: str,
) -> None:
    document = text(ROOT / "docs" / f"{guide}.md")

    assert "## Embedding Models" in document
    assert "(embeddings.md)" in document


def test_the_providers_readme_describes_embedding_models() -> None:
    readme = text(ROOT / "src" / "azathoth" / "providers" / "README.md")

    for name in (
        "## Embedding Models",
        "`EmbeddingRequest`",
        "`EmbeddingResponse`",
        "`OpenAICompatibleEmbeddingModel`",
        "`catalog_embedding_models`",
        "`get_embedding`",
        "`cosine_similarity`",
        "ADR 0151",
    ):
        assert name in readme, name
