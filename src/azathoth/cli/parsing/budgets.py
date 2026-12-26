"""Budget command-line parser construction (ADR 0164)."""

from __future__ import annotations

import math
from argparse import ArgumentParser, ArgumentTypeError, _SubParsersAction
from typing import Final
from uuid import UUID

from azathoth.cli.parsing.common import positive_integer

BUDGET_COMMAND: Final = "budget"

BUDGET_ACTION_ATTRIBUTE: Final = "budget_action"

BUDGET_SHOW_ACTION: Final = "show"
BUDGET_SET_ACTION: Final = "set"
BUDGET_CLEAR_ACTION: Final = "clear"

BUDGET_PER_RUN_ATTRIBUTE: Final = "budget_per_run"
BUDGET_PER_DAY_ATTRIBUTE: Final = "budget_per_day"
BUDGET_PER_WEEK_ATTRIBUTE: Final = "budget_per_week"
BUDGET_PER_MONTH_ATTRIBUTE: Final = "budget_per_month"
BUDGET_OUTPUT_ALLOWANCE_ATTRIBUTE: Final = "budget_output_allowance"
BUDGET_WORKFLOW_ATTRIBUTE: Final = "budget_workflow"
BUDGET_AGENT_ATTRIBUTE: Final = "budget_agent"

BUDGET_SCOPE_ATTRIBUTES: Final = (
    ("run", BUDGET_PER_RUN_ATTRIBUTE),
    ("day", BUDGET_PER_DAY_ATTRIBUTE),
    ("week", BUDGET_PER_WEEK_ATTRIBUTE),
    ("month", BUDGET_PER_MONTH_ATTRIBUTE),
)
"""Each scope a budget caps, and the attribute its option is parsed into."""


def dollars(
    text: str,
) -> float:
    """Read an amount of US dollars of 0 or more, such as 5, 0.25 or $5.

    Raises:
        ArgumentTypeError: The text is not such an amount.
    """

    try:
        amount = float(text.strip().removeprefix("$"))
    except ValueError:
        amount = math.nan

    if not math.isfinite(amount) or amount < 0:
        raise ArgumentTypeError(f"{text!r} is not an amount of US dollars, such as 5 or 0.25")

    return amount


def _scopes(
    parser: ArgumentParser,
    *,
    amounts: bool,
) -> None:
    """Add the options that name one budget, or the output allowance, exactly one required."""

    scopes = parser.add_mutually_exclusive_group(required=True)

    for scope, attribute in BUDGET_SCOPE_ATTRIBUTES:
        caps = (
            "everything one run and the children it starts spend"
            if scope == "run"
            else f"everything this instance spends in a UTC calendar {scope}"
        )

        if amounts:
            scopes.add_argument(
                f"--per-{scope}",
                dest=attribute,
                type=dollars,
                metavar="USD",
                help=f"Cap {caps} at this many US dollars.",
            )
        else:
            scopes.add_argument(
                f"--per-{scope}",
                dest=attribute,
                action="store_true",
                help=f"Clear the budget that caps {caps}.",
            )

    if amounts:
        scopes.add_argument(
            "--output-allowance",
            dest=BUDGET_OUTPUT_ALLOWANCE_ATTRIBUTE,
            type=positive_integer,
            metavar="TOKENS",
            help=(
                "The output tokens a call is taken to be able to cost before it is asked; "
                "4096 by default."
            ),
        )
    else:
        scopes.add_argument(
            "--output-allowance",
            dest=BUDGET_OUTPUT_ALLOWANCE_ATTRIBUTE,
            action="store_true",
            help="Return the output allowance to its default, 4096 tokens.",
        )

    parser.add_argument(
        "--workflow",
        dest=BUDGET_WORKFLOW_ATTRIBUTE,
        type=UUID,
        metavar="WORKFLOW_ID",
        help="With --per-run, the budget of this workflow's runs alone.",
    )

    parser.add_argument(
        "--agent",
        dest=BUDGET_AGENT_ATTRIBUTE,
        type=UUID,
        metavar="AGENT_ID",
        help="With --per-day, --per-week or --per-month, the budget of this agent's runs alone.",
    )


def add_budget_parser(
    commands: _SubParsersAction[ArgumentParser],
) -> None:
    """Add the budget commands to the Azathoth parser."""

    budget_parser = commands.add_parser(
        BUDGET_COMMAND,
        help="Show and set the caps on what this instance spends on models (ADR 0164).",
    )

    budget_actions = budget_parser.add_subparsers(
        dest=BUDGET_ACTION_ATTRIBUTE,
    )

    budget_actions.add_parser(
        BUDGET_SHOW_ACTION,
        help="Show every budget and the output allowance, with who set each and when.",
    )

    _scopes(
        budget_actions.add_parser(
            BUDGET_SET_ACTION,
            help="Set one budget, replacing any of its scope and workflow, or the allowance.",
        ),
        amounts=True,
    )

    _scopes(
        budget_actions.add_parser(
            BUDGET_CLEAR_ACTION,
            help="Clear one budget, or return the output allowance to its default.",
        ),
        amounts=False,
    )
