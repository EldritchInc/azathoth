"""Tests for `azathoth budget`: showing, setting and clearing the caps on spend (ADR 0164)."""

import re
from pathlib import Path

import pytest

from azathoth import api
from azathoth.cli import main
from azathoth.cli.budgets import usd
from azathoth.cli.parsing import build_parser
from azathoth.revisions import AUTHOR_VARIABLE
from tests.api.test_check import WORKFLOW_ID, document
from tests.api.test_restricted_runs import context_step
from tests.cli.test_workflow_run import configure_database

TIME_PATTERN = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?\+00:00")

MISSING = "c1640000-0000-4000-8000-0000000004ff"


@pytest.fixture
def database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Path:
    """Point the command line at a database holding one workflow, as Eris."""

    path = configure_database(monkeypatch, tmp_path)
    path.touch()
    monkeypatch.setenv(AUTHOR_VARIABLE, "Eris Discordia")

    with api.open(path) as instance:
        instance.workflows.import_document(document(context_step()))

    return path


def said(
    capsys: pytest.CaptureFixture[str],
    *arguments: str,
) -> tuple[int, str, str]:
    """Run one command; return its status and what it printed, each time as <TIME>."""

    status = main(arguments)
    printed = capsys.readouterr()

    return status, TIME_PATTERN.sub("<TIME>", printed.out), printed.err


# Showing


@pytest.mark.usefixtures("database")
def test_nothing_is_capped_until_a_budget_is_set(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "budget", "show") == (
        0,
        "Budgets: none\nOutput Allowance: 4096 tokens, the default\n",
        "",
    )


# Setting


@pytest.mark.usefixtures("database")
def test_a_budget_is_set_and_every_budget_shown_with_who_set_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "budget", "set", "--per-day", "5")[1] == (
        "Set the budget per day to $5.00.\n"
        "Budgets:\n"
        "  per day: $5.00, by Eris Discordia, <TIME>\n"
        "Output Allowance: 4096 tokens, the default\n"
    )

    said(capsys, "budget", "set", "--per-run", "$0.005")
    said(capsys, "budget", "set", "--per-month", "120")
    said(capsys, "budget", "set", "--per-week", "25.5")

    assert said(capsys, "budget", "set", "--per-run", "1.25", "--workflow", str(WORKFLOW_ID)) == (
        0,
        f"Set the budget per run of workflow {WORKFLOW_ID} to $1.25.\n"
        "Budgets:\n"
        "  per run: $0.005, by Eris Discordia, <TIME>\n"
        f"  per run of workflow {WORKFLOW_ID}: $1.25, by Eris Discordia, <TIME>\n"
        "  per day: $5.00, by Eris Discordia, <TIME>\n"
        "  per week: $25.50, by Eris Discordia, <TIME>\n"
        "  per month: $120.00, by Eris Discordia, <TIME>\n"
        "Output Allowance: 4096 tokens, the default\n",
        "",
    )


@pytest.mark.usefixtures("database")
def test_the_output_allowance_is_set_and_returned_to_its_default(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "budget", "set", "--output-allowance", "2048") == (
        0,
        "Set the output allowance to 2048 tokens.\n"
        "Budgets: none\n"
        "Output Allowance: 2048 tokens, by Eris Discordia, <TIME>\n",
        "",
    )
    assert said(capsys, "budget", "clear", "--output-allowance") == (
        0,
        "Returned the output allowance to its default.\n"
        "Budgets: none\n"
        "Output Allowance: 4096 tokens, the default\n",
        "",
    )


@pytest.mark.usefixtures("database")
def test_what_the_service_api_refuses_is_said_in_one_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "budget", "set", "--per-day", "5", "--workflow", str(WORKFLOW_ID)) == (
        1,
        "",
        "Only a budget per run names a workflow.\n",
    )
    assert said(capsys, "budget", "set", "--per-run", "5", "--workflow", MISSING) == (
        1,
        "",
        f"Workflow {MISSING} is not configured.\n",
    )


# Clearing


@pytest.mark.usefixtures("database")
def test_a_budget_is_cleared_and_clearing_one_not_set_says_so(
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(capsys, "budget", "set", "--per-week", "20")

    assert said(capsys, "budget", "clear", "--per-week") == (
        0,
        "Cleared the budget per week.\nBudgets: none\nOutput Allowance: 4096 tokens, the default\n",
        "",
    )
    assert said(capsys, "budget", "clear", "--per-week") == (
        1,
        "",
        "No budget per week is set.\n",
    )


# Parsing


@pytest.mark.parametrize(
    "arguments",
    [
        ("budget", "set"),
        ("budget", "set", "--per-day", "5", "--per-week", "20"),
        ("budget", "set", "--per-day", "-1"),
        ("budget", "set", "--per-day", "five"),
        ("budget", "set", "--per-day", "inf"),
        ("budget", "set", "--output-allowance", "0"),
        ("budget", "clear"),
        ("budget", "clear", "--per-day", "--output-allowance"),
    ],
)
def test_a_command_naming_no_one_budget_or_amount_is_a_usage_error(
    arguments: tuple[str, ...],
) -> None:
    with pytest.raises(SystemExit) as exited:
        build_parser().parse_args(arguments)

    assert exited.value.code == 2


def test_an_amount_is_shown_to_the_cent_or_as_finely_as_it_is() -> None:
    assert [usd(amount) for amount in (5, 0.5, 1234.5, 0.005, 0.0042, 0)] == [
        "$5.00",
        "$0.50",
        "$1,234.50",
        "$0.005",
        "$0.0042",
        "$0.00",
    ]


# A run given a budget


@pytest.mark.usefixtures("database")
def test_a_run_may_not_be_given_more_than_the_budget_per_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(capsys, "budget", "set", "--per-run", "0.5")

    assert said(capsys, "workflow", "run", str(WORKFLOW_ID), "--budget-usd", "1") == (
        1,
        "",
        "A run's budget may lower the budget per run of $0.50, but not raise it to $1.00.\n",
    )


def test_a_runs_budget_is_an_amount_of_0_or_more() -> None:
    parsed = build_parser().parse_args(
        ("workflow", "run", str(WORKFLOW_ID), "--budget-usd", "$0.25")
    )

    assert parsed.workflow_budget_usd == 0.25

    with pytest.raises(SystemExit):
        build_parser().parse_args(("workflow", "run", str(WORKFLOW_ID), "--budget-usd", "-1"))
