"""Provider-neutral requirements declared by model-backed workloads."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, model_serializer

from azathoth.providers.models import (
    ModelCapability,
    ModelEffort,
    ModelModality,
    SortedFrozenSet,
)


class ModelRequirements(BaseModel):
    """Capabilities and limits required from a language model.

    `efforts` asks for a model's variants at those efforts, each a model of
    its own, rather than the model asked for none (ADR 0152): a model that
    takes none of them is not one. Requirements without them serialize as
    they always did, so no workflow's digest changes.
    """

    model_config = ConfigDict(frozen=True)

    required_capabilities: SortedFrozenSet[ModelCapability] = frozenset()
    required_input_modalities: SortedFrozenSet[ModelModality] = frozenset({ModelModality.TEXT})
    required_output_modalities: SortedFrozenSet[ModelModality] = frozenset({ModelModality.TEXT})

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

    @model_serializer(mode="wrap")
    def serialize_without_efforts_it_does_not_ask_for(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the requirements, leaving out efforts when they ask for none."""

        serialized: dict[str, Any] = handler(self)

        if not self.efforts:
            serialized.pop("efforts", None)

        return serialized
