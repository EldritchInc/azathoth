"""The embedding model the wiki recalls descriptions with, and the vectors it gave (ADR 0170).

The instance may name one embedding model. Every naming and clearing is
kept, with who made it and when, in the order they were made; what is named
now is the latest. A text's vector is kept once per model, under the
digest of the text, so a description already embedded is never embedded
again. Vectors are a cache: they say nothing a text does not, and losing
them costs only embedding the texts again.
"""

import hashlib
import json
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator

from azathoth.persistence import Database, IntegrityError, SQLiteDatabase, require_text
from azathoth.wiki.storage import WIKI_TABLES, WikiConflictError

Vector = tuple[float, ...]
"""An embedding model's vector for one text."""


class WikiEmbeddingSetting(BaseModel):
    """One naming of the wiki's embedding model, by whom and when; a clearing names none."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str | None
    set_by: str | None = None
    set_at: AwareDatetime

    @field_validator("model")
    @classmethod
    def check_model(
        cls,
        model: str | None,
    ) -> str | None:
        """Require a model named provider/model."""

        if model is None:
            return None

        provider, _, name = model.partition("/")

        if not provider.strip() or not name.strip() or model != model.strip():
            raise ValueError(f"An embedding model is named provider/model, not {model!r}.")

        return model

    @field_validator("set_at")
    @classmethod
    def in_utc(
        cls,
        set_at: datetime,
    ) -> datetime:
        """Keep when it was set as the same moment in UTC."""

        return set_at.astimezone(UTC)


class Embedder(Protocol):
    """An embedding model a recall may ask: its identifier, and its vectors for texts."""

    @property
    def model(
        self,
    ) -> str:
        """Return the model's provider-qualified identifier."""

        ...

    def embed(
        self,
        texts: tuple[str, ...],
    ) -> tuple[Vector, ...]:
        """Return one vector per text, in their order."""

        ...


class WikiEmbeddings(Protocol):
    """Keep every naming of the wiki's embedding model, and the vectors it gave."""

    def record(
        self,
        setting: WikiEmbeddingSetting,
    ) -> WikiEmbeddingSetting:
        """Keep a naming or clearing, after every one kept before it."""

        ...

    def current(
        self,
    ) -> WikiEmbeddingSetting | None:
        """Return the naming now, or None when none was made or the last was a clearing."""

        ...

    def history(
        self,
    ) -> tuple[WikiEmbeddingSetting, ...]:
        """Return every naming and clearing, in the order they were made."""

        ...

    def vectors(
        self,
        model: str,
        digests: Iterable[str],
    ) -> dict[str, Vector]:
        """Return the vectors kept for a model under each digest that has one."""

        ...

    def keep(
        self,
        model: str,
        vectors: Mapping[str, Vector],
    ) -> None:
        """Keep a model's vector under each digest, leaving any already kept."""

        ...


def text_digest(
    text: str,
) -> str:
    """Return the digest a text's vector is kept under."""

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def embedded(
    embedder: Embedder,
    cache: WikiEmbeddings,
    texts: tuple[str, ...],
) -> tuple[Vector, ...]:
    """Return each text's vector, embedding only those the cache does not hold, then keeping them.

    The same text given twice is embedded once.
    """

    digests = tuple(text_digest(text) for text in texts)
    kept = cache.vectors(embedder.model, digests)
    missing = tuple(
        dict.fromkeys(
            text for text, digest in zip(texts, digests, strict=True) if digest not in kept
        )
    )

    if missing:
        made = dict(
            zip((text_digest(text) for text in missing), embedder.embed(missing), strict=True)
        )
        cache.keep(embedder.model, made)
        kept.update(made)

    return tuple(kept[digest] for digest in digests)


def _current(
    history: tuple[WikiEmbeddingSetting, ...],
) -> WikiEmbeddingSetting | None:
    """Return the latest naming, or None when there is none or it was a clearing."""

    if not history or history[-1].model is None:
        return None

    return history[-1]


