"""Tests for the wiki's embedding model and the vectors it gave (ADR 0170).

Every naming and clearing of the embedding model is kept in order, and
what is named now is the latest. A text's vector is kept once per model
under the text's digest, so a text already embedded is never embedded
again, and a vector kept is never replaced.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from azathoth.wiki import (
    InMemoryWikiEmbeddings,
    SQLiteWikiEmbeddings,
    Vector,
    WikiEmbeddings,
    WikiEmbeddingSetting,
    embedded,
    text_digest,
)

SET_AT = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


class Counting:
    """An embedding model that gives each text its length and counts what it was asked."""

    model = "provider/counting"

    def __init__(self) -> None:
        self.asked: list[tuple[str, ...]] = []

    def embed(
        self,
        texts: tuple[str, ...],
    ) -> tuple[Vector, ...]:
        """Return a vector per text, and remember the texts."""

        self.asked.append(texts)

        return tuple((float(len(text)), 1.0) for text in texts)


@pytest.fixture(params=["memory", "sqlite"])
def embeddings(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[WikiEmbeddings]:
    """Return the store in memory and in SQLite in turn."""

    yield (
        InMemoryWikiEmbeddings()
        if request.param == "memory"
        else SQLiteWikiEmbeddings(tmp_path / "azathoth.db")
    )


def named(
    model: str | None,
    minutes: int = 0,
) -> WikiEmbeddingSetting:
    return WikiEmbeddingSetting(
        model=model, set_by="eris", set_at=SET_AT + timedelta(minutes=minutes)
    )


def test_every_naming_is_kept_in_order_and_the_latest_is_named_now(
    embeddings: WikiEmbeddings,
) -> None:
    assert (embeddings.current(), embeddings.history()) == (None, ())

    first = embeddings.record(named("provider/one"))
    second = embeddings.record(named("provider/two", 1))

    assert embeddings.current() == second
    assert embeddings.history() == (first, second)

    cleared = embeddings.record(named(None, 2))

    assert embeddings.current() is None
    assert embeddings.history() == (first, second, cleared)


def test_an_embedding_model_is_named_provider_slash_model() -> None:
    with pytest.raises(ValidationError, match="named provider/model"):
        named("embedder")


def test_a_vector_is_kept_once_per_model_and_text(
    embeddings: WikiEmbeddings,
) -> None:
    digest = text_digest("Take Neptune Ave.")
    embeddings.keep("provider/one", {digest: (0.5, 0.25)})
    embeddings.keep("provider/one", {digest: (9.0, 9.0)})

    assert embeddings.vectors("provider/one", (digest, text_digest("other"))) == {
        digest: (0.5, 0.25)
    }
    assert embeddings.vectors("provider/two", (digest,)) == {}


def test_only_texts_not_yet_embedded_are_embedded_each_once(
    embeddings: WikiEmbeddings,
) -> None:
    counting = Counting()

    first = embedded(counting, embeddings, ("a", "bb", "a"))
    second = embedded(counting, embeddings, ("bb", "ccc"))

    assert first == ((1.0, 1.0), (2.0, 1.0), (1.0, 1.0))
    assert second == ((2.0, 1.0), (3.0, 1.0))
    assert counting.asked == [("a", "bb"), ("ccc",)]


def test_vectors_and_namings_outlive_the_store_that_kept_them(
    tmp_path: Path,
) -> None:
    kept = SQLiteWikiEmbeddings(tmp_path / "azathoth.db")
    setting = kept.record(named("provider/one"))
    kept.keep("provider/one", {"d": (0.5,)})
    again = SQLiteWikiEmbeddings(tmp_path / "azathoth.db")

    assert (again.current(), again.vectors("provider/one", ("d",))) == (setting, {"d": (0.5,)})
