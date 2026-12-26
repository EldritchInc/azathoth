"""Agent command-line parser construction (ADR 0174)."""

from __future__ import annotations

from argparse import ArgumentParser, ArgumentTypeError, _SubParsersAction
from typing import Final
from uuid import UUID

from azathoth.cli.parsing.common import json_value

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
AGENT_LAUNCH_ACTION: Final = "launch"
AGENT_LOOP_ACTION: Final = "loop"
AGENT_RUN_ACTION: Final = "run"
AGENT_GRANT_ACTION: Final = "grant"
AGENT_REVOKE_ACTION: Final = "revoke"
AGENT_GRANTS_ACTION: Final = "grants"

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
AGENT_LOOP_ATTRIBUTE: Final = "agent_loop"
AGENT_WORKFLOW_ATTRIBUTE: Final = "agent_workflow"
AGENT_INPUT_ATTRIBUTE: Final = "agent_input"
AGENT_CLEAR_ATTRIBUTE: Final = "agent_clear"
AGENT_EVERY_ATTRIBUTE: Final = "agent_every"
AGENT_TIMES_ATTRIBUTE: Final = "agent_times"
AGENT_READS_ATTRIBUTE: Final = "agent_reads"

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


def _loop(
    parser: ArgumentParser,
) -> None:
    """Add the option naming the workflow an agent loops on (ADR 0175)."""

    parser.add_argument(
        "--loop",
        dest=AGENT_LOOP_ATTRIBUTE,
        type=UUID,
        metavar="WORKFLOW_ID",
        help="The workflow the agent loops on, which `agent run` invokes for it.",
    )


def _id(
    parser: ArgumentParser,
) -> None:
    """Add the option giving a new agent an ID of the caller's."""

    parser.add_argument(
        "--id",
        dest=AGENT_ID_ATTRIBUTE,
        type=UUID,
        metavar="AGENT_ID",
        help="Give the agent this ID rather than a new one.",
    )


def _seconds(
    given: str,
) -> float:
    """Return a positive number of seconds.

    Raises:
        ArgumentTypeError: It is not a positive number.
    """

    try:
        seconds = float(given)
    except ValueError as exc:
        raise ArgumentTypeError(f"{given!r} is not a number of seconds.") from exc

    if not seconds > 0 or seconds == float("inf"):
        raise ArgumentTypeError(f"{given!r} is not a positive number of seconds.")

    return seconds


def _count(
    given: str,
) -> int:
    """Return a positive whole number.

    Raises:
        ArgumentTypeError: It is not a positive whole number.
    """

    try:
        count = int(given)
    except ValueError as exc:
        raise ArgumentTypeError(f"{given!r} is not a whole number.") from exc

    if count < 1:
        raise ArgumentTypeError(f"{given!r} is not a positive whole number.")

    return count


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
    _id(creating)
    _loop(creating)

    launching = actions.add_parser(
        AGENT_LAUNCH_ACTION,
        help="Create an agent and invoke its launch workflow for it; a failed launch stops it.",
    )
    launching.add_argument(AGENT_NAME_ATTRIBUTE, metavar="NAME", help="The agent's name, one line.")
    launching.add_argument(
        "--workflow",
        dest=AGENT_WORKFLOW_ATTRIBUTE,
        type=UUID,
        required=True,
        metavar="WORKFLOW_ID",
        help="The launch workflow, whose production state is invoked for the agent.",
    )
    launching.add_argument(
        "--input",
        dest=AGENT_INPUT_ATTRIBUTE,
        type=json_value,
        default=None,
        metavar="JSON",
        help="The launch workflow's input, as JSON; null unless given.",
    )
    _loop(launching)
    _id(launching)

    looping = actions.add_parser(
        AGENT_LOOP_ACTION, help="Name the workflow an agent loops on, or clear it."
    )
    _agent(looping)
    named = looping.add_mutually_exclusive_group(required=True)
    named.add_argument(
        "--workflow",
        dest=AGENT_WORKFLOW_ATTRIBUTE,
        type=UUID,
        metavar="WORKFLOW_ID",
        help="The workflow it loops on from now.",
    )
    named.add_argument(
        "--clear",
        dest=AGENT_CLEAR_ATTRIBUTE,
        action="store_true",
        help="Clear the workflow it loops on.",
    )
    looping.add_argument(
        "--reason",
        dest=AGENT_REASON_ATTRIBUTE,
        metavar="REASON",
        help="Why, kept with the change.",
    )

    running = actions.add_parser(
        AGENT_RUN_ACTION,
        help="Invoke the workflow an agent loops on for it, again and again, until it is stopped.",
    )
    _agent(running)
    running.add_argument(
        "--every",
        dest=AGENT_EVERY_ATTRIBUTE,
        type=_seconds,
        default=60.0,
        metavar="SECONDS",
        help="How long to wait between invocations; 60 unless given.",
    )
    running.add_argument(
        "--times",
        dest=AGENT_TIMES_ATTRIBUTE,
        type=_count,
        default=None,
        metavar="N",
        help="Stop after this many invocations; without it, loop until the agent is stopped.",
    )
    running.add_argument(
        "--input",
        dest=AGENT_INPUT_ATTRIBUTE,
        type=json_value,
        default=None,
        metavar="JSON",
        help="Each invocation's input, as JSON; null unless given.",
    )

    shown_grants = actions.add_parser(
        AGENT_GRANTS_ACTION,
        help="Show whose slices an agent's runs may read, and whose runs may read its.",
    )
    _agent(shown_grants)
    _output(shown_grants)

    for granting, said in (
        (AGENT_GRANT_ACTION, "Let one agent's runs read another agent's slice, never write it."),
        (AGENT_REVOKE_ACTION, "Revoke a grant that let one agent's runs read another's slice."),
    ):
        changing_grant = actions.add_parser(granting, help=said)
        changing_grant.add_argument(
            AGENT_ID_ATTRIBUTE, type=UUID, metavar="READER_ID", help="The agent whose runs read."
        )
        changing_grant.add_argument(
            "--reads",
            dest=AGENT_READS_ATTRIBUTE,
            type=UUID,
            required=True,
            metavar="AGENT_ID",
            help="The agent whose slice they read.",
        )
        changing_grant.add_argument(
            "--reason",
            dest=AGENT_REASON_ATTRIBUTE,
            metavar="REASON",
            help="Why, kept with the change.",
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
    "AGENT_CLEAR_ATTRIBUTE",
    "AGENT_EVERY_ATTRIBUTE",
    "AGENT_GRANTS_ACTION",
    "AGENT_GRANT_ACTION",
    "AGENT_READS_ATTRIBUTE",
    "AGENT_REVOKE_ACTION",
    "AGENT_RUN_ACTION",
    "AGENT_TIMES_ATTRIBUTE",
    "AGENT_INPUT_ATTRIBUTE",
    "AGENT_LAUNCH_ACTION",
    "AGENT_LOOP_ACTION",
    "AGENT_LOOP_ATTRIBUTE",
    "AGENT_WORKFLOW_ATTRIBUTE",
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
