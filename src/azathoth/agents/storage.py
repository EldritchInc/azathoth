"""Where agents are kept: each agent as it stands, and every change ever made to one (ADR 0174).

An agent is kept as its latest change left it. Every change, its creation
included, is also kept, in the order made, and none is ever changed or
removed, so an agent's life can always be read back, an ended one's too.
"""

import threading
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final, Protocol
from uuid import UUID, uuid4

from azathoth.agents.shapes import (
    Agent,
    AgentChange,
    AgentChangeKind,
    AgentNotFoundError,
    changed,
    check_name,
    created,
)
from azathoth.mutable_context import ContextWriter
from azathoth.persistence import (
    Database,
    Row,
    Session,
    SQLiteDatabase,
    Table,
    require_text,
)

AGENT_TABLES: Final = (
    Table(
        name="agents",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                agents (
                    agent_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    document TEXT NOT NULL
                )
            """,
        ),
    ),
    Table(
        name="agent_changes",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                agent_changes (
                    agent_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    changed_at TEXT NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (agent_id, revision)
                )
            """,
        ),
    ),
)
"""The agents' tables, first declared in schema version 11, so nothing is backfilled.

`agents` holds each agent as its latest change left it, replaced by every
change. `agent_changes` holds every change to every agent, under the
revision it raised the agent to, never changed or removed.
"""


class AgentRepository(Protocol):
    """Keep agents, and every change to them."""

    def create(
        self,
        name: str,
        *,
        created_by: ContextWriter,
        created_at: datetime,
        agent_id: UUID | None = None,
        loop_workflow_id: UUID | None = None,
    ) -> Agent:
        """Create an active agent, under a new ID unless given one, and return it.

        It loops on `loop_workflow_id` when given (ADR 0175).

        Raises:
            ValueError: The name is refused, or an agent has the ID given.
        """

        ...

    def change(
        self,
        agent_id: UUID,
        kind: AgentChangeKind,
        *,
        changed_by: ContextWriter,
        changed_at: datetime,
        reason: str | None = None,
        loop_workflow_id: UUID | None = None,
    ) -> Agent:
        """Make a change to an agent, keep it, and return the agent as it leaves it.

        A `looped` change sets its loop workflow to `loop_workflow_id`, or
        clears it given None (ADR 0175).

        Raises:
            AgentNotFoundError: No agent has the ID.
            AgentEndedError: The agent was ended.
            AgentChangeRefusedError: The change cannot be made from its status.
            ValueError: The reason is refused.
        """

        ...

    def agent(
        self,
        agent_id: UUID,
    ) -> Agent | None:
        """Return an agent as it stands, ended or not, or None when no agent has the ID."""

        ...

    def agents(
        self,
        *,
        ended: bool = False,
    ) -> tuple[Agent, ...]:
        """Return the agents, oldest first, the ended ones only when asked for."""

        ...

    def changes(
        self,
        agent_id: UUID,
    ) -> tuple[AgentChange, ...]:
        """Return every change to an agent, oldest first, or none when no agent has the ID."""

        ...


def _ordered(
    agents: Sequence[Agent],
    *,
    ended: bool,
) -> tuple[Agent, ...]:
    """Return agents oldest first, by ID among those created at once, ended ones if asked."""

    return tuple(
        sorted(
            (agent for agent in agents if ended or agent.ending is None),
            key=lambda agent: (agent.created_at, str(agent.id)),
        )
    )


class InMemoryAgentRepository:
    """Keep agents in memory, for tests and short-lived instances."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._agents: dict[UUID, Agent] = {}
        self._changes: dict[UUID, list[AgentChange]] = {}

    def create(
        self,
        name: str,
        *,
        created_by: ContextWriter,
        created_at: datetime,
        agent_id: UUID | None = None,
        loop_workflow_id: UUID | None = None,
    ) -> Agent:
        """Create an active agent, under a new ID unless given one, and return it."""

        agent, change = created(
            agent_id or uuid4(),
            check_name(name),
            created_by=created_by,
            created_at=created_at,
            loop_workflow_id=loop_workflow_id,
        )

        with self._lock:
            if agent.id in self._agents:
                raise ValueError(f"An agent has ID {agent.id} already.")

            self._agents[agent.id] = agent
            self._changes[agent.id] = [change]

        return agent

    def change(
        self,
        agent_id: UUID,
        kind: AgentChangeKind,
        *,
        changed_by: ContextWriter,
        changed_at: datetime,
        reason: str | None = None,
        loop_workflow_id: UUID | None = None,
    ) -> Agent:
        """Make a change to an agent, keep it, and return the agent as it leaves it."""

        with self._lock:
            agent = self._agents.get(agent_id)

            if agent is None:
                raise AgentNotFoundError(agent_id)

            after, change = changed(
                agent,
                kind,
                changed_by=changed_by,
                changed_at=changed_at,
                reason=reason,
                loop_workflow_id=loop_workflow_id,
            )
            self._agents[agent_id] = after
            self._changes[agent_id].append(change)

        return after

    def agent(
        self,
        agent_id: UUID,
    ) -> Agent | None:
        """Return an agent as it stands, ended or not, or None when no agent has the ID."""

        with self._lock:
            return self._agents.get(agent_id)

    def agents(
        self,
        *,
        ended: bool = False,
    ) -> tuple[Agent, ...]:
        """Return the agents, oldest first, the ended ones only when asked for."""

        with self._lock:
            return _ordered(tuple(self._agents.values()), ended=ended)

    def changes(
        self,
        agent_id: UUID,
    ) -> tuple[AgentChange, ...]:
        """Return every change to an agent, oldest first, or none when no agent has the ID."""

        with self._lock:
            return tuple(self._changes.get(agent_id, ()))


def _document(
    row: Row,
) -> str:
    """Return the document a row holds."""

    return require_text(row[0], "An agent's document was not text.")


def _insert_change(
    session: Session,
    change: AgentChange,
) -> None:
    """Keep one change."""

    session.execute(
        """
        INSERT INTO agent_changes (agent_id, revision, kind, changed_at, document)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            str(change.agent_id),
            change.revision,
            change.kind.value,
            change.changed_at.isoformat(),
            change.model_dump_json(),
        ),
    )


