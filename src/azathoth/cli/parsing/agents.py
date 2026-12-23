"""Agent command-line parser construction (ADR 0174)."""

from __future__ import annotations

from argparse import ArgumentParser, _SubParsersAction
from typing import Final
from uuid import UUID

AGENT_COMMAND: Final = "agent"

AGENT_ACTION_ATTRIBUTE: Final = "agent_action"

AGENT_LIST_ACTION: Final = "list"
AGENT_SHOW_ACTION: Final = "show"
AGENT_HISTORY_ACTION: Final = "history"
AGENT_CREATE_ACTION: Final = "create"
AGENT_PAUSE_ACTION: Final = "pause"
AGENT_RESUME_ACTION: Final = "resume"
AGENT_STOP_ACTION: Final = "stop"
AGENT_END_ACTION: Final = "end"

AGENT_CHANGE_ACTIONS: Final = (
    AGENT_PAUSE_ACTION,
    AGENT_RESUME_ACTION,
    AGENT_STOP_ACTION,
    AGENT_END_ACTION,
)
"""The commands that change an agent already created."""

AGENT_ID_ATTRIBUTE: Final = "agent_id"
AGENT_NAME_ATTRIBUTE: Final = "agent_name"
AGENT_REASON_ATTRIBUTE: Final = "agent_reason"
AGENT_ENDED_ATTRIBUTE: Final = "agent_ended"
AGENT_OUTPUT_ATTRIBUTE: Final = "agent_output"

AGENT_OUTPUT_FORMATS: Final = ("text", "json")
"""How a command that reads agents prints them."""

_CHANGE_HELP: Final = {
    AGENT_PAUSE_ACTION: "Pause an active agent; its runs stop at their next step.",
    AGENT_RESUME_ACTION: "Resume a paused or stopped agent.",
    AGENT_STOP_ACTION: "Stop an active or paused agent; its runs end at their next step.",
    AGENT_END_ACTION: "End an agent for ever, unsetting its slice of the context.",
}


def _agent(
    parser: ArgumentParser,
) -> None:
    """Add the ID of the agent a command reads or changes."""

    parser.add_argument(AGENT_ID_ATTRIBUTE, type=UUID, metavar="AGENT_ID", help="The agent's ID.")


def _output(
    parser: ArgumentParser,
) -> None:
    """Add the option choosing how a reading is printed."""

    parser.add_argument(
        "--output",
        dest=AGENT_OUTPUT_ATTRIBUTE,
        choices=AGENT_OUTPUT_FORMATS,
        default="text",
        help="Print lines, the default, or the service API's value as JSON.",
    )


def add_agent_parser(
    commands: _SubParsersAction[ArgumentParser],
) -> None:
    """Add the agent commands to the Azathoth parser."""

    agent_parser = commands.add_parser(
        AGENT_COMMAND,
        help="Create, read and change this instance's agents (ADR 0174).",
    )
    actions = agent_parser.add_subparsers(dest=AGENT_ACTION_ATTRIBUTE)

    listed = actions.add_parser(AGENT_LIST_ACTION, help="List the agents, oldest first.")
    listed.add_argument(
        "--ended",
        dest=AGENT_ENDED_ATTRIBUTE,
        action="store_true",
        help="List the ended agents too.",
    )
    _output(listed)

    shown = actions.add_parser(AGENT_SHOW_ACTION, help="Show one agent, ended or not.")
    _agent(shown)
    _output(shown)

    history = actions.add_parser(
        AGENT_HISTORY_ACTION, help="List every change made to one agent, oldest first."
    )
    _agent(history)
    _output(history)

    creating = actions.add_parser(AGENT_CREATE_ACTION, help="Create an active agent.")
    creating.add_argument(AGENT_NAME_ATTRIBUTE, metavar="NAME", help="The agent's name, one line.")
    creating.add_argument(
        "--id",
        dest=AGENT_ID_ATTRIBUTE,
        type=UUID,
        metavar="AGENT_ID",
        help="Give the agent this ID rather than a new one.",
    )

    for action in AGENT_CHANGE_ACTIONS:
        changing = actions.add_parser(action, help=_CHANGE_HELP[action])
        _agent(changing)
        changing.add_argument(
            "--reason",
            dest=AGENT_REASON_ATTRIBUTE,
            metavar="REASON",
            help="Why, kept with the change.",
        )


__all__ = [
    "AGENT_ACTION_ATTRIBUTE",
    "AGENT_CHANGE_ACTIONS",
    "AGENT_COMMAND",
    "AGENT_CREATE_ACTION",
    "AGENT_END_ACTION",
    "AGENT_ENDED_ATTRIBUTE",
    "AGENT_HISTORY_ACTION",
    "AGENT_ID_ATTRIBUTE",
    "AGENT_LIST_ACTION",
    "AGENT_NAME_ATTRIBUTE",
    "AGENT_OUTPUT_ATTRIBUTE",
    "AGENT_OUTPUT_FORMATS",
    "AGENT_PAUSE_ACTION",
    "AGENT_REASON_ATTRIBUTE",
    "AGENT_RESUME_ACTION",
    "AGENT_SHOW_ACTION",
    "AGENT_STOP_ACTION",
    "add_agent_parser",
]
