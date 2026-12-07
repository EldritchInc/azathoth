"""Tests that ADR 0161, the READMEs and the changelog say what each step is given.

Each names what a step is given, in order, how a strategy declares what it
reads, and what a strategy that reads an undeclared event is told, exactly
as the runner says it.
"""

import asyncio
import re
from pathlib import Path
from uuid import UUID

from azathoth.context import Context
from azathoth.strategies import EventFieldStrategy, RequiredEventNotFoundError, StrategyMetadata

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0161-give-each-step-only-what-it-reads.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0161-give-each-step-only-what-it-reads.md"
)

READMES = tuple(
    ROOT / "src" / "azathoth" / package / "README.md"
    for package in ("workflows", "prompting", "strategies")
)

CHANGELOG = ROOT / "CHANGELOG.md"


def flat(
    text: str,
) -> str:
    """Return text with its lines joined, as prose reads across them."""

    return re.sub(r"\s+", " ", text)


def not_found() -> str:
    """Return what a strategy reading an event it did not declare is told."""

    reader = EventFieldStrategy(
        metadata=StrategyMetadata(
            id=UUID("c1610000-0000-4000-8000-000000000001"),
            name="reader",
            description="Read a note.",
            version="1.0.0",
        ),
        event_type="note.written",
        field_name="value",
    )

    try:
        asyncio.run(reader.run(Context()))
    except RequiredEventNotFoundError as error:
        return str(error)

    raise AssertionError("A missing event was found.")


def test_the_decision_is_accepted_indexed_and_amends_the_two_it_says() -> None:
    assert "\n- Status: Accepted\n" in ADR.read_text(encoding="utf-8")
    assert "(0161-give-each-step-only-what-it-reads.md)" in (ADRS / "README.md").read_text(
        encoding="utf-8"
    )

    for amended in (
        "0017-execute-workflows-by-dependency-layers.md",
        "0019-workflow-value-dataflow.md",
    ):
        status = next(
            line
            for line in (ADRS / amended).read_text(encoding="utf-8").splitlines()
            if line.startswith("- Status:")
        )

        assert status.endswith("ADR 0161"), amended

    assert "This amends ADR 0017" in flat(ADR.read_text(encoding="utf-8"))


def test_the_decision_says_what_a_step_is_given_and_is_told() -> None:
    decision = flat(ADR.read_text(encoding="utf-8"))

    assert (
        "It is given the run's initial context, then the latest event of each type its "
        "strategy declares, in the order the run recorded them, then the inputs bound for it."
    ) in decision
    assert f'"{not_found()}"' in decision
    assert "`context_reads`" in decision
    assert "`ReadsContext`" in decision


def test_each_readme_says_a_step_is_given_what_it_reads() -> None:
    for readme in READMES:
        text = flat(readme.read_text(encoding="utf-8"))

        assert "`context_reads`" in text, readme
        assert "(ADR 0161)" in text, readme


def test_the_changelog_says_what_changed_for_a_strategy_of_your_own() -> None:
    entry = CHANGELOG.read_text(encoding="utf-8").split("\n## Unreleased\n", 1)[1]
    entry = flat(entry.split("\n## ", 1)[0])

    assert f"[ADR 0161]({ADR_URL})" in entry
    assert "### Steps Given What They Read" in entry
    assert f'"{not_found()}"' in entry