class SqlAgentRepository:
    """Keep agents in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(AGENT_TABLES)

    def create(
        self,
        name: str,
        *,
        created_by: ContextWriter,
        created_at: datetime,
        agent_id: UUID | None = None,
        loop_workflow_id: UUID | None = None,
    ) -> Agent:
        """Create an active agent, under a new ID unless given one, and return it.

        The agent is checked before the transaction begins, so a refused one
        takes no lock.
        """

        agent, change = created(
            agent_id or uuid4(),
            check_name(name),
            created_by=created_by,
            created_at=created_at,
            loop_workflow_id=loop_workflow_id,
        )

        with self._database.transaction(lock="agents") as session:
            if session.fetchone("SELECT agent_id FROM agents WHERE agent_id = ?", (str(agent.id),)):
                raise ValueError(f"An agent has ID {agent.id} already.")

            session.execute(
                "INSERT INTO agents (agent_id, created_at, status, document) VALUES (?, ?, ?, ?)",
                (
                    str(agent.id),
                    agent.created_at.isoformat(),
                    agent.status.value,
                    agent.model_dump_json(),
                ),
            )
            _insert_change(session, change)

        return agent

    def change(
        self,
        agent_id: UUID,
        kind: AgentChangeKind,
        *,
        changed_by: ContextWriter,
        changed_at: datetime,
        reason: str | None = None,
        loop_workflow_id: UUID | None = None,
    ) -> Agent:
        """Make a change to an agent, keep it, and return the agent as it leaves it."""

        with self._database.transaction(lock="agents") as session:
            row = session.fetchone(
                "SELECT document FROM agents WHERE agent_id = ?", (str(agent_id),)
            )

            if row is None:
                raise AgentNotFoundError(agent_id)

            after, change = changed(
                Agent.model_validate_json(_document(row)),
                kind,
                changed_by=changed_by,
                changed_at=changed_at,
                reason=reason,
                loop_workflow_id=loop_workflow_id,
            )
            session.execute(
                "UPDATE agents SET status = ?, document = ? WHERE agent_id = ?",
                (after.status.value, after.model_dump_json(), str(agent_id)),
            )
            _insert_change(session, change)

        return after

    def agent(
        self,
        agent_id: UUID,
    ) -> Agent | None:
        """Return an agent as it stands, ended or not, or None when no agent has the ID."""

        with self._database.transaction(read_only=True) as session:
            row = session.fetchone(
                "SELECT document FROM agents WHERE agent_id = ?", (str(agent_id),)
            )

        return None if row is None else Agent.model_validate_json(_document(row))

    def agents(
        self,
        *,
        ended: bool = False,
    ) -> tuple[Agent, ...]:
        """Return the agents, oldest first, the ended ones only when asked for."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall("SELECT document FROM agents")

        return _ordered(
            tuple(Agent.model_validate_json(_document(row)) for row in rows), ended=ended
        )

    def changes(
        self,
        agent_id: UUID,
    ) -> tuple[AgentChange, ...]:
        """Return every change to an agent, oldest first, or none when no agent has the ID."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                "SELECT document FROM agent_changes WHERE agent_id = ? ORDER BY revision",
                (str(agent_id),),
            )

        return tuple(AgentChange.model_validate_json(_document(row)) for row in rows)


class SQLiteAgentRepository(SqlAgentRepository):
    """Keep agents in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


__all__ = [
    "AGENT_TABLES",
    "AgentRepository",
    "InMemoryAgentRepository",
    "SQLiteAgentRepository",
    "SqlAgentRepository",
]
