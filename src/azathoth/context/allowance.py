"""The models a run may use, recorded in its initial context (ADR 0168).

A run may be started with the models it may use, as the wiki's judge and
weigher are, with the models their role names. They are recorded in the
root run's initial context, and travel down its tree in each child's
lineage, as its label and budget do, so a child in its own process is held
to them too. A step sends nothing to a language model they do not name, and
asks nothing of a decision model they do not name as one. A run recording
none may use any model its steps select.
"""

from datetime import UTC, datetime
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from azathoth.context.models import Context, ContextEvent
from azathoth.providers.models import split_effort

RUN_MODELS_EVENT_TYPE: Final = "workflow.run.models"
"""The event type of the models a run may use."""


class RunModelsError(ValueError):
    """Raised when a context's models a run may use are not one set of models."""


class RunModels(BaseModel):
    """The language models and decision models a run may use, by `<provider>/<model>`.

    A model named without an effort allows each effort of it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    language: tuple[str, ...] = ()
    decision: tuple[str, ...] = ()

    @model_validator(mode="after")
    def names_a_model(
        self,
    ) -> Self:
        """Require at least one model of some kind: a run allowed none could ask nothing."""

        if not self.language and not self.decision:
            raise ValueError("A run given models to use is given at least one model.")

        return self

    def allows(
        self,
        identifier: str,
        *,
        decides: bool,
    ) -> bool:
        """Return whether a run may ask a model, as a decision model when `decides`."""

        named = self.decision if decides else self.language

        return identifier in named or split_effort(identifier)[0] in named

    def refusal(
        self,
        identifier: str,
        *,
        decides: bool,
    ) -> str:
        """Say that a run may not ask a model, and which it may."""

        kind = "decision model" if decides else "model"
        named = self.decision if decides else self.language
        may = ", ".join(named) if named else "none"

        return f"{identifier} is not a {kind} this run may use; it may use {may}."


def create_run_models_event(
    models: RunModels,
    *,
    producer: str,
    occurred_at: datetime | None = None,
) -> ContextEvent:
    """Create the event that records the models a run may use."""

    return ContextEvent(
        event_type=RUN_MODELS_EVENT_TYPE,
        payload=models.model_dump(mode="json"),
        producer=producer,
        occurred_at=occurred_at if occurred_at is not None else datetime.now(UTC),
    )


def run_models(
    context: Context,
) -> RunModels | None:
    """Return the models a context records its run may use, or None when it records none.

    Raises:
        RunModelsError: The context records them more than once, or records
            something that is not models a run may use.
    """

    events = context.by_type(RUN_MODELS_EVENT_TYPE)

    if not events:
        return None

    if len(events) > 1:
        raise RunModelsError(
            f"A context records the models a run may use once; this one has {len(events)}."
        )

    try:
        return RunModels.model_validate(events[0].payload)
    except ValidationError as error:
        raise RunModelsError(
            f"A {RUN_MODELS_EVENT_TYPE} event holds no models a run may use."
        ) from error


__all__ = [
    "RUN_MODELS_EVENT_TYPE",
    "RunModels",
    "RunModelsError",
    "create_run_models_event",
    "run_models",
]
