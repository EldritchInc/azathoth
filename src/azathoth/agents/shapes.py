"""What an agent is, and every change to it (ADR 0174).

An agent is named by its ID, given when it is created and never reused.
It is `active` from its creation. It can be paused and resumed, stopped
and resumed, and ended. Ending is for ever: an ended agent keeps a
tombstone saying who ended it, when and why, and is never changed again.

Every change is kept as an `AgentChange`, in the order made, and none is
ever changed or removed. An agent's revision is the number of changes made
to it, its creation included.
"""

from enum import StrEnum
from typing import Final, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from azathoth.mutable_context import ContextWriter

MAX_AGENT_NAME_LENGTH: Final = 255
"""The longest an agent's name may be."""

MAX_REASON_LENGTH: Final = 1000
"""The longest the reason given for a change may be."""

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")


class AgentStatus(StrEnum):
    """Where an agent is in its life."""

    ACTIVE = "active"
    PAUSED = "paused"
    STOPPED = "stopped"
    ENDED = "ended"


class AgentChangeKind(StrEnum):
    """What a change does to an agent."""

    CREATED = "created"
    PAUSED = "paused"
    RESUMED = "resumed"
    STOPPED = "stopped"
    ENDED = "ended"


BECOMES: Final[dict[AgentChangeKind, AgentStatus]] = {
    AgentChangeKind.CREATED: AgentStatus.ACTIVE,
    AgentChangeKind.PAUSED: AgentStatus.PAUSED,
    AgentChangeKind.RESUMED: AgentStatus.ACTIVE,
    AgentChangeKind.STOPPED: AgentStatus.STOPPED,
    AgentChangeKind.ENDED: AgentStatus.ENDED,
}
"""The status each change leaves an agent in."""

ALLOWED_FROM: Final[dict[AgentChangeKind, frozenset[AgentStatus]]] = {
    AgentChangeKind.PAUSED: frozenset({AgentStatus.ACTIVE}),
    AgentChangeKind.RESUMED: frozenset({AgentStatus.PAUSED, AgentStatus.STOPPED}),
    AgentChangeKind.STOPPED: frozenset({AgentStatus.ACTIVE, AgentStatus.PAUSED}),
    AgentChangeKind.ENDED: frozenset({AgentStatus.ACTIVE, AgentStatus.PAUSED, AgentStatus.STOPPED}),
}
"""The statuses each change may be made from; an agent is created only once."""


class AgentError(Exception):
    """An agent could not be changed as asked."""


class AgentNotFoundError(AgentError, LookupError):
    """No agent has the ID asked for."""

    def __init__(
        self,
        agent_id: UUID,
    ) -> None:
        self.agent_id = agent_id
        super().__init__(f"No agent has ID {agent_id}.")


class AgentEndedError(AgentError):
    """The agent was ended, and an ended agent is never changed again."""

    def __init__(
        self,
        agent_id: UUID,
    ) -> None:
        self.agent_id = agent_id
        super().__init__(f"Agent {agent_id} was ended, and is never changed again.")


class AgentChangeRefusedError(AgentError, ValueError):
    """The change cannot be made from the status the agent is in."""

    def __init__(
        self,
        agent_id: UUID,
        change: AgentChangeKind,
        status: AgentStatus,
    ) -> None:
        self.agent_id = agent_id
        self.change = change
        self.status = status
        super().__init__(f"Agent {agent_id} is {status.value}, so it cannot be {change.value}.")


def check_name(
    name: str,
) -> str:
    """Return a name that is one line, with no space around it.

    Raises:
        ValueError: It is empty, longer than `MAX_AGENT_NAME_LENGTH`, spans
            lines, or has space around it.
    """

    if not name or name != name.strip() or len(name) > MAX_AGENT_NAME_LENGTH:
        raise ValueError(
            f"An agent's name is 1 to {MAX_AGENT_NAME_LENGTH} characters with no space "
            f"around it; got {name!r}."
        )

    if any(character in name for character in "\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"):
        raise ValueError(f"An agent's name is one line; got {name!r}.")

    return name


class AgentEnding(BaseModel):
    """An ended agent's tombstone: who ended it, when, and why."""

    model_config = _FROZEN

    ended_by: ContextWriter
    ended_at: AwareDatetime
    reason: str | None = Field(default=None, min_length=1, max_length=MAX_REASON_LENGTH)


