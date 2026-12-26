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

An agent may name the workflow it loops on, which `azathoth agent run`
invokes for it again and again; `set_loop` names or clears it, as a change
of its own. `launch` creates an agent and invokes its launch workflow in
production for it, and stops the agent when that does not succeed
(ADR 0175).

An agent's runs read another agent's slice only by a grant, which
`grant` gives and `revoke` revokes, each kept; `grants` names those that
stand (ADR 0175).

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
from typing import Final, Protocol, TypeVar
from uuid import UUID

from pydantic import JsonValue, ValidationError

from azathoth.agents import (
    MAX_REASON_LENGTH,
    Agent,
    AgentChangeKind,
    AgentChangeRefusedError,
    AgentEndedError,
    AgentGrant,
    AgentGrantError,
    AgentGrantKind,
    AgentNotFoundError,
    AgentStatus,
)
from azathoth.api.authorship import AuthorAccess
from azathoth.api.browsing import RepositoriesAccess
from azathoth.api.errors import ApiError, ConflictError, InvalidArgumentError, NotFoundError
from azathoth.api.models import (
    AgentGrants,
    AgentHistory,
    AgentLaunch,
    AgentList,
    InvocationOutcome,
    PausedRun,
    PausedRuns,
)
from azathoth.context import lineage_of
from azathoth.mutable_context import ContextWriter, agent_slice
from azathoth.persistence.repositories import Repositories
from azathoth.workflows import JournalRunPaused, JournalRunStarted, RunJournalEntry

T = TypeVar("T")

LAUNCH_FAILED_PREFIX: Final = "Its launch workflow did not succeed: "
"""What the reason an agent whose launch did not succeed was stopped begins with."""


class LaunchInvoker(Protocol):
    """Invoke a workflow's production state for an agent, as `runs.invoke` does."""

    def __call__(
        self,
        workflow_id: UUID,
        *,
        input: JsonValue,
        agent_id: UUID | None = None,
    ) -> InvocationOutcome:
        """Invoke the workflow for the agent, and return how it ended."""

        ...


