"""Agent command dispatch for the Azathoth CLI (ADR 0174)."""

from argparse import Namespace
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast
from uuid import UUID

from azathoth.cli.parsing.agents import (
    AGENT_ACTION_ATTRIBUTE,
    AGENT_CHANGE_ACTIONS,
    AGENT_CREATE_ACTION,
    AGENT_ENDED_ATTRIBUTE,
    AGENT_HISTORY_ACTION,
    AGENT_ID_ATTRIBUTE,
    AGENT_LIST_ACTION,
    AGENT_NAME_ATTRIBUTE,
    AGENT_OUTPUT_ATTRIBUTE,
    AGENT_REASON_ATTRIBUTE,
    AGENT_SHOW_ACTION,
)


@dataclass(frozen=True)
class AgentHandlers:
    """What each agent command runs, returning its exit code."""

    list: Callable[[bool, str], int]
    show: Callable[[UUID, str], int]
    history: Callable[[UUID, str], int]
    create: Callable[[str, UUID | None], int]
    change: Callable[[str, UUID, str | None], int]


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

    if action == AGENT_CREATE_ACTION:
        return handlers.create(cast(str, getattr(arguments, AGENT_NAME_ATTRIBUTE)), agent_id)

    assert agent_id is not None

    if action == AGENT_SHOW_ACTION:
        return handlers.show(agent_id, output)

    if action == AGENT_HISTORY_ACTION:
        return handlers.history(agent_id, output)

    if action in AGENT_CHANGE_ACTIONS:
        return handlers.change(
            action, agent_id, cast(str | None, getattr(arguments, AGENT_REASON_ATTRIBUTE))
        )

    return None


__all__ = [
    "AgentHandlers",
    "dispatch_agent_command",
]
