"""The looping job that keeps an agent working: `azathoth agent run` (ADR 0175).

It invokes the workflow the agent loops on, in production, for the agent,
one invocation after another, `--every` seconds apart, until the agent is
stopped or ended, or `--times` invocations have been made. While the agent
is paused it invokes nothing, and looks again each interval; an invocation
its pause stopped resumes when the agent does. A failed invocation doubles
the wait, up to an hour or the interval if that is longer, and one that
succeeds returns it to the interval. Each invocation is said in one line.
Asked with `--remote`, each is invoked on that remote.
"""

import sys
import time
from collections.abc import Callable
from typing import Final
from uuid import UUID

from pydantic import JsonValue

from azathoth import api
from azathoth.agents import AgentStatus
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.service import provider_instance

DEFAULT_EVERY_SECONDS: Final = 60.0
"""How long the loop waits between invocations unless told otherwise."""

MAX_BACKOFF_SECONDS: Final = 3600.0
"""The longest a run of failures makes the loop wait, unless the interval is longer."""

sleep: Callable[[float], None] = time.sleep
"""How the loop waits; tests replace it."""


def backoff(
    every: float,
    failures: int,
) -> float:
    """Return how long to wait after `failures` failed invocations in a row."""

    if failures == 0:
        return every

    return min(every * 2.0**failures, max(every, MAX_BACKOFF_SECONDS))


def _said(
    number: int,
    agent_id: UUID,
    outcome: api.InvocationOutcome,
) -> str:
    """Return the line an invocation of the loop is said in."""

    line = f"Run {number} of agent {agent_id}: {outcome.status}, invocation {outcome.invocation_id}"

    if outcome.error is not None:
        return f"{line}: {outcome.error.message}"

    return f"{line}."


def agent_run(
    agent_id: UUID,
    every: float = DEFAULT_EVERY_SECONDS,
    times: int | None = None,
    run_input: JsonValue = None,
) -> int:
    """Invoke the agent's loop workflow for it, again and again; return the exit code.

    It is 0 once the agent is stopped or ended, or after `times` invocations
    when the last succeeded, and 1 when the agent cannot be read, names no
    loop workflow, or the last of `times` invocations did not succeed or
    could not be made. An invocation that could not be made counts as one.
    """

    instance = provider_instance(CliRuntimeConfiguration.from_environment())
    made = 0
    failures = 0
    waiting = False

    while times is None or made < times:
        try:
            agent = instance.agents.get(agent_id)
        except api.ApiError as exc:
            print(str(exc), file=sys.stderr)

            return 1

        if agent.status in (AgentStatus.STOPPED, AgentStatus.ENDED):
            print(f"Agent {agent_id} is {agent.status.value}, so its loop ends.")

            return 0

        if agent.loop_workflow_id is None:
            print(
                f"Agent {agent_id} names no workflow to loop on; name one with "
                f"`azathoth agent loop {agent_id} --workflow <WORKFLOW_ID>`.",
                file=sys.stderr,
            )

            return 1

        if agent.status is AgentStatus.PAUSED:
            if not waiting:
                print(f"Agent {agent_id} is paused; its loop waits until it is resumed.")
                waiting = True

            sleep(every)

            continue

        waiting = False

        try:
            outcome = instance.runs.invoke(
                agent.loop_workflow_id, input=run_input, agent_id=agent_id
            )
        except api.ConflictError as exc:
            # The agent was paused, stopped or ended as the invocation ran or
            # began: the next look says which.
            print(str(exc), file=sys.stderr)
            sleep(every)

            continue
        except api.ApiError as exc:
            made += 1
            failures += 1
            print(f"Run {made} of agent {agent_id} could not be invoked: {exc}", file=sys.stderr)

            if times is not None and made >= times:
                return 1

            sleep(backoff(every, failures))

            continue

        made += 1
        print(_said(made, agent_id, outcome))
        failures = 0 if outcome.status == "succeeded" else failures + 1

        if times is not None and made >= times:
            return 0 if outcome.status == "succeeded" else 1

        sleep(backoff(every, failures))

    return 0


__all__ = [
    "DEFAULT_EVERY_SECONDS",
    "MAX_BACKOFF_SECONDS",
    "agent_run",
    "backoff",
]
