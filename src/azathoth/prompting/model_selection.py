"""Model-selection authority for prompt-backed specifications."""

from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
)

from azathoth.providers import ModelEffort, ModelRequirements, split_effort, with_effort


class PortfolioModelSelection(BaseModel):
    """Allow Azathoth to select a model satisfying declared requirements."""

    model_config = ConfigDict(frozen=True)

    requirements: ModelRequirements


class FixedModelSelection(BaseModel):
    """Require one exact provider-qualified model, at one effort when it names one.

    `effort` asks the model for an effort it takes (ADR 0152), and makes
    the identifier name the variant: `provider/model@low`. A selection
    without one serializes as selections always did, so the digest of a
    workflow that names none does not change.
    """

    model_config = ConfigDict(frozen=True)

    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    effort: ModelEffort | None = None

    @model_serializer(mode="wrap")
    def serialize_without_an_effort_it_does_not_name(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the selection, leaving out an effort it does not name."""

        serialized: dict[str, Any] = handler(self)

        if self.effort is None:
            serialized.pop("effort", None)

        return serialized

    @property
    def identifier(
        self,
    ) -> str:
        """Return the required provider-qualified model identifier, naming any effort."""

        return with_effort(f"{self.provider}/{self.model}", self.effort)

    @classmethod
    def from_identifier(
        cls,
        identifier: str,
    ) -> "FixedModelSelection":
        """Return the selection an identifier names: `provider/model`, or `provider/model@low`.

        Raises:
            ValueError: The identifier names no provider or no model.
        """

        base, effort = split_effort(identifier)
        provider, separator, model = base.partition("/")

        if not separator or not provider or not model:
            raise ValueError(
                f"Model identifier {identifier!r} must name a provider and a model, "
                "as provider/model."
            )

        return cls(provider=provider, model=model, effort=effort)


ModelSelection = PortfolioModelSelection | FixedModelSelection
