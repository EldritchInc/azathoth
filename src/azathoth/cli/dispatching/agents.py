"""Agent command dispatch for the Azathoth CLI (ADR 0174)."""

from argparse import Namespace
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from azathoth.cli.parsing.agents import (
    AGENT_ACTION_ATTRIBUTE,
    AGENT_CHANGE_ACTIONS,
    AGENT_CLEAR_ATTRIBUTE,
    AGENT_CREATE_ACTION,
    AGENT_ENDED_ATTRIBUTE,
    AGENT_EVERY_ATTRIBUTE,
    AGENT_GRANT_ACTION,
    AGENT_GRANTS_ACTION,
    AGENT_HISTORY_ACTION,
    AGENT_ID_ATTRIBUTE,
    AGENT_INPUT_ATTRIBUTE,
    AGENT_LAUNCH_ACTION,
    AGENT_LIST_ACTION,
    AGENT_LOOP_ACTION,
    AGENT_LOOP_ATTRIBUTE,
    AGENT_NAME_ATTRIBUTE,
    AGENT_OUTPUT_ATTRIBUTE,
    AGENT_READS_ATTRIBUTE,
    AGENT_REASON_ATTRIBUTE,
    AGENT_REVOKE_ACTION,
    AGENT_RUN_ACTION,
    AGENT_SHOW_ACTION,
    AGENT_TIMES_ATTRIBUTE,
    AGENT_WORKFLOW_ATTRIBUTE,
)


@dataclass(frozen=True)
class AgentHandlers:
    """What each agent command runs, returning its exit code."""

    list: Callable[[bool, str], int]
    show: Callable[[UUID, str], int]
    history: Callable[[UUID, str], int]
    create: Callable[[str, UUID | None, UUID | None], int]
    change: Callable[[str, UUID, str | None], int]
    launch: Callable[[str, UUID, JsonValue, UUID | None, UUID | None], int]
    loop: Callable[[UUID, UUID | None, str | None], int]
    run: Callable[[UUID, float, int | None, JsonValue], int]
    grants: Callable[[UUID, str], int]
    grant: Callable[[str, UUID, UUID, str | None], int]


def dispatch_agent_command(
    arguments: Namespace,
    *,
    handlers: AgentHandlers,
) -> int | None:
    """Dispatch one parsed agent command; None when it names no action."""

    action = cast(str | None, getattr(arguments, AGENT_ACTION_ATTRIBUTE, None))

    if action is None:
        return None

    output = cast(str, getattr(arguments, AGENT_OUTPUT_ATTRIBUTE, "text"))
    agent_id = cast(UUID | None, getattr(arguments, AGENT_ID_ATTRIBUTE, None))

    if action == AGENT_LIST_ACTION:
        return handlers.list(cast(bool, getattr(arguments, AGENT_ENDED_ATTRIBUTE)), output)

    loop = cast(UUID | None, getattr(arguments, AGENT_LOOP_ATTRIBUTE, None))
    name = cast(str, getattr(arguments, AGENT_NAME_ATTRIBUTE, ""))

    if action == AGENT_CREATE_ACTION:
        return handlers.create(name, agent_id, loop)

    if action == AGENT_LAUNCH_ACTION:
        return handlers.launch(
            name,
            cast(UUID, getattr(arguments, AGENT_WORKFLOW_ATTRIBUTE)),
            cast(JsonValue, getattr(arguments, AGENT_INPUT_ATTRIBUTE)),
            loop,
            agent_id,
        )

    assert agent_id is not None

    if action == AGENT_SHOW_ACTION:
        return handlers.show(agent_id, output)

    if action == AGENT_HISTORY_ACTION:
        return handlers.history(agent_id, output)

    if action == AGENT_GRANTS_ACTION:
        return handlers.grants(agent_id, output)

    if action in (AGENT_GRANT_ACTION, AGENT_REVOKE_ACTION):
        return handlers.grant(
            action,
            agent_id,
            cast(UUID, getattr(arguments, AGENT_READS_ATTRIBUTE)),
            cast(str | None, getattr(arguments, AGENT_REASON_ATTRIBUTE)),
        )

    if action == AGENT_RUN_ACTION:
        return handlers.run(
            agent_id,
            cast(float, getattr(arguments, AGENT_EVERY_ATTRIBUTE)),
            cast(int | None, getattr(arguments, AGENT_TIMES_ATTRIBUTE)),
            cast(JsonValue, getattr(arguments, AGENT_INPUT_ATTRIBUTE)),
        )

    if action == AGENT_LOOP_ACTION:
        cleared = cast(bool, getattr(arguments, AGENT_CLEAR_ATTRIBUTE))

        return handlers.loop(
            agent_id,
            None if cleared else cast(UUID, getattr(arguments, AGENT_WORKFLOW_ATTRIBUTE)),
            cast(str | None, getattr(arguments, AGENT_REASON_ATTRIBUTE)),
        )

    if action in AGENT_CHANGE_ACTIONS:
        return handlers.change(
            action, agent_id, cast(str | None, getattr(arguments, AGENT_REASON_ATTRIBUTE))
        )

    return None


__all__ = [
    "AgentHandlers",
    "dispatch_agent_command",
]
