"""Runtime registry of executable language, decision and embedding models."""

from collections.abc import Mapping, Sequence

from azathoth.providers.decisions import DecisionModel
from azathoth.providers.embeddings import EmbeddingModel
from azathoth.providers.models import split_effort
from azathoth.providers.protocol import EffortLanguageModel, LanguageModel


class LanguageModelRegistry:
    """Resolve executable models by provider-qualified identifier.

    A registry holds language models, which complete prompts; decision
    models, which answer typed questions (ADR 0150); and embedding models,
    which turn texts into vectors (ADR 0151). An identifier names one model
    of one kind.
    """

    def __init__(
        self,
        models: Mapping[str, LanguageModel] | None = None,
        *,
        decision_models: Mapping[str, DecisionModel] | None = None,
        embedding_models: Mapping[str, EmbeddingModel] | None = None,
    ) -> None:
        """Create an immutable registry of executable models.

        Raises:
            ValueError: An identifier is empty, or names models of two kinds.
        """

        resolved_models = dict(models or {})
        resolved_decision_models = dict(decision_models or {})
        resolved_embedding_models = dict(embedding_models or {})
        kinds: tuple[tuple[str, Mapping[str, object]], ...] = (
            ("a language model", resolved_models),
            ("a decision model", resolved_decision_models),
            ("an embedding model", resolved_embedding_models),
        )

        if any(not identifier for _, kind in kinds for identifier in kind):
            raise ValueError("Language model identifiers cannot be empty.")

        for index, (first_name, first) in enumerate(kinds):
            for second_name, second in kinds[index + 1 :]:
                both = sorted(set(first) & set(second))

                if both:
                    raise ValueError(
                        f"Model identifier {both[0]!r} names {first_name} and {second_name}."
                    )

        self._models = resolved_models
        self._decision_models = resolved_decision_models
        self._embedding_models = resolved_embedding_models

    @property
    def identifiers(
        self,
    ) -> tuple[str, ...]:
        """Return registered language model identifiers in insertion order."""

        return tuple(self._models)

    @property
    def decision_identifiers(
        self,
    ) -> tuple[str, ...]:
        """Return registered decision model identifiers in insertion order."""

        return tuple(self._decision_models)

    @property
    def embedding_identifiers(
        self,
    ) -> tuple[str, ...]:
        """Return registered embedding model identifiers in insertion order."""

        return tuple(self._embedding_models)

    def get(
        self,
        identifier: str,
    ) -> LanguageModel | None:
        """Return the executable language model registered for an identifier.

        An identifier naming an effort, `provider/model@low`, returns the
        model asked for that effort, when the model can be asked for one
        (ADR 0152). Whether it takes that effort is the catalog's to say.
        """

        exact = self._models.get(identifier)

        if exact is not None:
            return exact

        base, effort = split_effort(identifier)
        model = None if effort is None else self._models.get(base)

        if effort is None or not isinstance(model, EffortLanguageModel):
            return None

        return model.at_effort(effort)

    def get_decision(
        self,
        identifier: str,
    ) -> DecisionModel | None:
        """Return the executable decision model registered for an identifier."""

        return self._decision_models.get(identifier)

    def get_embedding(
        self,
        identifier: str,
    ) -> EmbeddingModel | None:
        """Return the executable embedding model registered for an identifier."""

        return self._embedding_models.get(identifier)

    @classmethod
    def compose(
        cls,
        registries: Sequence["LanguageModelRegistry"],
    ) -> "LanguageModelRegistry":
        """Combine registries while preserving deterministic model order.

        Raises:
            ValueError: An identifier is registered more than once.
        """

        models: dict[str, LanguageModel] = {}
        decision_models: dict[str, DecisionModel] = {}
        embedding_models: dict[str, EmbeddingModel] = {}

        def refuse_twice(identifier: str, kind: str) -> None:
            if (
                identifier in models
                or identifier in decision_models
                or (identifier in embedding_models)
            ):
                raise ValueError(f"{kind} identifier {identifier!r} is registered more than once.")

        for registry in registries:
            for identifier in registry.identifiers:
                refuse_twice(identifier, "Language model")
                language_model = registry.get(identifier)

                assert language_model is not None

                models[identifier] = language_model

            for identifier in registry.decision_identifiers:
                refuse_twice(identifier, "Decision model")
                decision_model = registry.get_decision(identifier)

                assert decision_model is not None

                decision_models[identifier] = decision_model

            for identifier in registry.embedding_identifiers:
                refuse_twice(identifier, "Embedding model")
                embedding_model = registry.get_embedding(identifier)

                assert embedding_model is not None

                embedding_models[identifier] = embedding_model

        return cls(
            models=models,
            decision_models=decision_models,
            embedding_models=embedding_models,
        )
