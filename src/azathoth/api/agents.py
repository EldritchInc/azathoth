"""Managing an instance's agents, through the service API (ADR 0174).

An agent is created active, and can be paused and resumed, stopped and
resumed, and ended for ever. Reading agents is `read_agents`; creating and
changing one is `manage_agents`, one of the actions of high privilege, and
each change is audited as what it did. Every change is kept with the author
the instance records, when, and the reason given.

Ending an agent unsets every value of its slice of the mutable context,
each unset kept as a write by whoever ended it, so the slice's history
stays; an ended agent's slice is never written again. `azathoth agent`
asks these, here or on a remote.

A run checks its agent before each step. Pausing an agent stops its runs
there, unfinished, children and all, the pause climbing to each root;
`paused_runs` names the roots, and each is resumed, by
`runs.resume` or `invocations.resume`, as `azathoth agent resume`, `stop`
and `end` resume them once the agent is no longer paused: a run of an
active agent carries on, and one of a stopped or ended agent halts.
"""

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TypeVar
from uuid import UUID

from pydantic import ValidationError

from azathoth.agents import (
    MAX_REASON_LENGTH,
    Agent,
    AgentChangeKind,
    AgentChangeRefusedError,
    AgentEndedError,
    AgentNotFoundError,
    AgentStatus,
)
from azathoth.api.authorship import AuthorAccess
from azathoth.api.browsing import RepositoriesAccess
from azathoth.api.errors import ConflictError, InvalidArgumentError, NotFoundError
from azathoth.api.models import AgentHistory, AgentList, PausedRun, PausedRuns
from azathoth.context import lineage_of
from azathoth.mutable_context import ContextWriter, agent_slice
from azathoth.workflows import JournalRunPaused, JournalRunStarted, RunJournalEntry

T = TypeVar("T")


