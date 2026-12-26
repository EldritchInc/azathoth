"""Tests for `azathoth budget set` and `clear` with `--agent` (ADR 0175)."""

import re
from pathlib import Path

import pytest

from azathoth import api
from tests.cli.test_agent_commands import database, said

__all__ = ["database"]

SET_BY = re.compile(r", by [^,]+, <TIME>")


def test_an_agents_budget_is_set_shown_and_cleared(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(database) as instance:
        agent = instance.agents.create("Archivist")

    status, out, err = said(capsys, "budget", "set", "--per-day", "1", "--agent", str(agent.id))

    assert status == 0, err
    assert SET_BY.sub(", by <AUTHOR>, <TIME>", out) == (
        f"Set the budget per day of agent {agent.id} to $1.00.\n"
        "Budgets:\n"
        f"  per day of agent {agent.id}: $1.00, by <AUTHOR>, <TIME>\n"
        "Output Allowance: 4096 tokens, the default\n"
    )

    status, out, err = said(capsys, "budget", "clear", "--per-day", "--agent", str(agent.id))

    assert status == 0, err
    assert out.startswith(f"Cleared the budget per day of agent {agent.id}.\nBudgets: none\n")