class Agent(BaseModel):
    """An agent: its ID, its name, who created it, where it is in its life, and how it ended."""

    model_config = _FROZEN

    id: UUID
    name: str
    status: AgentStatus
    revision: int = Field(ge=1)
    created_by: ContextWriter
    created_at: AwareDatetime
    changed_at: AwareDatetime
    ending: AgentEnding | None = None

    @field_validator("name")
    @classmethod
    def check_agent_name(
        cls,
        name: str,
    ) -> str:
        """Require a name that is one line, with no space around it."""

        return check_name(name)

    @model_validator(mode="after")
    def check_ending(
        self,
    ) -> Self:
        """Require a tombstone of an ended agent, and of no other.

        Raises:
            ValueError: An ended agent has none, or another has one.
        """

        if (self.status is AgentStatus.ENDED) != (self.ending is not None):
            raise ValueError("An agent has a tombstone exactly when it was ended.")

        return self


class AgentChange(BaseModel):
    """One change to an agent: what it did, its revision, who made it, when and why."""

    model_config = _FROZEN

    agent_id: UUID
    kind: AgentChangeKind
    revision: int = Field(ge=1)
    changed_by: ContextWriter
    changed_at: AwareDatetime
    reason: str | None = Field(default=None, min_length=1, max_length=MAX_REASON_LENGTH)


def run_refusal(
    agent: Agent | None,
    agent_id: UUID,
) -> str | None:
    """Return why a run may not be started for an agent, or None when it may (ADR 0174).

    A run is started only for an agent that exists and is active.
    """

    if agent is None:
        return f"No agent has ID {agent_id}."

    if agent.status is not AgentStatus.ACTIVE:
        return f"Agent {agent_id} is {agent.status.value}, so no run is started for it."

    return None


def created(
    agent_id: UUID,
    name: str,
    *,
    created_by: ContextWriter,
    created_at: AwareDatetime,
) -> tuple[Agent, AgentChange]:
    """Return a new agent and the change that created it.

    Raises:
        ValueError: The name is refused.
    """

    agent = Agent(
        id=agent_id,
        name=name,
        status=AgentStatus.ACTIVE,
        revision=1,
        created_by=created_by,
        created_at=created_at,
        changed_at=created_at,
    )
    change = AgentChange(
        agent_id=agent_id,
        kind=AgentChangeKind.CREATED,
        revision=1,
        changed_by=created_by,
        changed_at=created_at,
    )

    return agent, change


def changed(
    agent: Agent,
    kind: AgentChangeKind,
    *,
    changed_by: ContextWriter,
    changed_at: AwareDatetime,
    reason: str | None = None,
) -> tuple[Agent, AgentChange]:
    """Return an agent as a change leaves it, and the change.

    Raises:
        AgentEndedError: The agent was ended.
        AgentChangeRefusedError: The change cannot be made from its status,
            or it would create the agent again.
        ValueError: The reason is refused.
    """

    if agent.status is AgentStatus.ENDED:
        raise AgentEndedError(agent.id)

    if kind not in ALLOWED_FROM or agent.status not in ALLOWED_FROM[kind]:
        raise AgentChangeRefusedError(agent.id, kind, agent.status)

    change = AgentChange(
        agent_id=agent.id,
        kind=kind,
        revision=agent.revision + 1,
        changed_by=changed_by,
        changed_at=changed_at,
        reason=reason,
    )
    ending = (
        AgentEnding(ended_by=changed_by, ended_at=changed_at, reason=reason)
        if kind is AgentChangeKind.ENDED
        else None
    )
    after = agent.model_copy(
        update={
            "status": BECOMES[kind],
            "revision": change.revision,
            "changed_at": changed_at,
            "ending": ending,
        }
    )

    return Agent.model_validate(after.model_dump()), change


__all__ = [
    "ALLOWED_FROM",
    "BECOMES",
    "MAX_AGENT_NAME_LENGTH",
    "MAX_REASON_LENGTH",
    "Agent",
    "AgentChange",
    "AgentChangeKind",
    "AgentChangeRefusedError",
    "AgentEndedError",
    "AgentEnding",
    "AgentError",
    "AgentNotFoundError",
    "AgentStatus",
    "changed",
    "check_name",
    "created",
    "run_refusal",
]
