"""Where agents are kept: each agent as it stands, and every change ever made to one (ADR 0174).

An agent is kept as its latest change left it. Every change, its creation
included, is also kept, in the order made, and none is ever changed or
removed, so an agent's life can always be read back, an ended one's too.
So is every grant that lets one agent's runs read another's slice, and
every revocation of one (ADR 0175).
"""

import threading
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final, Protocol
from uuid import UUID, uuid4

from azathoth.agents.grants import AgentGrant, AgentGrantKind, next_grant, stands
from azathoth.agents.shapes import (
    Agent,
    AgentChange,
    AgentChangeKind,
    AgentEndedError,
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
    Table(
        name="agent_grants",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                agent_grants (
                    reader_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    changed_at TEXT NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (reader_id, agent_id, revision)
                )
            """,
        ),
    ),
)
"""The agents' tables, first declared in schema version 11, so nothing is backfilled.

`agents` holds each agent as its latest change left it, replaced by every
change. `agent_changes` holds every change to every agent, under the
revision it raised the agent to, never changed or removed.
`agent_grants` holds every grant and revocation between two agents, under
the revision it raised their grant to, never changed or removed (ADR 0175).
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

    def grant(
        self,
        reader_id: UUID,
        agent_id: UUID,
        kind: AgentGrantKind,
        *,
        changed_by: ContextWriter,
        changed_at: datetime,
        reason: str | None = None,
    ) -> AgentGrant:
        """Give or revoke a grant that lets the reader's runs read the agent's slice; keep it.

        Raises:
            AgentNotFoundError: Either agent does not exist.
            AgentEndedError: A grant is given for an agent that was ended.
            AgentGrantError: The grant is given and stands, or revoked and
                does not.
            ValueError: The reader is the agent read, or the reason is refused.
        """

        ...

    def grant_history(
        self,
        reader_id: UUID,
        agent_id: UUID,
    ) -> tuple[AgentGrant, ...]:
        """Return every change to the grant between two agents, oldest first."""

        ...

    def may_read(
        self,
        reader_id: UUID,
        agent_id: UUID,
    ) -> bool:
        """Return whether a grant that lets the reader's runs read the agent's slice stands."""

        ...

    def grants(
        self,
    ) -> tuple[AgentGrant, ...]:
        """Return the last change of every grant that stands, oldest first."""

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


def _granting(
    agents: dict[UUID, Agent | None],
    kind: AgentGrantKind,
) -> None:
    """Require that both agents of a grant exist, and that neither was ended to give one.

    Raises:
        AgentNotFoundError: Either does not exist.
        AgentEndedError: A grant is given for an agent that was ended.
    """

    for agent_id, agent in agents.items():
        if agent is None:
            raise AgentNotFoundError(agent_id)

        if kind is AgentGrantKind.GRANTED and agent.ending is not None:
            raise AgentEndedError(agent_id)


def _standing(
    histories: Sequence[tuple[AgentGrant, ...]],
) -> tuple[AgentGrant, ...]:
    """Return the last change of every grant that stands, oldest first."""

    return tuple(
        sorted(
            (history[-1] for history in histories if stands(history)),
            key=lambda grant: (grant.changed_at, str(grant.reader_id), str(grant.agent_id)),
        )
    )


class InMemoryAgentRepository:
    """Keep agents in memory, for tests and short-lived instances."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._agents: dict[UUID, Agent] = {}
        self._changes: dict[UUID, list[AgentChange]] = {}
        self._grants: dict[tuple[UUID, UUID], list[AgentGrant]] = {}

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

    def grant(
        self,
        reader_id: UUID,
        agent_id: UUID,
        kind: AgentGrantKind,
        *,
        changed_by: ContextWriter,
        changed_at: datetime,
        reason: str | None = None,
    ) -> AgentGrant:
        """Give or revoke a grant that lets the reader's runs read the agent's slice; keep it."""

        with self._lock:
            _granting(
                {reader_id: self._agents.get(reader_id), agent_id: self._agents.get(agent_id)},
                kind,
            )
            history = self._grants.setdefault((reader_id, agent_id), [])
            change = next_grant(
                tuple(history),
                reader_id=reader_id,
                agent_id=agent_id,
                kind=kind,
                changed_by=changed_by,
                changed_at=changed_at,
                reason=reason,
            )
            history.append(change)

        return change

    def grant_history(
        self,
        reader_id: UUID,
        agent_id: UUID,
    ) -> tuple[AgentGrant, ...]:
        """Return every change to the grant between two agents, oldest first."""

        with self._lock:
            return tuple(self._grants.get((reader_id, agent_id), ()))

    def may_read(
        self,
        reader_id: UUID,
        agent_id: UUID,
    ) -> bool:
        """Return whether a grant that lets the reader's runs read the agent's slice stands."""

        return stands(self.grant_history(reader_id, agent_id))

    def grants(
        self,
    ) -> tuple[AgentGrant, ...]:
        """Return the last change of every grant that stands, oldest first."""

        with self._lock:
            return _standing([tuple(history) for history in self._grants.values()])


def _document(
    row: Row,
) -> str:
    """Return the document a row holds."""

    return require_text(row[0], "An agent's document was not text.")


def _grant_rows(
    session: Session,
    reader_id: UUID,
    agent_id: UUID,
) -> tuple[AgentGrant, ...]:
    """Return every change to the grant between two agents, oldest first."""

    rows = session.fetchall(
        "SELECT document FROM agent_grants WHERE reader_id = ? AND agent_id = ? ORDER BY revision",
        (str(reader_id), str(agent_id)),
    )

    return tuple(AgentGrant.model_validate_json(_document(row)) for row in rows)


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

    def grant(
        self,
        reader_id: UUID,
        agent_id: UUID,
        kind: AgentGrantKind,
        *,
        changed_by: ContextWriter,
        changed_at: datetime,
        reason: str | None = None,
    ) -> AgentGrant:
        """Give or revoke a grant that lets the reader's runs read the agent's slice; keep it."""

        with self._database.transaction(lock="agents") as session:
            found: dict[UUID, Agent | None] = {}

            for named in (reader_id, agent_id):
                row = session.fetchone(
                    "SELECT document FROM agents WHERE agent_id = ?", (str(named),)
                )
                found[named] = None if row is None else Agent.model_validate_json(_document(row))

            _granting(found, kind)
            change = next_grant(
                _grant_rows(session, reader_id, agent_id),
                reader_id=reader_id,
                agent_id=agent_id,
                kind=kind,
                changed_by=changed_by,
                changed_at=changed_at,
                reason=reason,
            )
            session.execute(
                """
                INSERT INTO agent_grants (reader_id, agent_id, revision, kind, changed_at, document)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(reader_id),
                    str(agent_id),
                    change.revision,
                    change.kind.value,
                    change.changed_at.isoformat(),
                    change.model_dump_json(),
                ),
            )

        return change

    def grant_history(
        self,
        reader_id: UUID,
        agent_id: UUID,
    ) -> tuple[AgentGrant, ...]:
        """Return every change to the grant between two agents, oldest first."""

        with self._database.transaction(read_only=True) as session:
            return _grant_rows(session, reader_id, agent_id)

    def may_read(
        self,
        reader_id: UUID,
        agent_id: UUID,
    ) -> bool:
        """Return whether a grant that lets the reader's runs read the agent's slice stands."""

        return stands(self.grant_history(reader_id, agent_id))

    def grants(
        self,
    ) -> tuple[AgentGrant, ...]:
        """Return the last change of every grant that stands, oldest first."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                "SELECT document FROM agent_grants ORDER BY reader_id, agent_id, revision"
            )

        histories: dict[tuple[UUID, UUID], list[AgentGrant]] = {}

        for row in rows:
            change = AgentGrant.model_validate_json(_document(row))
            histories.setdefault((change.reader_id, change.agent_id), []).append(change)

        return _standing([tuple(history) for history in histories.values()])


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