class Agents:
    """Create, read and change an instance's agents (ADR 0174)."""

    def __init__(
        self,
        repositories: RepositoriesAccess,
        author: AuthorAccess,
        invoke: LaunchInvoker | None = None,
    ) -> None:
        """Keep agents in the database `repositories` opens, changed by `author`.

        `invoke` invokes a launch workflow; without it, nothing is launched.
        """

        self._repositories = repositories
        self._author = author
        self._invoke = invoke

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

    def grants(
        self,
        agent_id: UUID,
    ) -> AgentGrants:
        """Return the grants that stand of an agent: whose slices it reads, and who reads its.

        It is the `read_agents` action (ADR 0175).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: No agent has the ID.
        """

        self.get(agent_id)
        standing = self._repositories().agents.grants()

        return AgentGrants(
            agent_id=agent_id,
            reads=tuple(grant for grant in standing if grant.reader_id == agent_id),
            read_by=tuple(grant for grant in standing if grant.agent_id == agent_id),
        )

    def grant(
        self,
        reader_id: UUID,
        agent_id: UUID,
        *,
        reason: str | None = None,
    ) -> AgentGrant:
        """Let the reader's runs read the agent's slice, as `azathoth agent grant` does.

        The grant lets them read it, never write it, and what they read is
        filtered by the compartments their callers may see. Neither agent
        may have been ended. It is the `manage_agents` action, audited as
        `agent_granted` (ADR 0175).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: Either agent does not exist.
            ConflictError: Either was ended, or the grant stands already.
            InvalidArgumentError: The reader is the agent read, or the
                reason is refused.
            InvalidAuthorError: Who is granting it could not be told.
        """

        return self._granted(reader_id, agent_id, AgentGrantKind.GRANTED, reason)

    def revoke(
        self,
        reader_id: UUID,
        agent_id: UUID,
        *,
        reason: str | None = None,
    ) -> AgentGrant:
        """Revoke a grant that let the reader's runs read the agent's slice, as `agent revoke` does.

        A run reads by a grant only while it stands: the next read after it
        is revoked is refused. It is the `manage_agents` action, audited as
        `agent_revoked` (ADR 0175).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: Either agent does not exist.
            ConflictError: No such grant stands.
            InvalidArgumentError: The reader is the agent read, or the
                reason is refused.
            InvalidAuthorError: Who is revoking it could not be told.
        """

        return self._granted(reader_id, agent_id, AgentGrantKind.REVOKED, reason)

    def _granted(
        self,
        reader_id: UUID,
        agent_id: UUID,
        kind: AgentGrantKind,
        reason: str | None,
    ) -> AgentGrant:
        """Give or revoke one grant, as the author the instance records."""

        writer = ContextWriter.of_author(self._author())
        agents = self._repositories().agents

        try:
            return _refusing(
                lambda: agents.grant(
                    reader_id,
                    agent_id,
                    kind,
                    changed_by=writer,
                    changed_at=datetime.now(UTC),
                    reason=reason,
                )
            )
        except AgentNotFoundError as exc:
            raise NotFoundError(str(exc)) from exc
        except (AgentEndedError, AgentGrantError) as exc:
            raise ConflictError(str(exc)) from exc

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
        loop_workflow_id: UUID | None = None,
    ) -> Agent:
        """Create an active agent, as `azathoth agent create` does, and return it.

        It is given a new ID unless `agent_id` names one no agent has, and
        loops on `loop_workflow_id` when given (ADR 0175). It is the
        `manage_agents` action, audited as `agent_created` (ADR 0174).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The name is refused.
            InvalidAuthorError: Who is creating it could not be told.
            ConflictError: An agent has the ID given.
            NotFoundError: The loop workflow is not configured.
        """

        writer = ContextWriter.of_author(self._author())
        repositories = self._repositories()
        agents = repositories.agents

        if agent_id is not None and agents.agent(agent_id) is not None:
            raise ConflictError(f"An agent has ID {agent_id} already.")

        if loop_workflow_id is not None:
            _configured(repositories, loop_workflow_id)

        return _refusing(
            lambda: agents.create(
                name,
                created_by=writer,
                created_at=datetime.now(UTC),
                agent_id=agent_id,
                loop_workflow_id=loop_workflow_id,
            )
        )

    def launch(
        self,
        name: str,
        *,
        workflow_id: UUID,
        input: JsonValue = None,
        loop_workflow_id: UUID | None = None,
        agent_id: UUID | None = None,
    ) -> AgentLaunch:
        """Create an agent and invoke its launch workflow for it, as `azathoth agent launch` does.

        The agent is created active, looping on `loop_workflow_id` when
        given, and `workflow_id`'s production state is invoked for it with
        `input`, as `runs.invoke` invokes it. When the invocation does not
        succeed, the agent is stopped, the reason saying why, and is
        returned stopped. It is the `manage_agents` and `invoke` actions,
        audited as `agent_launched` (ADR 0175).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The name is refused.
            InvalidAuthorError: Who is launching it could not be told.
            ConflictError: An agent has the ID given, or this instance
                cannot invoke workflows.
            NotFoundError: The launch or loop workflow is not configured.
        """

        if self._invoke is None:
            raise ConflictError("This instance cannot invoke a launch workflow.")

        _configured(self._repositories(), workflow_id)
        agent = self.create(name, agent_id=agent_id, loop_workflow_id=loop_workflow_id)

        try:
            outcome = self._invoke(workflow_id, input=input, agent_id=agent.id)
        except ApiError as exc:
            self._change(agent.id, AgentChangeKind.STOPPED, _launch_reason(str(exc)))

            raise

        if outcome.status != "succeeded":
            why = outcome.error.message if outcome.error is not None else outcome.status
            self._change(agent.id, AgentChangeKind.STOPPED, _launch_reason(why))

        return AgentLaunch(agent=self.get(agent.id), outcome=outcome)

    def set_loop(
        self,
        agent_id: UUID,
        workflow_id: UUID | None,
        *,
        reason: str | None = None,
    ) -> Agent:
        """Name the workflow an agent loops on, or clear it given None, as `agent loop` does.

        It is a change of its own, `looped`, made in any status but ended,
        which leaves the status as it was. It is the `manage_agents` action,
        audited as `agent_looped` (ADR 0175).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: No agent has the ID, or the workflow is not
                configured.
            ConflictError: The agent was ended.
            InvalidArgumentError: The reason is refused.
            InvalidAuthorError: Who is changing it could not be told.
        """

        if workflow_id is not None:
            _configured(self._repositories(), workflow_id)

        return self._change(agent_id, AgentChangeKind.LOOPED, reason, loop_workflow_id=workflow_id)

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
        loop_workflow_id: UUID | None = None,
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
                    loop_workflow_id=loop_workflow_id,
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


def _configured(
    repositories: Repositories,
    workflow_id: UUID,
) -> None:
    """Require a configured workflow.

    Raises:
        NotFoundError: It is not configured.
    """

    if repositories.workflows.get(workflow_id) is None:
        raise NotFoundError(f"Workflow {workflow_id} is not configured.")


def _launch_reason(
    why: str,
) -> str:
    """Return the reason an agent whose launch did not succeed is stopped with, cut to fit."""

    reason = f"{LAUNCH_FAILED_PREFIX}{why}"

    return reason if len(reason) <= MAX_REASON_LENGTH else reason[: MAX_REASON_LENGTH - 1] + "…"


def _refusing(
    change: Callable[[], T],
) -> T:
    """Make a change, refusing what the agents refuse as an invalid argument.

    Raises:
        InvalidArgumentError: The agents refused the change's name or reason.
    """

    try:
        return change()
    except (AgentNotFoundError, AgentEndedError, AgentChangeRefusedError, AgentGrantError):
        raise
    except ValidationError as exc:
        first = exc.errors()[0]

        raise InvalidArgumentError(
            str(first["msg"]).splitlines()[0].removeprefix("Value error, ")
        ) from exc
    except ValueError as exc:
        raise InvalidArgumentError(str(exc)) from exc


__all__ = [
    "LAUNCH_FAILED_PREFIX",
    "Agents",
    "LaunchInvoker",
]