class Agents:
    """Create, read and change an instance's agents (ADR 0174)."""

    def __init__(
        self,
        repositories: RepositoriesAccess,
        author: AuthorAccess,
    ) -> None:
        """Keep agents in the database `repositories` opens, changed by `author`."""

        self._repositories = repositories
        self._author = author

    def list(
        self,
        *,
        ended: bool = False,
    ) -> AgentList:
        """Return the agents, oldest first, as `azathoth agent list` prints them.

        Ended agents are listed only when `ended` asks for them. It is the
        `read_agents` action (ADR 0174).

        Raises:
            InstanceClosedError: The instance was closed.
        """

        return AgentList(agents=self._repositories().agents.agents(ended=ended))

    def get(
        self,
        agent_id: UUID,
    ) -> Agent:
        """Return an agent as it stands, ended or not, as `azathoth agent show` prints it.

        It is the `read_agents` action (ADR 0174).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: No agent has the ID.
        """

        agent = self._repositories().agents.agent(agent_id)

        if agent is None:
            raise NotFoundError(f"No agent has ID {agent_id}.")

        return agent

    def history(
        self,
        agent_id: UUID,
    ) -> AgentHistory:
        """Return every change made to an agent, oldest first, as `azathoth agent history` does.

        It is the `read_agents` action (ADR 0174).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: No agent has the ID.
        """

        agent = self.get(agent_id)

        return AgentHistory(agent=agent, changes=self._repositories().agents.changes(agent_id))

    def paused_runs(
        self,
        agent_id: UUID,
    ) -> PausedRuns:
        """Return the root runs the agent's pause stopped and nothing has resumed, oldest first.

        Each names the command that resumes it, and how many of its
        children are paused with it, which resume with it (ADR 0175). It is
        the `read_agents` action (ADR 0174).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: No agent has the ID.
        """

        self.get(agent_id)
        journal = self._repositories().run_journal
        roots: list[tuple[UUID, tuple[RunJournalEntry, ...], JournalRunPaused]] = []
        children: Counter[UUID] = Counter()

        for run_id in journal.paused_runs(agent_id):
            entries = journal.entries(run_id)
            started = entries[0].event
            paused = entries[-1].event

            if not isinstance(paused, JournalRunPaused) or not isinstance(
                started, JournalRunStarted
            ):
                continue

            lineage = lineage_of(started.initial_context)

            if lineage is None:
                roots.append((run_id, entries, paused))
            else:
                children[lineage.root.run_id] += 1

        runs: list[PausedRun] = []

        for run_id, entries, paused in roots:
            invocation_id = entries[0].invocation_id
            runs.append(
                PausedRun(
                    run_id=run_id,
                    workflow_id=entries[0].workflow_id,
                    invocation_id=invocation_id,
                    paused_at=paused.paused_at,
                    paused_children=children[run_id],
                    command=(
                        f"azathoth run resume {run_id}"
                        if invocation_id is None
                        else f"azathoth invocation resume {invocation_id}"
                    ),
                )
            )

        return PausedRuns(agent_id=agent_id, runs=tuple(runs))

    def create(
        self,
        name: str,
        *,
        agent_id: UUID | None = None,
    ) -> Agent:
        """Create an active agent, as `azathoth agent create` does, and return it.

        It is given a new ID unless `agent_id` names one no agent has. It is
        the `manage_agents` action, audited as `agent_created` (ADR 0174).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The name is refused.
            InvalidAuthorError: Who is creating it could not be told.
            ConflictError: An agent has the ID given.
        """

        writer = ContextWriter.of_author(self._author())
        agents = self._repositories().agents

        if agent_id is not None and agents.agent(agent_id) is not None:
            raise ConflictError(f"An agent has ID {agent_id} already.")

        return _refusing(
            lambda: agents.create(
                name, created_by=writer, created_at=datetime.now(UTC), agent_id=agent_id
            )
        )

    def pause(
        self,
        agent_id: UUID,
        *,
        reason: str | None = None,
    ) -> Agent:
        """Pause an active agent, as `azathoth agent pause` does, and return it.

        It is the `manage_agents` action, audited as `agent_paused` (ADR 0174).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: No agent has the ID.
            ConflictError: The agent is not active.
            InvalidArgumentError: The reason is refused.
            InvalidAuthorError: Who is pausing it could not be told.
        """

        return self._change(agent_id, AgentChangeKind.PAUSED, reason)

    def resume(
        self,
        agent_id: UUID,
        *,
        reason: str | None = None,
    ) -> Agent:
        """Resume a paused or stopped agent, as `azathoth agent resume` does, and return it.

        It is the `manage_agents` action, audited as `agent_resumed` (ADR 0174).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: No agent has the ID.
            ConflictError: The agent is neither paused nor stopped.
            InvalidArgumentError: The reason is refused.
            InvalidAuthorError: Who is resuming it could not be told.
        """

        return self._change(agent_id, AgentChangeKind.RESUMED, reason)

    def stop(
        self,
        agent_id: UUID,
        *,
        reason: str | None = None,
    ) -> Agent:
        """Stop an active or paused agent, as `azathoth agent stop` does, and return it.

        It is the `manage_agents` action, audited as `agent_stopped` (ADR 0174).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: No agent has the ID.
            ConflictError: The agent is stopped or ended.
            InvalidArgumentError: The reason is refused.
            InvalidAuthorError: Who is stopping it could not be told.
        """

        return self._change(agent_id, AgentChangeKind.STOPPED, reason)

    def end(
        self,
        agent_id: UUID,
        *,
        reason: str | None = None,
    ) -> Agent:
        """End an agent for ever, as `azathoth agent end` does, and return its tombstone.

        Every value of its slice of the mutable context is unset first, each
        unset kept as a write by whoever ended it, so the slice's history
        stays. It is the `manage_agents` action, audited as `agent_ended`
        (ADR 0174).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: No agent has the ID.
            ConflictError: The agent was ended already.
            InvalidArgumentError: The reason is refused.
            InvalidAuthorError: Who is ending it could not be told.
        """

        writer = ContextWriter.of_author(self._author())
        repositories = self._repositories()

        if self.get(agent_id).status is AgentStatus.ENDED:
            raise ConflictError(str(AgentEndedError(agent_id)))

        _checked_reason(reason)
        context = repositories.context
        slice_id = agent_slice(agent_id)

        for value in context.values(slice_id):
            context.unset_value(
                slice_id, value.key, written_by=writer, written_at=datetime.now(UTC)
            )

        return self._change(agent_id, AgentChangeKind.ENDED, reason, writer=writer)

    def _change(
        self,
        agent_id: UUID,
        kind: AgentChangeKind,
        reason: str | None,
        *,
        writer: ContextWriter | None = None,
    ) -> Agent:
        """Make one change to an agent, as the author the instance records."""

        changed_by = writer if writer is not None else ContextWriter.of_author(self._author())
        agents = self._repositories().agents

        try:
            return _refusing(
                lambda: agents.change(
                    agent_id,
                    kind,
                    changed_by=changed_by,
                    changed_at=datetime.now(UTC),
                    reason=reason,
                )
            )
        except AgentNotFoundError as exc:
            raise NotFoundError(str(exc)) from exc
        except (AgentEndedError, AgentChangeRefusedError) as exc:
            raise ConflictError(str(exc)) from exc


def _checked_reason(
    reason: str | None,
) -> None:
    """Refuse a reason that is empty or longer than an agent's change keeps.

    Raises:
        InvalidArgumentError: It is refused.
    """

    if reason is not None and not 1 <= len(reason) <= MAX_REASON_LENGTH:
        raise InvalidArgumentError(
            f"A reason is 1 to {MAX_REASON_LENGTH} characters; got {len(reason)}."
        )


def _refusing(
    change: Callable[[], T],
) -> T:
    """Make a change, refusing what the agents refuse as an invalid argument.

    Raises:
        InvalidArgumentError: The agents refused the change's name or reason.
    """

    try:
        return change()
    except (AgentNotFoundError, AgentEndedError, AgentChangeRefusedError):
        raise
    except ValidationError as exc:
        first = exc.errors()[0]

        raise InvalidArgumentError(
            str(first["msg"]).splitlines()[0].removeprefix("Value error, ")
        ) from exc
    except ValueError as exc:
        raise InvalidArgumentError(str(exc)) from exc


__all__ = [
    "Agents",
]
