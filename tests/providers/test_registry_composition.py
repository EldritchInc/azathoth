"""Tests for deterministic language model registry composition."""

import pytest

from azathoth.providers import (
    DeterministicDecisionModel,
    DeterministicEmbeddingModel,
    DeterministicLanguageModel,
    LanguageModelRegistry,
)

FIRST_IDENTIFIER = "first-provider/first-model"
SECOND_IDENTIFIER = "second-provider/second-model"
THIRD_IDENTIFIER = "third-provider/third-model"


def create_model(
    *,
    provider: str,
    model: str,
) -> DeterministicLanguageModel:
    """Create one deterministic executable language model."""

    return DeterministicLanguageModel(
        provider=provider,
        model=model,
    )


def test_registry_compose_combines_multiple_registries() -> None:
    first_model = create_model(
        provider="first-provider",
        model="first-model",
    )

    second_model = create_model(
        provider="second-provider",
        model="second-model",
    )

    first_registry = LanguageModelRegistry(
        models={
            FIRST_IDENTIFIER: first_model,
        },
    )

    second_registry = LanguageModelRegistry(
        models={
            SECOND_IDENTIFIER: second_model,
        },
    )

    combined = LanguageModelRegistry.compose(
        (
            first_registry,
            second_registry,
        )
    )

    assert combined.get(FIRST_IDENTIFIER) is first_model

    assert combined.get(SECOND_IDENTIFIER) is second_model


def test_registry_compose_preserves_registry_and_model_order() -> None:
    first_registry = LanguageModelRegistry(
        models={
            FIRST_IDENTIFIER: create_model(
                provider="first-provider",
                model="first-model",
            ),
            SECOND_IDENTIFIER: create_model(
                provider="second-provider",
                model="second-model",
            ),
        },
    )

    second_registry = LanguageModelRegistry(
        models={
            THIRD_IDENTIFIER: create_model(
                provider="third-provider",
                model="third-model",
            ),
        },
    )

    combined = LanguageModelRegistry.compose(
        (
            first_registry,
            second_registry,
        )
    )

    assert combined.identifiers == (
        FIRST_IDENTIFIER,
        SECOND_IDENTIFIER,
        THIRD_IDENTIFIER,
    )


def test_registry_compose_rejects_duplicate_identifiers() -> None:
    first_registry = LanguageModelRegistry(
        models={
            FIRST_IDENTIFIER: create_model(
                provider="first-provider",
                model="first-model",
            ),
        },
    )

    duplicate_registry = LanguageModelRegistry(
        models={
            FIRST_IDENTIFIER: create_model(
                provider="first-provider",
                model="first-model",
            ),
        },
    )

    with pytest.raises(
        ValueError,
        match=(
            "Language model identifier 'first-provider/first-model' is registered more than once"
        ),
    ):
        LanguageModelRegistry.compose(
            (
                first_registry,
                duplicate_registry,
            )
        )


def test_registry_compose_accepts_empty_registry_collection() -> None:
    combined = LanguageModelRegistry.compose(())

    assert combined.identifiers == ()


def test_registry_compose_does_not_modify_source_registries() -> None:
    first_model = create_model(
        provider="first-provider",
        model="first-model",
    )

    second_model = create_model(
        provider="second-provider",
        model="second-model",
    )

    first_registry = LanguageModelRegistry(
        models={
            FIRST_IDENTIFIER: first_model,
        },
    )

    second_registry = LanguageModelRegistry(
        models={
            SECOND_IDENTIFIER: second_model,
        },
    )

    combined = LanguageModelRegistry.compose(
        (
            first_registry,
            second_registry,
        )
    )

    assert first_registry.identifiers == (FIRST_IDENTIFIER,)

    assert second_registry.identifiers == (SECOND_IDENTIFIER,)

    assert combined.identifiers == (
        FIRST_IDENTIFIER,
        SECOND_IDENTIFIER,
    )


#
# Decision models (ADR 0150)
#


