"""Tests that ADR 0164, the READMEs and the changelog say how budgets hold calls.

Each quotes what the code does: every refusal as a step fails with it, and
the ceilings, scopes and allowance as the code works them out.
"""

import re
from pathlib import Path

from azathoth.budgets import (
    DEFAULT_OUTPUT_ALLOWANCE_TOKENS,
    UNPRICED,
    CallCeiling,
    Crossing,
    Hold,
    crossing_refusal,
    lowering_refusal,
    unknown_refusal,
)
from azathoth.context import LineageRun, LineageStep, StepLineage
from tests.budgets.test_enforcement import COUNT, ROOT_RUN, STEP_ID, budget

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0164-cap-what-an-instance-spends-on-models.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0164-cap-what-an-instance-spends-on-models.md"
)

BUDGETS = ROOT / "src" / "azathoth" / "budgets" / "README.md"

CLI = ROOT / "src" / "azathoth" / "cli" / "README.md"

API = ROOT / "src" / "azathoth" / "api" / "README.md"

CHANGELOG = ROOT / "CHANGELOG.md"

MODEL = "provider-a/alpha"

CEILING = CallCeiling(prompt_tokens=1, output_tokens=4_096, cost_usd=0.0615)


def flat(
    path: Path,
) -> str:
    """Return a document with its lines joined, as prose reads across them."""

    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def placeheld(
    message: str,
) -> str:
    """Return a refusal with its step, model and root run as the docs write them."""

    return (
        message.replace(str(STEP_ID), "<STEP_ID>")
        .replace(MODEL, "<MODEL>")
        .replace(str(ROOT_RUN), "<ROOT_RUN_ID>")
    )


def step(
    given: float | None = None,
) -> StepLineage:
    """Return a step of a root run of COUNT, given a budget or not."""

    return StepLineage(
        step=LineageStep(workflow_id=COUNT, run_id=ROOT_RUN, step_id=STEP_ID, attempt=1),
        depth=0,
        root=LineageRun(workflow_id=COUNT, run_id=ROOT_RUN),
        budget_usd=given,
    )


def per_day_refusal() -> str:
    """Return the refusal a call past a budget per day fails with."""

    crossing = Crossing(budget=budget("day", 5.0), spent_usd=4.98, reserved_usd=0.005)

    return placeheld(crossing_refusal(MODEL, CEILING, crossing, step()))


def given_refusal() -> str:
    """Return the refusal a call past the budget its run was given fails with."""

    crossing = Crossing(budget=budget("run", 0.05), spent_usd=0.0, reserved_usd=0.0, given=True)

    return placeheld(crossing_refusal(MODEL, CEILING, crossing, step(0.05), ROOT_RUN))


def unpriced_refusal() -> str:
    """Return the refusal a call to an unpriced model fails with under a budget per run."""

    unknown = CallCeiling(
        prompt_tokens=1, output_tokens=4_096, cost_usd=None, unknown_because=UNPRICED
    )
    hold = Hold(budget=budget("run", 0.5), root_run_id=ROOT_RUN)

    return placeheld(unknown_refusal(MODEL, unknown, hold, step()))


def raising_refusal() -> str:
    """Return the refusal a run given more than the budget per run is refused with."""

    refused = lowering_refusal((budget("run", 0.1),), COUNT, 0.25)

    assert refused is not None

    return refused


def test_the_decision_is_accepted_indexed_and_amends_0104() -> None:
    assert "\n- Status: Accepted; amended by ADR 0175\n" in ADR.read_text(encoding="utf-8")
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")

    status = next(
        line
        for line in (ADRS / "0104-record-lineage-in-a-childs-initial-context.md")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.startswith("- Status:")
    )

    assert status.startswith("- Status: Accepted; amended by ADR 0105, ADR 0164")
    assert "This amends ADR 0104" in flat(ADR)


def test_the_decision_quotes_every_refusal_as_the_code_says_it() -> None:
    decision = ADR.read_text(encoding="utf-8")

    for refusal in (per_day_refusal(), unpriced_refusal(), raising_refusal(), given_refusal()):
        assert f"  {refusal}\n" in decision, refusal


def test_the_command_line_quotes_every_refusal_as_the_code_says_it() -> None:
    readme = CLI.read_text(encoding="utf-8")

    for refusal in (per_day_refusal(), unpriced_refusal(), raising_refusal(), given_refusal()):
        assert f"```text\n{refusal}\n```" in readme, refusal


def test_the_budgets_readme_quotes_the_refusal_and_links_the_decision() -> None:
    readme = BUDGETS.read_text(encoding="utf-8")

    assert f"```text\n{per_day_refusal()}\n```" in readme
    assert f"(../../../docs/adrs/{ADR.name})" in readme
    assert "`RESERVATION_SECONDS`, an hour" in flat(BUDGETS)


def test_the_docs_give_the_default_allowance_the_code_does() -> None:
    assert DEFAULT_OUTPUT_ALLOWANCE_TOKENS == 4_096
    assert "4,096 tokens until the operator sets it" in flat(ADR)
    assert "4096 until `budget set --output-allowance <TOKENS>` sets it" in flat(CLI)
    assert "the default, 4,096 tokens" in flat(API)


def test_the_changelog_says_what_budgets_hold_and_what_now_fails() -> None:
    entry = CHANGELOG.read_text(encoding="utf-8").split("\n## Unreleased\n", 1)[1]
    entry = re.sub(r"\s+", " ", entry.split("\n## ", 1)[0])

    assert "### Budgets" in entry
    assert f"[ADR 0164]({ADR_URL})" in entry
    assert "`azathoth workflow run --budget-usd <USD>`" in entry
    assert "`budget_exceeded`" in entry
    assert per_day_refusal().split(" Raise it", 1)[0] in entry
    assert (
        "Under any budget, a model with no price, or a prompt that shows an image or a "
        "document, is refused"
    ) in entry
