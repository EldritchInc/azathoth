"""Mutable context command-line parser construction (ADR 0172)."""

from __future__ import annotations

from argparse import ArgumentParser, _SubParsersAction
from typing import Final
from uuid import UUID

from azathoth.cli.parsing.common import json_value, sensitivity
from azathoth.mutable_context import CONTEXT_INSTANCE_SLICE

CONTEXT_COMMAND: Final = "context"

CONTEXT_ACTION_ATTRIBUTE: Final = "context_action"

CONTEXT_LIST_ACTION: Final = "list"
CONTEXT_SHOW_ACTION: Final = "show"
CONTEXT_SET_ACTION: Final = "set"
CONTEXT_UNSET_ACTION: Final = "unset"
CONTEXT_HISTORY_ACTION: Final = "history"
CONTEXT_COMPACTOR_ACTION: Final = "compactor"
CONTEXT_COMPACT_ACTION: Final = "compact"
CONTEXT_FOLD_ACTION: Final = "fold"

CONTEXT_COMPACTOR_ACTION_ATTRIBUTE: Final = "context_compactor_action"

CONTEXT_COMPACTOR_SHOW_ACTION: Final = "show"
CONTEXT_COMPACTOR_SET_ACTION: Final = "set"
CONTEXT_COMPACTOR_CLEAR_ACTION: Final = "clear"

CONTEXT_SLICE_ATTRIBUTE: Final = "context_slice"
CONTEXT_KEY_ATTRIBUTE: Final = "context_key"
CONTEXT_VALUE_ATTRIBUTE: Final = "context_value"
CONTEXT_COMPARTMENTS_ATTRIBUTE: Final = "context_compartments"
CONTEXT_SENSITIVITY_ATTRIBUTE: Final = "context_sensitivity"
CONTEXT_OUTPUT_ATTRIBUTE: Final = "context_output"
CONTEXT_WORKFLOW_ATTRIBUTE: Final = "context_workflow"
CONTEXT_DRY_RUN_ATTRIBUTE: Final = "context_dry_run"

CONTEXT_OUTPUT_FORMATS: Final = ("text", "json")
"""How a command that reads the context prints it."""


def _slice(
    parser: ArgumentParser,
) -> None:
    """Add the option naming the slice a command reads or writes."""

    parser.add_argument(
        "--slice",
        dest=CONTEXT_SLICE_ATTRIBUTE,
        default=CONTEXT_INSTANCE_SLICE,
        metavar="SLICE",
        help="The slice: `instance`, the default, or `agent:` and an agent's ID.",
    )


def _key(
    parser: ArgumentParser,
) -> None:
    """Add the key a command reads or writes."""

    parser.add_argument(CONTEXT_KEY_ATTRIBUTE, metavar="KEY", help="The key, one line.")


def _output(
    parser: ArgumentParser,
) -> None:
    """Add the option choosing how a reading is printed."""

    parser.add_argument(
        "--output",
        dest=CONTEXT_OUTPUT_ATTRIBUTE,
        choices=CONTEXT_OUTPUT_FORMATS,
        default="text",
        help="Print lines, the default, or the service API's value as JSON.",
    )


