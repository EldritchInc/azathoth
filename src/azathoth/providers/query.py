"""Queries for discovering eligible language models."""

from pydantic import BaseModel, ConfigDict, Field

from azathoth.providers.models import (
    ModelCapability,
    ModelEffort,
    ModelMetadata,
    ModelModality,
    SortedFrozenSet,
    model_kind,
)
from azathoth.providers.requirements import ModelRequirements


class ModelQuery(BaseModel):
    """Requirements used to discover eligible language models."""

    model_config = ConfigDict(frozen=True)

    providers: SortedFrozenSet[str] = frozenset()
    required_capabilities: SortedFrozenSet[ModelCapability] = frozenset()
    required_input_modalities: SortedFrozenSet[ModelModality] = frozenset()
    required_output_modalities: SortedFrozenSet[ModelModality] = frozenset()

    minimum_context_window_tokens: int | None = Field(
        default=None,
        gt=0,
    )
    minimum_output_tokens: int | None = Field(
        default=None,
        gt=0,
    )

    maximum_input_usd_per_million_tokens: float | None = Field(
        default=None,
        ge=0.0,
    )
    maximum_output_usd_per_million_tokens: float | None = Field(
        default=None,
        ge=0.0,
    )

    require_known_pricing: bool = False

    efforts: SortedFrozenSet[ModelEffort] = frozenset()
    """The efforts of which a model must take at least one, when any are named (ADR 0152)."""

    def matches(
        self,
        model: ModelMetadata,
    ) -> bool:
        """Return whether a model satisfies every configured requirement.

        A query finds models of one kind: decision models only when it asks
        for decisions (ADR 0150), embedding models only when it asks for
        embeddings (ADR 0151), and otherwise language models alone.
        """

        if self.providers and model.provider not in self.providers:
            return False

        if self.efforts and not self.efforts & model.efforts:
            return False

        if model_kind(self.required_output_modalities) != model_kind(model.output_modalities):
            return False

        if not self.required_capabilities.issubset(model.capabilities):
            return False

        if not self.required_input_modalities.issubset(model.input_modalities):
            return False

        if not self.required_output_modalities.issubset(model.output_modalities):
            return False

        if self.minimum_context_window_tokens is not None:
            if model.context_window_tokens is None:
                return False

            if model.context_window_tokens < self.minimum_context_window_tokens:
                return False

        if self.minimum_output_tokens is not None:
            if model.maximum_output_tokens is None:
                return False

            if model.maximum_output_tokens < self.minimum_output_tokens:
                return False

        pricing_constraints_present = (
            self.maximum_input_usd_per_million_tokens is not None
            or self.maximum_output_usd_per_million_tokens is not None
        )

        if (self.require_known_pricing or pricing_constraints_present) and model.pricing is None:
            return False

        if model.pricing is not None:
            if (
                self.maximum_input_usd_per_million_tokens is not None
                and model.pricing.input_usd_per_million_tokens
                > self.maximum_input_usd_per_million_tokens
            ):
                return False

            if (
                self.maximum_output_usd_per_million_tokens is not None
                and model.pricing.output_usd_per_million_tokens
                > self.maximum_output_usd_per_million_tokens
            ):
                return False

        return True

    @property
    def asks_for_decisions(
        self,
    ) -> bool:
        """Return whether the query is for a decision model."""

        return ModelModality.DECISION in self.required_output_modalities

    @property
    def asks_for_embeddings(
        self,
    ) -> bool:
        """Return whether the query is for an embedding model."""

        return ModelModality.EMBEDDINGS in self.required_output_modalities

    @classmethod
    def from_requirements(
        cls,
        requirements: ModelRequirements,
        *,
        providers: frozenset[str] = frozenset(),
    ) -> "ModelQuery":
        """Build a catalog query from workload model requirements."""

        return cls(
            providers=providers,
            required_capabilities=requirements.required_capabilities,
            required_input_modalities=requirements.required_input_modalities,
            required_output_modalities=requirements.required_output_modalities,
            minimum_context_window_tokens=(requirements.minimum_context_window_tokens),
            minimum_output_tokens=requirements.minimum_output_tokens,
            maximum_input_usd_per_million_tokens=(
                requirements.maximum_input_usd_per_million_tokens
            ),
            maximum_output_usd_per_million_tokens=(
                requirements.maximum_output_usd_per_million_tokens
            ),
            require_known_pricing=requirements.require_known_pricing,
            efforts=requirements.efforts,
        )

    def variants(
        self,
        models: tuple[ModelMetadata, ...],
    ) -> tuple[ModelMetadata, ...]:
        """Return the models a query found as its candidates: each one, or its variants.

        A query that names efforts finds each model's variants at those of
        them it takes, in the order of the efforts (ADR 0152); one that
        names none finds each model as it is.
        """

        if not self.efforts:
            return models

        return tuple(
            model.at_effort(effort)
            for model in models
            for effort in ModelEffort
            if effort in self.efforts and effort in model.efforts
        )
