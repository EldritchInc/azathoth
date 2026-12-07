"""Tests that ADR 0162, the guides and the changelog say how spend is priced over time.

Each quotes what the code does: the prices document's version 2 as the
document reads it, the spend report's lines as `azathoth spend` prints
them, and the CSV's columns as it writes them.
"""

import json
import re
from pathlib import Path

from azathoth import api
from azathoth.providers import ModelPrices

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0162-price-spend-at-the-price-in-effect-when-each-call-ran.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0162-price-spend-at-the-price-in-effect-when-each-call-ran.md"
)

GUIDE = ROOT / "docs" / "model-prices.md"

CLI = ROOT / "src" / "azathoth" / "cli" / "README.md"

PROVIDERS = ROOT / "src" / "azathoth" / "providers" / "README.md"

CHANGELOG = ROOT / "CHANGELOG.md"


def flat(
    path: Path,
) -> str:
    """Return a document with its lines joined, as prose reads across them."""

    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def blocks(
    path: Path,
    language: str,
) -> list[str]:
    """Return a document's fenced blocks in one language."""

    return re.findall(rf"```{language}\n(.*?)```", path.read_text(encoding="utf-8"), re.DOTALL)


def test_the_decision_is_accepted_indexed_and_amends_the_two_it_says() -> None:
    assert "\n- Status: Accepted\n" in ADR.read_text(encoding="utf-8")
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")

    for amended in (
        "0132-spend-and-reports.md",
        "0146-prices-for-models-their-provider-does-not-price.md",
    ):
        status = next(
            line
            for line in (ADRS / amended).read_text(encoding="utf-8").splitlines()
            if line.startswith("- Status:")
        )

        assert status.endswith("amended by ADR 0162"), amended

    decision = flat(ADR)

    assert "This amends ADR 0132" in decision
    assert '`priced_by: "document"`' in decision
    assert "`estimated_then_usd` and `unpriced_then_calls`" in decision


def test_the_guides_version_2_document_is_one_azathoth_reads() -> None:
    (dated,) = [block for block in blocks(GUIDE, "json") if '"version": 2' in block]

    prices = ModelPrices.model_validate(json.loads(dated))

    assert len(prices.models["anthropic/claude-opus-5-5"]) == 2


def test_the_guide_says_how_dates_are_read_and_what_is_refused() -> None:
    guide = flat(GUIDE)

    for said in (
        "is its midnight in UTC",
        "says its offset",
        "Only a model's first price may name no `from`",
        "Between two prices, a model is unpriced.",
        "at every time",
        "that was not billed at the price in effect when it ran",
    ):
        assert said in guide, said


def test_the_command_lines_csv_example_has_every_column() -> None:
    (written,) = [block for block in blocks(CLI, "text") if block.startswith("period_start,")]

    assert written.splitlines()[0] == ",".join(api.SPEND_CSV_COLUMNS)
    assert all(line.count(",") == len(api.SPEND_CSV_COLUMNS) - 1 for line in written.splitlines())


def test_the_command_line_shows_a_report_at_prices_then() -> None:
    readme = CLI.read_text(encoding="utf-8")

    assert "Estimated At Prices Then: $4.500000\nUnpriced Calls At Prices Then: 0\n" in readme
    assert (
        "2026-11-18: $0.000000 billed, $9.000000 estimated, 1 call; "
        "at prices then $4.500000 estimated"
    ) in readme
    assert "(ADR 0162)" in readme


def test_the_providers_readme_names_the_price_history() -> None:
    readme = flat(PROVIDERS)

    for name in ("`PriceHistory.price_at(identifier, at)`", "`PriceInEffect`", "(ADR 0162)"):
        assert name in readme, name


def test_the_changelog_says_how_spend_is_priced_now() -> None:
    entry = CHANGELOG.read_text(encoding="utf-8").split("\n## Unreleased\n", 1)[1]
    entry = re.sub(r"\s+", " ", entry.split("\n## ", 1)[0])

    assert "### Prices Over Time" in entry
    assert f"[ADR 0162]({ADR_URL})" in entry
    assert "`estimated_then_usd` and `unpriced_then_calls`" in entry
    assert "a billed cost is never priced again" in entry
