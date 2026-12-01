"""Runtime registry of executable language and decision models."""

from collections.abc import Mapping, Sequence

from azathoth.providers.decisions import DecisionModel
from azathoth.providers.protocol import LanguageModel


class LanguageModelRegistry:
    """Resolve executable models by provider-qualified identifier.

    A registry holds language models, which complete prompts, and decision
    models, which answer typed questions (ADR 0150). An identifier names one
    model of one kind.
    """

    def __init__(
        self,
        models: Mapping[str, LanguageModel] | None = None,
        *,
        decision_models: Mapping[str, DecisionModel] | None = None,
    ) -> None:
        """Create an immutable registry of executable models.

        Raises:
            ValueError: An identifier is empty, or names a language model and
                a decision model both.
        """

        resolved_models = dict(models or {})
        resolved_decision_models = dict(decision_models or {})

        if any(not identifier for identifier in (*resolved_models, *resolved_decision_models)):
            raise ValueError("Language model identifiers cannot be empty.")

        both = sorted(set(resolved_models) & set(resolved_decision_models))

        if both:
            raise ValueError(
                f"Model identifier {both[0]!r} names a language model and a decision model."
            )

        self._models = resolved_models
        self._decision_models = resolved_decision_models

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

    def get(
        self,
        identifier: str,
    ) -> LanguageModel | None:
        """Return the executable language model registered for an identifier."""

        return self._models.get(identifier)

    def get_decision(
        self,
        identifier: str,
    ) -> DecisionModel | None:
        """Return the executable decision model registered for an identifier."""

        return self._decision_models.get(identifier)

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

        for registry in registries:
            for identifier in registry.identifiers:
                if identifier in models or identifier in decision_models:
                    raise ValueError(
                        f"Language model identifier {identifier!r} is registered more than once."
                    )

                language_model = registry.get(identifier)

                assert language_model is not None

                models[identifier] = language_model

            for identifier in registry.decision_identifiers:
                if identifier in models or identifier in decision_models:
                    raise ValueError(
                        f"Decision model identifier {identifier!r} is registered more than once."
                    )

                decision_model = registry.get_decision(identifier)

                assert decision_model is not None

                decision_models[identifier] = decision_model

        return cls(models=models, decision_models=decision_models)
