"""Tests for `azathoth spend --agent`, the spend of the runs acting for one agent (ADR 0175)."""

import json
from pathlib import Path

import pytest

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from tests.api.test_agent_spend_report import MISSING, acting_for
from tests.api.test_spend import keep
from tests.cli.test_agent_commands import database, said

__all__ = ["database"]

WINDOW = ("--since", "2026-11-18", "--until", "2026-11-20", "--time-zone", "America/New_York")


def test_the_spend_of_one_agents_runs_is_reported_naming_it(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(database) as instance:
        agent = instance.agents.create("Archivist")

    stored = open_repositories(database)
    keep(stored, "2026-11-18T09:00:00-05:00", 0.25, context=acting_for(agent.id))
    keep(stored, "2026-11-18T12:00:00-05:00", 2.0)

    status, out, err = said(capsys, "spend", *WINDOW, "--agent", str(agent.id))
    _, as_json, _ = said(capsys, "spend", *WINDOW, "--agent", str(agent.id), "--output", "json")

    assert status == 0, err
    assert f"Agent ID: {agent.id}" in out.splitlines()
    assert json.loads(as_json)["agent_id"] == str(agent.id)
    assert json.loads(as_json)["totals"]["billed_usd"] == pytest.approx(0.25)


@pytest.mark.usefixtures("database")
def test_the_spend_of_no_agent_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "spend", *WINDOW, "--agent", str(MISSING)) == (
        1,
        "",
        f"No agent has ID {MISSING}.\n",
    )
