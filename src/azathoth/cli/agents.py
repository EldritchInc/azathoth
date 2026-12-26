"""Create, read and change agents from the command line (ADR 0174).

`azathoth agent list`, `show` and `history` read the instance's agents;
`create` creates one; `pause`, `resume`, `stop` and `end` change one. Each
asks the service API's `agents`, here or on a remote.

`agent launch` creates an agent and invokes its launch workflow for it,
and `agent loop` names the workflow it loops on (ADR 0175).

Once a change leaves the agent no longer paused, every run its pause
stopped is resumed, as `run resume` or `invocation resume` resumes it: a
run of an active agent carries on, and one of a stopped or ended agent
halts before its next step.
"""

import sys
from collections.abc import Callable
from typing import TypeVar
from uuid import UUID

from pydantic import BaseModel, JsonValue

from azathoth import api
from azathoth.agents import Agent, AgentChange, AgentChangeKind, AgentGrant
from azathoth.api.agents import LAUNCH_FAILED_PREFIX
from azathoth.cli.agent_loop import agent_run
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.context import writer_phrase
from azathoth.cli.dispatching.agents import AgentHandlers
from azathoth.cli.output_format import WorkflowOutputFormat
from azathoth.cli.parsing.agents import (
    AGENT_END_ACTION,
    AGENT_GRANT_ACTION,
    AGENT_PAUSE_ACTION,
    AGENT_RESUME_ACTION,
    AGENT_STOP_ACTION,
)
from azathoth.cli.resumption import resume_invocation, resume_run
from azathoth.cli.service import provider_instance, service_instance

T = TypeVar("T")

_CHANGED: dict[str, str] = {
    AGENT_PAUSE_ACTION: "Paused",
    AGENT_RESUME_ACTION: "Resumed",
    AGENT_STOP_ACTION: "Stopped",
    AGENT_END_ACTION: "Ended",
}
"""How each change command says what it did."""


def _asked(
    ask: Callable[[api.Agents], T],
) -> T | None:
    """Ask the agents, here or on a remote; print why it refused and return None when it did."""

    try:
        return ask(service_instance(CliRuntimeConfiguration.from_environment()).agents)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return None


def _because(
    reason: str | None,
) -> str:
    """Return the reason given for a change, as a line ends with it."""

    return "" if reason is None else f": {reason}"


def render_agent(
    agent: Agent,
) -> str:
    """Return one agent, as `azathoth agent show` prints it."""

    lines = [
        f"Agent {agent.id}: {agent.name}",
        f"Status: {agent.status.value}",
        f"Revision: {agent.revision}",
        *([] if agent.loop_workflow_id is None else [f"Loop Workflow: {agent.loop_workflow_id}"]),
        f"Created: {agent.created_at.isoformat()} {writer_phrase(agent.created_by)}",
        f"Changed: {agent.changed_at.isoformat()}",
    ]

    if agent.ending is not None:
        lines.append(
            f"Ended: {agent.ending.ended_at.isoformat()} "
            f"{writer_phrase(agent.ending.ended_by)}{_because(agent.ending.reason)}"
        )

    return "\n".join(lines)


def render_agents(
    listed: api.AgentList,
) -> str:
    """Return the agents, as `azathoth agent list` prints them."""

    if not listed.agents:
        return "Agents: none"

    return "\n".join(
        [
            "Agents:",
            *(f"  {agent.id}  {agent.status.value}  {agent.name}" for agent in listed.agents),
        ]
    )


def render_change(
    change: AgentChange,
) -> str:
    """Return one change, as `azathoth agent history` prints it.

    A change that names a loop workflow says which, and one that clears it
    says so (ADR 0175).
    """

    looped = (
        f" on {change.loop_workflow_id}"
        if change.loop_workflow_id is not None
        else " on nothing"
        if change.kind is AgentChangeKind.LOOPED
        else ""
    )

    return (
        f"{change.revision} {change.kind.value}{looped}  ({writer_phrase(change.changed_by)}, "
        f"{change.changed_at.isoformat()}){_because(change.reason)}"
    )


def render_history(
    history: api.AgentHistory,
) -> str:
    """Return every change made to an agent, as `azathoth agent history` prints them."""

    agent = history.agent

    return "\n".join(
        [
            f"History of agent {agent.id}, revision {agent.revision}:",
            *(f"  {render_change(change)}" for change in history.changes),
        ]
    )


def _printed(
    value: BaseModel,
    output: str,
    render: Callable[[T], str],
    shown: T,
) -> int:
    """Print a reading as JSON or as lines, and return the exit code."""

    print(value.model_dump_json(indent=2) if output == "json" else render(shown))

    return 0


def agent_list(
    ended: bool,
    output: str,
) -> int:
    """Print the agents, oldest first."""

    listed = _asked(lambda agents: agents.list(ended=ended))

    if listed is None:
        return 1

    return _printed(listed, output, render_agents, listed)


def agent_show(
    agent_id: UUID,
    output: str,
) -> int:
    """Print one agent."""

    agent = _asked(lambda agents: agents.get(agent_id))

    if agent is None:
        return 1

    return _printed(agent, output, render_agent, agent)


def agent_history(
    agent_id: UUID,
    output: str,
) -> int:
    """Print every change made to one agent."""

    history = _asked(lambda agents: agents.history(agent_id))

    if history is None:
        return 1

    return _printed(history, output, render_history, history)


def agent_create(
    name: str,
    agent_id: UUID | None,
    loop_workflow_id: UUID | None = None,
) -> int:
    """Create an agent, and say so."""

    agent = _asked(
        lambda agents: agents.create(name, agent_id=agent_id, loop_workflow_id=loop_workflow_id)
    )

    if agent is None:
        return 1

    print(f"Created agent {agent.id}: {agent.name}.")

    return 0