def add_context_parser(
    commands: _SubParsersAction[ArgumentParser],
) -> None:
    """Add the context commands to the Azathoth parser."""

    context_parser = commands.add_parser(
        CONTEXT_COMMAND,
        help="Read and write this instance's mutable context (ADR 0172).",
    )
    actions = context_parser.add_subparsers(dest=CONTEXT_ACTION_ATTRIBUTE)

    listed = actions.add_parser(CONTEXT_LIST_ACTION, help="List every value of a slice, by key.")
    _slice(listed)
    _output(listed)

    shown = actions.add_parser(CONTEXT_SHOW_ACTION, help="Show one key's value.")
    _key(shown)
    _slice(shown)
    _output(shown)

    setting = actions.add_parser(CONTEXT_SET_ACTION, help="Set one key's value; the last wins.")
    _key(setting)
    setting.add_argument(
        CONTEXT_VALUE_ATTRIBUTE,
        type=json_value,
        metavar="VALUE",
        help='The value, as JSON, such as \'"formal"\' or \'{"likes": ["tea"]}\'.',
    )
    _slice(setting)
    setting.add_argument(
        "--compartment",
        dest=CONTEXT_COMPARTMENTS_ATTRIBUTE,
        action="append",
        metavar="COMPARTMENT",
        help="File the value in this compartment; repeat for more. `everyone` by default.",
    )
    setting.add_argument(
        "--sensitivity",
        dest=CONTEXT_SENSITIVITY_ATTRIBUTE,
        type=sensitivity,
        metavar="LABEL",
        help="Label the value public, internal or restricted (ADR 0123).",
    )

    unsetting = actions.add_parser(CONTEXT_UNSET_ACTION, help="Remove one key's value.")
    _key(unsetting)
    _slice(unsetting)

    history = actions.add_parser(
        CONTEXT_HISTORY_ACTION, help="List every write to a slice, or to one key, oldest first."
    )
    history.add_argument(
        "--key",
        dest=CONTEXT_KEY_ATTRIBUTE,
        metavar="KEY",
        help="List only this key's writes.",
    )
    _slice(history)
    _output(history)

    compacting = actions.add_parser(
        CONTEXT_COMPACT_ACTION,
        help="Compact a slice with the compactor named, one compartment group at a time.",
    )
    _slice(compacting)
    _output(compacting)

    folding = actions.add_parser(
        CONTEXT_FOLD_ACTION,
        help="Remove the writes a compaction superseded, from this machine's database.",
    )
    _slice(folding)
    folding.add_argument(
        "--dry-run",
        dest=CONTEXT_DRY_RUN_ATTRIBUTE,
        action="store_true",
        help="Say what would be folded, and fold nothing.",
    )

    compactor = actions.add_parser(
        CONTEXT_COMPACTOR_ACTION,
        help="Show, name or clear the workflow that compacts the context (ADR 0176).",
    )
    naming = compactor.add_subparsers(dest=CONTEXT_COMPACTOR_ACTION_ATTRIBUTE)

    shown_compactor = naming.add_parser(
        CONTEXT_COMPACTOR_SHOW_ACTION, help="Show the compactor named, and every naming before."
    )
    _output(shown_compactor)

    named = naming.add_parser(
        CONTEXT_COMPACTOR_SET_ACTION, help="Name the workflow that compacts the context."
    )
    named.add_argument(
        CONTEXT_WORKFLOW_ATTRIBUTE,
        type=UUID,
        metavar="WORKFLOW_ID",
        help="The workflow, whose schemas fit a compactor's.",
    )
    _output(named)

    cleared = naming.add_parser(
        CONTEXT_COMPACTOR_CLEAR_ACTION, help="Name no workflow to compact the context."
    )
    _output(cleared)


__all__ = [
    "CONTEXT_ACTION_ATTRIBUTE",
    "CONTEXT_COMMAND",
    "CONTEXT_COMPACTOR_ACTION",
    "CONTEXT_COMPACT_ACTION",
    "CONTEXT_DRY_RUN_ATTRIBUTE",
    "CONTEXT_FOLD_ACTION",
    "CONTEXT_COMPACTOR_ACTION_ATTRIBUTE",
    "CONTEXT_COMPACTOR_CLEAR_ACTION",
    "CONTEXT_COMPACTOR_SET_ACTION",
    "CONTEXT_COMPACTOR_SHOW_ACTION",
    "CONTEXT_COMPARTMENTS_ATTRIBUTE",
    "CONTEXT_HISTORY_ACTION",
    "CONTEXT_KEY_ATTRIBUTE",
    "CONTEXT_LIST_ACTION",
    "CONTEXT_OUTPUT_ATTRIBUTE",
    "CONTEXT_OUTPUT_FORMATS",
    "CONTEXT_SENSITIVITY_ATTRIBUTE",
    "CONTEXT_SET_ACTION",
    "CONTEXT_SHOW_ACTION",
    "CONTEXT_SLICE_ATTRIBUTE",
    "CONTEXT_UNSET_ACTION",
    "CONTEXT_VALUE_ATTRIBUTE",
    "CONTEXT_WORKFLOW_ATTRIBUTE",
    "add_context_parser",
]
