"""Tests for `azathoth agent`: creating, listing, showing, changing and the history (ADR 0174).

Each change says what it did and at which revision; reading prints lines,
or the service API's value as JSON. Ending an agent unsets its slice of the
context, and an ended agent is never changed again.
"""

import json
import re
from pathlib import Path

import pytest

from azathoth.cli import main
from azathoth.revisions import AUTHOR_VARIABLE
from tests.cli.test_workflow_run import configure_database

TIME_PATTERN = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?\+00:00")

AGENT = "8b000000-0000-4000-8000-000000000501"

MISSING = "8b000000-0000-4000-8000-000000000502"


@pytest.fixture
def database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Path:
    """Point the command line at an empty database, as Eris."""

    path = configure_database(monkeypatch, tmp_path)
    path.touch()
    monkeypatch.setenv(AUTHOR_VARIABLE, "Eris Discordia")

    return path


def said(
    capsys: pytest.CaptureFixture[str],
    *arguments: str,
) -> tuple[int, str, str]:
    """Run one command; return its status and what it printed, each time as <TIME>."""

    status = main(arguments)
    printed = capsys.readouterr()

    return status, TIME_PATTERN.sub("<TIME>", printed.out), printed.err


@pytest.mark.usefixtures("database")
def test_an_instance_with_no_agents_says_so(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "agent", "list") == (0, "Agents: none\n", "")


@pytest.mark.usefixtures("database")
def test_an_agent_is_created_listed_and_shown(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "agent", "create", "Concierge", "--id", AGENT) == (
        0,
        f"Created agent {AGENT}: Concierge.\n",
        "",
    )
    assert said(capsys, "agent", "list") == (0, f"Agents:\n  {AGENT}  active  Concierge\n", "")
    assert said(capsys, "agent", "show", AGENT) == (
        0,
        f"Agent {AGENT}: Concierge\n"
        "Status: active\n"
        "Revision: 1\n"
        "Created: <TIME> by Eris Discordia\n"
        "Changed: <TIME>\n",
        "",
    )


@pytest.mark.usefixtures("database")
def test_each_change_says_what_it_did_and_the_history_lists_them(
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(capsys, "agent", "create", "Concierge", "--id", AGENT)

    assert [
        said(capsys, "agent", action, AGENT, *reason)[1]
        for action, reason in (
            ("pause", ("--reason", "quiet hours")),
            ("resume", ()),
            ("stop", ()),
            ("resume", ()),
        )
    ] == [
        f"Paused agent {AGENT} at revision 2.\n",
        f"Resumed agent {AGENT} at revision 3.\n",
        f"Stopped agent {AGENT} at revision 4.\n",
        f"Resumed agent {AGENT} at revision 5.\n",
    ]
    assert said(capsys, "agent", "history", AGENT) == (
        0,
        f"History of agent {AGENT}, revision 5:\n"
        "  1 created  (by Eris Discordia, <TIME>)\n"
        "  2 paused  (by Eris Discordia, <TIME>): quiet hours\n"
        "  3 resumed  (by Eris Discordia, <TIME>)\n"
        "  4 stopped  (by Eris Discordia, <TIME>)\n"
        "  5 resumed  (by Eris Discordia, <TIME>)\n",
        "",
    )


@pytest.mark.usefixtures("database")
def test_ending_an_agent_unsets_its_slice_and_shows_its_tombstone(
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(capsys, "agent", "create", "Concierge", "--id", AGENT)
    said(capsys, "context", "set", "tone", '"formal"', "--slice", f"agent:{AGENT}")

    assert said(capsys, "agent", "end", AGENT, "--reason", "replaced") == (
        0,
        f"Ended agent {AGENT} at revision 2.\n",
        "",
    )
    assert said(capsys, "agent", "show", AGENT)[1].endswith(
        "Ended: <TIME> by Eris Discordia: replaced\n"
    )
    assert said(capsys, "context", "list", "--slice", f"agent:{AGENT}")[1] == (
        f"Slice agent:{AGENT}, revision 2: no values\n"
    )
    assert said(capsys, "agent", "list") == (0, "Agents: none\n", "")
    assert said(capsys, "agent", "list", "--ended")[1] == f"Agents:\n  {AGENT}  ended  Concierge\n"


@pytest.mark.usefixtures("database")
def test_what_cannot_be_done_is_refused_in_one_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(capsys, "agent", "create", "Concierge", "--id", AGENT)

    assert said(capsys, "agent", "resume", AGENT) == (
        1,
        "",
        f"Agent {AGENT} is active, so it cannot be resumed.\n",
    )
    assert said(capsys, "agent", "create", "Again", "--id", AGENT) == (
        1,
        "",
        f"An agent has ID {AGENT} already.\n",
    )
    assert said(capsys, "agent", "show", MISSING) == (1, "", f"No agent has ID {MISSING}.\n")

    said(capsys, "agent", "end", AGENT)

    assert said(capsys, "agent", "pause", AGENT) == (
        1,
        "",
        f"Agent {AGENT} was ended, and is never changed again.\n",
    )
    assert said(capsys, "context", "set", "tone", '"x"', "--slice", f"agent:{AGENT}") == (
        1,
        "",
        f"Agent {AGENT} was ended, and its slice is never written again.\n",
    )


@pytest.mark.usefixtures("database")
def test_a_reading_prints_the_service_apis_value_as_json(
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(capsys, "agent", "create", "Concierge", "--id", AGENT)

    listed = json.loads(said(capsys, "agent", "list", "--output", "json")[1])
    shown = json.loads(said(capsys, "agent", "show", AGENT, "--output", "json")[1])
    history = json.loads(said(capsys, "agent", "history", AGENT, "--output", "json")[1])

    assert [agent["id"] for agent in listed["agents"]] == [AGENT]
    assert (shown["name"], shown["status"], shown["ending"]) == ("Concierge", "active", None)
    assert [change["kind"] for change in history["changes"]] == ["created"]
