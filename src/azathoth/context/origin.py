"""Where a run's tree came from: who started it, and whether it was started for production.

A tree is production when its root run was started as a production
invocation: its initial context opens with the invocation event, and it
records no lineage. A child is always started as an invocation, so whether
it is production is its root's to say, and its lineage carries it down.

Who started a tree is its caller: a principal, as the instance knew them,
and whether the instance authenticated them or took them at their word.
An entry point records the caller in the root run's initial context, and
lineage carries it down the tree too. Nothing here says what a principal
is: it is the instance's own word for whoever called it (ADR 0165).
"""

import unicodedata
from datetime import UTC, datetime
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from azathoth.context.models import Context, ContextEvent

PRODUCTION_INVOCATION_EVENT_TYPE: Final = "production.invocation.received"
"""The event a production invocation's initial context opens with."""

RUN_CALLER_EVENT_TYPE: Final = "workflow.run.caller"
"""The event that records who started a root run."""

MAX_PRINCIPAL_LENGTH: Final = 500
"""The most characters a caller's principal holds."""


class RunCallerError(ValueError):
    """Raised when a context's caller is not one caller."""


class Caller(BaseModel):
    """Who started a tree: the instance's word for them, and whether it authenticated them."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    principal: str = Field(min_length=1, max_length=MAX_PRINCIPAL_LENGTH)
    authenticated: bool = False

    @field_validator("principal")
    @classmethod
    def check_principal(
        cls,
        principal: str,
    ) -> str:
        """Require one line of text, in its composed form."""

        composed = unicodedata.normalize("NFC", principal)

        if not composed.strip():
            raise ValueError("A caller's principal must not be blank.")

        if any(unicodedata.category(character) == "Cc" for character in composed):
            raise ValueError("A caller's principal must not hold control characters.")

        return composed


def create_run_caller_event(
    caller: Caller,
    *,
    producer: str,
    occurred_at: datetime | None = None,
) -> ContextEvent:
    """Create the event that records who started a root run."""

    return ContextEvent(
        event_type=RUN_CALLER_EVENT_TYPE,
        payload=caller.model_dump(mode="json"),
        producer=producer,
        occurred_at=occurred_at if occurred_at is not None else datetime.now(UTC),
    )


def run_caller(
    context: Context,
) -> Caller | None:
    """Return who a context records started its run, or None.

    Raises:
        RunCallerError: The context records more than one caller, or one
            that is not a caller.
    """

    events = context.by_type(RUN_CALLER_EVENT_TYPE)

    if not events:
        return None

    if len(events) > 1:
        raise RunCallerError(f"A context records its caller once; this one has {len(events)}.")

    try:
        return Caller.model_validate(events[0].payload)
    except ValidationError as error:
        raise RunCallerError(f"A {RUN_CALLER_EVENT_TYPE} event holds no caller.") from error


def started_for_production(
    context: Context,
) -> bool:
    """Return whether a run was started as a production invocation."""

    return bool(context.by_type(PRODUCTION_INVOCATION_EVENT_TYPE))


__all__ = [
    "MAX_PRINCIPAL_LENGTH",
    "PRODUCTION_INVOCATION_EVENT_TYPE",
    "RUN_CALLER_EVENT_TYPE",
    "Caller",
    "RunCallerError",
    "create_run_caller_event",
    "run_caller",
    "started_for_production",
]