def agent_launch(
    name: str,
    workflow_id: UUID,
    launch_input: JsonValue,
    loop_workflow_id: UUID | None,
    agent_id: UUID | None,
) -> int:
    """Launch an agent, say so and how its launch went; 1 when the launch did not succeed."""

    try:
        launched = provider_instance(CliRuntimeConfiguration.from_environment()).agents.launch(
            name,
            workflow_id=workflow_id,
            input=launch_input,
            loop_workflow_id=loop_workflow_id,
            agent_id=agent_id,
        )
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    agent, outcome = launched.agent, launched.outcome
    print(f"Launched agent {agent.id}: {agent.name}.")

    if outcome.status == "succeeded":
        print(f"Its launch workflow succeeded: invocation {outcome.invocation_id}.")

        return 0

    why = outcome.error.message if outcome.error is not None else outcome.status
    print(
        f"{LAUNCH_FAILED_PREFIX}{why} Agent {agent.id} is {agent.status.value}.",
        file=sys.stderr,
    )

    return 1


def agent_loop(
    agent_id: UUID,
    workflow_id: UUID | None,
    reason: str | None,
) -> int:
    """Name the workflow an agent loops on, or clear it, and say so."""

    agent = _asked(lambda agents: agents.set_loop(agent_id, workflow_id, reason=reason))

    if agent is None:
        return 1

    if workflow_id is None:
        print(f"Cleared the loop workflow of agent {agent.id} at revision {agent.revision}.")
    else:
        print(f"Agent {agent.id} loops on workflow {workflow_id} from revision {agent.revision}.")

    return 0


def render_grants(
    grants: api.AgentGrants,
) -> str:
    """Return an agent's grants, as `azathoth agent grants` prints them."""

    def listed(
        heading: str,
        held: tuple[AgentGrant, ...],
        other: Callable[[AgentGrant], UUID],
    ) -> list[str]:
        if not held:
            return [f"{heading}: none"]

        return [
            f"{heading}:",
            *(
                f"  {other(grant)}  (granted {writer_phrase(grant.changed_by)}, "
                f"{grant.changed_at.isoformat()}){_because(grant.reason)}"
                for grant in held
            ),
        ]

    return "\n".join(
        [
            f"Grants of agent {grants.agent_id}:",
            *listed("Reads", grants.reads, lambda grant: grant.agent_id),
            *listed("Read by", grants.read_by, lambda grant: grant.reader_id),
        ]
    )


def agent_grants(
    agent_id: UUID,
    output: str,
) -> int:
    """Print whose slices an agent's runs may read, and whose runs may read its."""

    grants = _asked(lambda agents: agents.grants(agent_id))

    if grants is None:
        return 1

    return _printed(grants, output, render_grants, grants)


def agent_grant(
    action: str,
    reader_id: UUID,
    agent_id: UUID,
    reason: str | None,
) -> int:
    """Give or revoke a grant, and say so."""

    granting = action == AGENT_GRANT_ACTION
    grant = _asked(
        lambda agents: (
            agents.grant(reader_id, agent_id, reason=reason)
            if granting
            else agents.revoke(reader_id, agent_id, reason=reason)
        )
    )

    if grant is None:
        return 1

    if granting:
        print(f"Agent {reader_id} may read the slice of agent {agent_id}.")
    else:
        print(f"Agent {reader_id} may no longer read the slice of agent {agent_id}.")

    return 0


def agent_change(
    action: str,
    agent_id: UUID,
    reason: str | None,
) -> int:
    """Pause, resume, stop or end an agent, and say so."""

    changes: dict[str, Callable[[api.Agents], Agent]] = {
        AGENT_PAUSE_ACTION: lambda agents: agents.pause(agent_id, reason=reason),
        AGENT_RESUME_ACTION: lambda agents: agents.resume(agent_id, reason=reason),
        AGENT_STOP_ACTION: lambda agents: agents.stop(agent_id, reason=reason),
        AGENT_END_ACTION: lambda agents: agents.end(agent_id, reason=reason),
    }
    agent = _asked(changes[action])

    if agent is None:
        return 1

    print(f"{_CHANGED[action]} agent {agent.id} at revision {agent.revision}.")

    if action == AGENT_PAUSE_ACTION:
        return 0

    return resume_paused_runs(agent.id)


def resume_paused_runs(
    agent_id: UUID,
) -> int:
    """Resume every run the agent's pause stopped, each reported as `run resume` reports it.

    Returns 1 when any of them could not be resumed or failed, else 0.
    """

    paused = _asked(lambda agents: agents.paused_runs(agent_id))

    if paused is None:
        return 1

    status = 0

    for run in paused.runs:
        print(f"Resuming run {run.run_id}, paused for agent {agent_id}.")

        resumed = (
            resume_run(run.run_id, output=WorkflowOutputFormat.TEXT)
            if run.invocation_id is None
            else resume_invocation(run.invocation_id, output=WorkflowOutputFormat.TEXT)
        )
        status = max(status, resumed)

    return status


AGENT_HANDLERS = AgentHandlers(
    list=agent_list,
    show=agent_show,
    history=agent_history,
    create=agent_create,
    change=agent_change,
    launch=agent_launch,
    loop=agent_loop,
    run=agent_run,
    grants=agent_grants,
    grant=agent_grant,
)
"""What each `azathoth agent` command runs."""


__all__ = [
    "AGENT_HANDLERS",
    "agent_change",
    "agent_create",
    "agent_grant",
    "agent_grants",
    "agent_history",
    "agent_launch",
    "agent_list",
    "agent_loop",
    "agent_show",
    "render_agent",
    "render_agents",
    "render_change",
    "render_grants",
    "render_history",
    "resume_paused_runs",
]