def test_a_registry_holds_decision_models_beside_language_models() -> None:
    language = create_model(provider="first-provider", model="first-model")
    decisions = DeterministicDecisionModel()
    registry = LanguageModelRegistry(
        models={FIRST_IDENTIFIER: language},
        decision_models={SECOND_IDENTIFIER: decisions},
    )

    assert registry.identifiers == (FIRST_IDENTIFIER,)
    assert registry.decision_identifiers == (SECOND_IDENTIFIER,)
    assert registry.get(FIRST_IDENTIFIER) is language
    assert registry.get(SECOND_IDENTIFIER) is None
    assert registry.get_decision(SECOND_IDENTIFIER) is decisions
    assert registry.get_decision(FIRST_IDENTIFIER) is None


def test_an_identifier_names_one_model_of_one_kind() -> None:
    language = create_model(provider="first-provider", model="first-model")

    with pytest.raises(ValueError, match="language model and a decision model"):
        LanguageModelRegistry(
            models={FIRST_IDENTIFIER: language},
            decision_models={FIRST_IDENTIFIER: DeterministicDecisionModel()},
        )

    with pytest.raises(ValueError, match="cannot be empty"):
        LanguageModelRegistry(decision_models={"": DeterministicDecisionModel()})


def test_composing_registries_keeps_decision_models_and_refuses_one_identifier_twice() -> None:
    decisions = DeterministicDecisionModel()
    composed = LanguageModelRegistry.compose(
        [
            LanguageModelRegistry(
                models={
                    FIRST_IDENTIFIER: create_model(provider="first-provider", model="first-model")
                }
            ),
            LanguageModelRegistry(decision_models={SECOND_IDENTIFIER: decisions}),
        ]
    )

    assert composed.identifiers == (FIRST_IDENTIFIER,)
    assert composed.decision_identifiers == (SECOND_IDENTIFIER,)
    assert composed.get_decision(SECOND_IDENTIFIER) is decisions

    with pytest.raises(ValueError, match="registered more than once"):
        LanguageModelRegistry.compose(
            [
                LanguageModelRegistry(
                    models={
                        FIRST_IDENTIFIER: create_model(
                            provider="first-provider", model="first-model"
                        )
                    }
                ),
                LanguageModelRegistry(decision_models={FIRST_IDENTIFIER: decisions}),
            ]
        )


#
# Embedding models (ADR 0151)
#


THIRD = "third-provider/embeddings"


def test_a_registry_holds_embedding_models_beside_the_other_kinds() -> None:
    language = create_model(provider="first-provider", model="first-model")
    decisions = DeterministicDecisionModel()
    embeddings = DeterministicEmbeddingModel()
    registry = LanguageModelRegistry(
        models={FIRST_IDENTIFIER: language},
        decision_models={SECOND_IDENTIFIER: decisions},
        embedding_models={THIRD: embeddings},
    )

    assert registry.embedding_identifiers == (THIRD,)
    assert registry.get_embedding(THIRD) is embeddings
    assert registry.get_embedding(FIRST_IDENTIFIER) is None
    assert registry.get(THIRD) is None
    assert registry.get_decision(THIRD) is None


def test_an_identifier_names_an_embedding_model_or_another_kind_never_both() -> None:
    language = create_model(provider="first-provider", model="first-model")
    embeddings = DeterministicEmbeddingModel()

    with pytest.raises(ValueError, match="a language model and an embedding model"):
        LanguageModelRegistry(models={THIRD: language}, embedding_models={THIRD: embeddings})

    with pytest.raises(ValueError, match="a decision model and an embedding model"):
        LanguageModelRegistry(
            decision_models={THIRD: DeterministicDecisionModel()},
            embedding_models={THIRD: embeddings},
        )


def test_composing_registries_keeps_embedding_models_and_refuses_one_identifier_twice() -> None:
    embeddings = DeterministicEmbeddingModel()
    composed = LanguageModelRegistry.compose(
        [
            LanguageModelRegistry(
                decision_models={SECOND_IDENTIFIER: DeterministicDecisionModel()}
            ),
            LanguageModelRegistry(embedding_models={THIRD: embeddings}),
        ]
    )

    assert composed.embedding_identifiers == (THIRD,)
    assert composed.get_embedding(THIRD) is embeddings

    with pytest.raises(ValueError, match="Embedding model identifier .* more than once"):
        LanguageModelRegistry.compose(
            [
                LanguageModelRegistry(decision_models={THIRD: DeterministicDecisionModel()}),
                LanguageModelRegistry(embedding_models={THIRD: embeddings}),
            ]
        )
