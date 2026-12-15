"""Contract tests for recalling descriptions with the wiki's embedding model (ADR 0170).

The instance names one embedding model, served and authorized, and every
naming is kept. A recall that names nothing matches its description by
that model's vectors, kept once per text; when the model cannot be asked,
by shared words, saying why. With no model named, by shared words.
"""

from uuid import UUID

import pytest

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from azathoth.wiki import RecallMethod, Submission, text_digest
from tests.api.test_embeddings import EMBEDDER, FailingEmbeddingModel, instance_of
from tests.api.test_models import ALPHA
from tests.api.test_wiki import accept
from tests.wiki.test_wiki_shapes import claim, evidence
from tests.wiki.test_wiki_storage import ROUTE


def remembered(
    instance: api.Azathoth,
    location: str,
) -> UUID:
    """Keep the route, accepted; return its submission."""

    made = instance.wiki.submit(
        Submission(subjects=(ROUTE,), claims=(claim(),), evidence=(evidence(),))
    )
    accept(location, made.receipt.submission_id)

    return made.receipt.submission_id


def test_an_embedding_model_is_named_and_every_naming_is_kept(
    location: str,
) -> None:
    with instance_of(location) as instance:
        assert instance.wiki.embedding() == api.WikiEmbeddingModel(setting=None, history=())

        instance.portfolio.add(EMBEDDER.identifier)
        named = instance.wiki.set_embedding(EMBEDDER.identifier)

        assert named.setting is not None and named.setting.model == EMBEDDER.identifier

        cleared = instance.wiki.clear_embedding()

        assert cleared.setting is None
        assert [each.model for each in cleared.history] == [EMBEDDER.identifier, None]

        with pytest.raises(api.NotFoundError, match="names no embedding model"):
            instance.wiki.clear_embedding()


def test_only_an_authorized_embedding_model_served_now_is_named(
    location: str,
) -> None:
    with instance_of(location) as instance:
        with pytest.raises(api.ModelNotAuthorizedError, match="not authorized"):
            instance.wiki.set_embedding(EMBEDDER.identifier)

        with pytest.raises(api.InvalidArgumentError, match="not an embedding model"):
            instance.wiki.set_embedding(ALPHA.identifier)

        with pytest.raises(api.NotFoundError):
            instance.wiki.set_embedding("provider-a/example/missing")

        with pytest.raises(api.InvalidArgumentError, match="named provider/model"):
            instance.wiki.set_embedding("embedder")


def test_a_description_is_recalled_by_the_named_models_vectors_kept_once(
    location: str,
) -> None:
    with instance_of(location) as instance:
        remembered(instance, location)
        instance.portfolio.add(EMBEDDER.identifier)
        instance.wiki.set_embedding(EMBEDDER.identifier)

        answer = instance.wiki.recall("a quick way back").answer

        assert answer.method == RecallMethod.EMBEDDINGS
        assert answer.searched[-1] == f"by {EMBEDDER.identifier}"
        assert open_repositories(location).wiki_embeddings.vectors(
            EMBEDDER.identifier, (text_digest("a quick way back"),)
        )


def test_a_model_that_cannot_be_asked_leaves_shared_words_saying_why(
    location: str,
) -> None:
    with instance_of(location, FailingEmbeddingModel()) as instance:
        remembered(instance, location)
        instance.portfolio.add(EMBEDDER.identifier)
        instance.wiki.set_embedding(EMBEDDER.identifier)

        answer = instance.wiki.recall("way home from netcost").answer

        assert answer.method == RecallMethod.TEXT
        assert [match.subject.id for match in answer.matches] == [ROUTE.id]
        assert answer.searched[-1].startswith(f"not by {EMBEDDER.identifier}: ")
        assert "status 503" in answer.searched[-1]


def test_with_no_model_named_a_description_is_recalled_by_shared_words(
    location: str,
) -> None:
    with instance_of(location) as instance:
        remembered(instance, location)

        answer = instance.wiki.recall("way home from netcost").answer

        assert answer.method == RecallMethod.TEXT
        assert [match.subject.id for match in answer.matches] == [ROUTE.id]
