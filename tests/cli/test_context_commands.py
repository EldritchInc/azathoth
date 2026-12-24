"""Tests for `azathoth context`: listing, showing, setting, unsetting and the history (ADR 0172).

Each command reads or writes the instance's slice unless `--slice` names an
agent's. A value is given as JSON. Every write says what it did and at which
revision; reading prints lines, or the service API's value as JSON.
"""

import json
import re
from pathlib import Path

import pytest

from azathoth import api
from azathoth.cli import main
from azathoth.cli.parsing import build_parser
from azathoth.revisions import AUTHOR_VARIABLE
from tests.cli.test_workflow_run import configure_database

TIME_PATTERN = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?\+00:00")

AGENT = "agent:8a000000-0000-4000-8000-000000000501"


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


# Reading what was never written


@pytest.mark.usefixtures("database")
def test_an_empty_context_says_so(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "context", "list") == (0, "Slice instance, revision 0: no values\n", "")
    assert said(capsys, "context", "history") == (
        0,
        "History of slice instance, revision 0: no writes\n",
        "",
    )


@pytest.mark.usefixtures("database")
def test_a_key_with_no_value_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "context", "show", "tone") == (
        1,
        "",
        "The context's slice instance holds no value for 'tone'.\n",
    )


# Writing


@pytest.mark.usefixtures("database")
def test_a_value_is_set_from_json_and_shown_with_who_set_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "context", "set", "tone", '{"formal": true}') == (
        0,
        "Set tone in slice instance at revision 1.\n"
        'tone = {"formal": true}  (revision 1, by Eris Discordia, <TIME>)\n',
        "",
    )
    assert said(capsys, "context", "show", "tone")[1] == (
        'tone = {"formal": true}  (revision 1, by Eris Discordia, <TIME>)\n'
    )


@pytest.mark.usefixtures("database")
def test_a_value_is_filed_and_labelled_as_asked(
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(
        capsys,
        "context",
        "set",
        "about",
        '"likes tea"',
        "--compartment",
        "team:a",
        "--compartment",
        "team:b",
        "--sensitivity",
        "restricted",
    )

    assert said(capsys, "context", "show", "about")[1] == (
        'about = "likes tea"  (revision 1, by Eris Discordia, <TIME>; '
        "filed in team:a, team:b; restricted)\n"
    )


@pytest.mark.usefixtures("database")
def test_values_are_listed_by_key_and_every_write_is_kept(
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(capsys, "context", "set", "tone", '"formal"')
    said(capsys, "context", "set", "pace", '"slow"')
    said(capsys, "context", "set", "tone", '"warm"')

    assert said(capsys, "context", "unset", "pace") == (
        0,
        "Unset pace in slice instance at revision 4.\n",
        "",
    )
    assert said(capsys, "context", "list")[1] == (
        'Slice instance, revision 4:\n  tone = "warm"  (revision 3, by Eris Discordia, <TIME>)\n'
    )
    assert said(capsys, "context", "history")[1] == (
        "History of slice instance, revision 4:\n"
        '  1 set tone = "formal"  (by Eris Discordia, <TIME>)\n'
        '  2 set pace = "slow"  (by Eris Discordia, <TIME>)\n'
        '  3 set tone = "warm"  (by Eris Discordia, <TIME>)\n'
        "  4 unset pace  (by Eris Discordia, <TIME>)\n"
    )
    assert said(capsys, "context", "history", "--key", "tone")[1] == (
        "History of tone in slice instance, revision 4:\n"
        '  1 set tone = "formal"  (by Eris Discordia, <TIME>)\n'
        '  3 set tone = "warm"  (by Eris Discordia, <TIME>)\n'
    )


@pytest.mark.usefixtures("database")
def test_unsetting_a_key_with_no_value_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "context", "unset", "tone") == (
        1,
        "",
        "The context's slice instance holds no value for 'tone'.\n",
    )


@pytest.mark.usefixtures("database")
def test_an_agents_slice_is_named_with_slice(
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(capsys, "agent", "create", "Concierge", "--id", AGENT.removeprefix("agent:"))
    said(capsys, "context", "set", "tone", '"brisk"', "--slice", AGENT)

    assert said(capsys, "context", "list")[1] == "Slice instance, revision 0: no values\n"
    assert said(capsys, "context", "list", "--slice", AGENT)[1] == (
        f'Slice {AGENT}, revision 1:\n  tone = "brisk"  (revision 1, by Eris Discordia, <TIME>)\n'
    )


@pytest.mark.usefixtures("database")
def test_a_slice_that_is_no_slice_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "context", "list", "--slice", "people") == (
        1,
        "",
        "A context slice is `instance`, `agent:` and an agent's ID, `run:` and a run's ID, "
        "or a run's slice, `/` and an agent's; "
        "got 'people'.\n",
    )


@pytest.mark.usefixtures("database")
def test_a_trees_slice_is_not_set_from_the_command_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    tree = "run:8a000000-0000-4000-8000-000000000402"

    assert said(capsys, "context", "set", "tone", '"mine"', "--slice", tree) == (
        1,
        "",
        f"Slice {tree} is a run tree's, written only by its own steps.\n",
    )
    assert said(capsys, "context", "list", "--slice", tree) == (
        0,
        f"Slice {tree}, revision 0: no values\n",
        "",
    )


def test_a_value_that_is_not_json_is_refused_by_the_parser(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["context", "set", "tone", "formal"])

    assert "Value must be valid JSON" in capsys.readouterr().err


# JSON


@pytest.mark.usefixtures("database")
def test_reading_prints_the_service_apis_value_as_json(
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(capsys, "context", "set", "tone", '"formal"')

    listed = api.ContextValues.model_validate_json(
        said(capsys, "context", "list", "--output", "json")[1]
    )
    shown = json.loads(said(capsys, "context", "show", "tone", "--output", "json")[1])
    history = api.ContextHistory.model_validate_json(
        said(capsys, "context", "history", "--output", "json")[1]
    )

    assert [value.key for value in listed.values] == ["tone"]
    assert shown["value"] == "formal"
    assert [write.key for write in history.writes] == ["tone"]