class InMemoryWikiEmbeddings:
    """Keep the wiki's embedding model and vectors in memory, for one process."""

    def __init__(self) -> None:
        self._settings: list[WikiEmbeddingSetting] = []
        self._vectors: dict[tuple[str, str], Vector] = {}

    def record(
        self,
        setting: WikiEmbeddingSetting,
    ) -> WikiEmbeddingSetting:
        """Keep a naming or clearing."""

        self._settings.append(setting)

        return setting

    def current(
        self,
    ) -> WikiEmbeddingSetting | None:
        """Return the naming now."""

        return _current(self.history())

    def history(
        self,
    ) -> tuple[WikiEmbeddingSetting, ...]:
        """Return every naming and clearing, in the order they were made."""

        return tuple(self._settings)

    def vectors(
        self,
        model: str,
        digests: Iterable[str],
    ) -> dict[str, Vector]:
        """Return the vectors kept for a model under each digest that has one."""

        return {
            digest: self._vectors[(model, digest)]
            for digest in digests
            if (model, digest) in self._vectors
        }

    def keep(
        self,
        model: str,
        vectors: Mapping[str, Vector],
    ) -> None:
        """Keep a model's vectors, leaving any already kept."""

        for digest, vector in vectors.items():
            self._vectors.setdefault((model, digest), tuple(vector))


class SqlWikiEmbeddings:
    """Keep the wiki's embedding model and vectors in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(WIKI_TABLES)

    def record(
        self,
        setting: WikiEmbeddingSetting,
    ) -> WikiEmbeddingSetting:
        """Keep a naming or clearing, after every one kept before it."""

        with self._database.transaction(lock="wiki_embedding_settings") as session:
            last = session.fetchone("SELECT MAX(position) FROM wiki_embedding_settings")
            position = 1 if last is None or last[0] is None else int(str(last[0])) + 1

            try:
                session.execute(
                    """
                    INSERT INTO wiki_embedding_settings (position, set_at, document)
                    VALUES (?, ?, ?)
                    """,
                    (position, setting.set_at.isoformat(), setting.model_dump_json()),
                )
            except IntegrityError as exc:
                raise WikiConflictError(
                    "The wiki's embedding model was named while it was being named."
                ) from exc

        return setting

    def current(
        self,
    ) -> WikiEmbeddingSetting | None:
        """Return the naming now."""

        return _current(self.history())

    def history(
        self,
    ) -> tuple[WikiEmbeddingSetting, ...]:
        """Return every naming and clearing, in the order they were made."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                "SELECT document FROM wiki_embedding_settings ORDER BY position"
            )

        return tuple(
            WikiEmbeddingSetting.model_validate_json(require_text(row[0], "A naming."))
            for row in rows
        )

    def vectors(
        self,
        model: str,
        digests: Iterable[str],
    ) -> dict[str, Vector]:
        """Return the vectors kept for a model under each digest that has one."""

        found: dict[str, Vector] = {}

        with self._database.transaction(read_only=True) as session:
            for digest in dict.fromkeys(digests):
                row = session.fetchone(
                    "SELECT vector FROM wiki_embeddings WHERE model = ? AND digest = ?",
                    (model, digest),
                )

                if row is not None:
                    found[digest] = tuple(
                        float(value) for value in json.loads(require_text(row[0], "A vector."))
                    )

        return found

    def keep(
        self,
        model: str,
        vectors: Mapping[str, Vector],
    ) -> None:
        """Keep a model's vectors, leaving any already kept."""

        with self._database.transaction(lock="wiki_embeddings") as session:
            for digest, vector in vectors.items():
                session.execute(
                    """
                    INSERT INTO wiki_embeddings (model, digest, vector) VALUES (?, ?, ?)
                    ON CONFLICT (model, digest) DO NOTHING
                    """,
                    (model, digest, json.dumps(list(vector))),
                )


class SQLiteWikiEmbeddings(SqlWikiEmbeddings):
    """Keep the wiki's embedding model and vectors in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


__all__ = [
    "Embedder",
    "InMemoryWikiEmbeddings",
    "SQLiteWikiEmbeddings",
    "SqlWikiEmbeddings",
    "Vector",
    "WikiEmbeddingSetting",
    "WikiEmbeddings",
    "embedded",
    "text_digest",
]
