"""What a run does when the agent its tree acts for is no longer active (ADRs 0174 and 0175).

A run checks its agent before each layer. An active agent's run carries on.
A paused agent's run, root or child, stops there, journaled as `run.paused`
and unfinished. A step whose child stopped so, or whose attempt failed
while the agent is paused, stops its own run too, its attempt unfinished,
so the pause climbs to the root without failing or retrying any step. The
root resumes from its journal once the agent is resumed, and each step it
executes again resumes the child it started, under its attempt's key.

A stopped or ended agent's run, root or child, halts before its next
layer, as a run halts on a failed step: the layer's first step fails with
`RunAgentStoppedError` or `RunAgentEndedError`, the layer's other steps
are skipped, and no later layer runs. A run whose agent cannot be found
halts as one whose agent was ended.
"""

from datetime import UTC, datetime
from typing import Final, Literal, TypeAlias
from uuid import UUID

from azathoth.agents import Agent, AgentStatus

AgentHaltCode: TypeAlias = Literal["agent_stopped", "agent_ended"]
"""The code of a run halted because its agent was stopped or ended."""

AGENT_HALT_CODES: Final[dict[str, AgentHaltCode]] = {
    "RunAgentStoppedError": "agent_stopped",
    "RunAgentEndedError": "agent_ended",
}
"""The code a halted run reports, by the error its agent halted it with."""


class RunAgentPausedError(RuntimeError):
    """Raised when a root run stops before a layer because its agent is paused.

    The run is unfinished, and its journal says it was paused for the agent.
    """

    def __init__(
        self,
        agent_id: UUID,
        run_id: UUID,
    ) -> None:
        super().__init__(
            f"Agent {agent_id} is paused, so run {run_id} stopped before its next step; "
            "resuming the agent resumes it."
        )
        self.agent_id = agent_id
        self.run_id = run_id


class RunAgentStoppedError(RuntimeError):
    """The error a run halts with when its agent was stopped."""


class RunAgentEndedError(RuntimeError):
    """The error a run halts with when its agent was ended, or cannot be found."""


def agent_halt(
    agent_id: UUID,
    agent: Agent | None,
) -> RuntimeError | None:
    """Return the error a run of an agent halts with before its next layer, or None.

    None means the run carries on: the agent is active, or paused, which
    stops the run instead of halting it.
    """

    if agent is None:
        return RunAgentEndedError(f"No agent has ID {agent_id}, so the run stopped here.")

    if agent.status is AgentStatus.STOPPED:
        return RunAgentStoppedError(f"Agent {agent_id} was stopped, so the run stopped here.")

    if agent.status is AgentStatus.ENDED:
        return RunAgentEndedError(f"Agent {agent_id} was ended, so the run stopped here.")

    return None


def paused_at() -> datetime:
    """Return when a run is paused: now, in UTC."""

    return datetime.now(UTC)


__all__ = [
    "AGENT_HALT_CODES",
    "AgentHaltCode",
    "RunAgentEndedError",
    "RunAgentStoppedError",
    "RunAgentPausedError",
    "agent_halt",
    "paused_at",
]
