"""The agent a run's tree acts for, when it acts for one (ADR 0174).

An entry point records the agent in the root run's initial context, as a
`workflow.run.agent` event, and lineage carries it down the tree, so every
child acts for its root's agent. A run that acts for none records nothing,
and its lineage carries none.
"""

from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError

from azathoth.context.models import Context, ContextEvent

RUN_AGENT_EVENT_TYPE: Final = "workflow.run.agent"
"""The event that records the agent a root run acts for."""


class RunAgentError(ValueError):
    """Raised when a context's agent is not one agent."""


class _RunAgent(BaseModel):
    """What a `workflow.run.agent` event holds: the agent's ID."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    agent_id: UUID


def create_run_agent_event(
    agent_id: UUID,
    *,
    producer: str,
    occurred_at: datetime | None = None,
) -> ContextEvent:
    """Create the event that records the agent a root run acts for."""

    return ContextEvent(
        event_type=RUN_AGENT_EVENT_TYPE,
        payload=_RunAgent(agent_id=agent_id).model_dump(mode="json"),
        producer=producer,
        occurred_at=occurred_at if occurred_at is not None else datetime.now(UTC),
    )


def run_agent(
    context: Context,
) -> UUID | None:
    """Return the agent a context records its run acts for, or None.

    Raises:
        RunAgentError: The context records more than one agent, or one that
            is not an agent's ID.
    """

    events = context.by_type(RUN_AGENT_EVENT_TYPE)

    if not events:
        return None

    if len(events) > 1:
        raise RunAgentError(f"A context records its agent once; this one has {len(events)}.")

    try:
        return _RunAgent.model_validate(events[0].payload).agent_id
    except ValidationError as error:
        raise RunAgentError(f"A {RUN_AGENT_EVENT_TYPE} event holds no agent.") from error


__all__ = [
    "RUN_AGENT_EVENT_TYPE",
    "RunAgentError",
    "create_run_agent_event",
    "run_agent",
]
