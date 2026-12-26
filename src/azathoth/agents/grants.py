"""Grants that let one agent's runs read another agent's slice of the context (ADR 0175).

An agent's runs read its own slice, and no other agent's, unless granted.
A grant names the agent that reads and the agent whose slice it reads; it
is given, and may be revoked, each as a change kept with who made it, when
and why, so who could read what, and since when, can always be read back.
A grant lets a run read, never write: no step ever writes another agent's
slice. What a run reads by a grant is filtered by the compartments its
caller may see, as everything it reads is.
"""

from enum import StrEnum
from typing import Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from azathoth.agents.shapes import MAX_REASON_LENGTH, AgentError
from azathoth.mutable_context import ContextWriter


class AgentGrantKind(StrEnum):
    """What a change to a grant did: gave it, or revoked it."""

    GRANTED = "granted"
    REVOKED = "revoked"


class AgentGrantError(AgentError, ValueError):
    """Raised when a grant is given that stands, or revoked when none stands."""


class AgentGrant(BaseModel):
    """One change to whether an agent's runs may read another agent's slice.

    `reader_id` is the agent whose runs read, `agent_id` the agent whose
    slice they read. Its revision counts the changes to the grant between
    the two, this one included.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    reader_id: UUID
    agent_id: UUID
    kind: AgentGrantKind
    revision: int = Field(ge=1)
    changed_by: ContextWriter
    changed_at: AwareDatetime
    reason: str | None = Field(default=None, min_length=1, max_length=MAX_REASON_LENGTH)

    @model_validator(mode="after")
    def check_agents(
        self,
    ) -> Self:
        """Refuse a grant of an agent's own slice, which it reads already.

        Raises:
            ValueError: The reader is the agent read.
        """

        if self.reader_id == self.agent_id:
            raise ValueError(f"Agent {self.agent_id} reads its own slice already.")

        return self


def stands(
    history: tuple[AgentGrant, ...],
) -> bool:
    """Return whether a grant's history leaves it standing: its last change gave it."""

    return bool(history) and history[-1].kind is AgentGrantKind.GRANTED


def next_grant(
    history: tuple[AgentGrant, ...],
    *,
    reader_id: UUID,
    agent_id: UUID,
    kind: AgentGrantKind,
    changed_by: ContextWriter,
    changed_at: AwareDatetime,
    reason: str | None = None,
) -> AgentGrant:
    """Return the change a grant or a revocation makes after the grant's history.

    Raises:
        AgentGrantError: It gives a grant that stands, or revokes one that
            does not.
        ValueError: The reader is the agent read, or the reason is refused.
    """

    standing = stands(history)

    if kind is AgentGrantKind.GRANTED and standing:
        raise AgentGrantError(f"Agent {reader_id} may read the slice of agent {agent_id} already.")

    if kind is AgentGrantKind.REVOKED and not standing:
        raise AgentGrantError(
            f"Agent {reader_id} may not read the slice of agent {agent_id}, so nothing is revoked."
        )

    return AgentGrant(
        reader_id=reader_id,
        agent_id=agent_id,
        kind=kind,
        revision=len(history) + 1,
        changed_by=changed_by,
        changed_at=changed_at,
        reason=reason,
    )


__all__ = [
    "AgentGrant",
    "AgentGrantError",
    "AgentGrantKind",
    "next_grant",
    "stands",
]
