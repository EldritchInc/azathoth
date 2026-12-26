"""Tests that ADR 0177, the READMEs and the changelog say how tool steps replay.

Each names what the code does: who may be replayable and the standard tools
that are, what a tool's key holds and what the wiki's tools read at, the
refusal when a step cannot replay, and what the report says of tool steps.
"""

import re
from pathlib import Path

from azathoth.api.models import ReplayedStep, WorkflowReplaySummary
from azathoth.tools.replay import TOOL_REPLAY_KEY_VERSION

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0177-replay-tool-steps.md"

ADR_URL = "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0177-replay-tool-steps.md"

README_LINK = "[ADR 0177](../../../docs/adrs/0177-replay-tool-steps.md)"

READMES = tuple(
    ROOT / "src" / "azathoth" / package / "README.md"
    for package in ("api", "cli", "workflows", "tools", "standard")
)

CHANGELOG = ROOT / "CHANGELOG.md"


def flat(
    path: Path,
) -> str:
    """Return a document with its lines joined, as prose reads across them."""

    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def unreleased() -> str:
    """Return the changelog's unreleased entry, its lines joined."""

    entry = CHANGELOG.read_text(encoding="utf-8").split("\n## Unreleased\n", 1)[1]

    return re.sub(r"\s+", " ", entry.split("\n## ", 1)[0])


def status(
    path: Path,
) -> str:
    """Return a record's status line."""

    return next(
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("- Status:")
    )


def test_the_decision_is_accepted_indexed_and_amends_0153() -> None:
    decision = flat(ADR)

    assert status(ADR) == "- Status: Accepted"
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")
    assert "This amends ADR 0153: a tool step may replay, when its tool is replayable." in (
        decision
    )
    assert status(ADRS / "0153-replaying-model-calls.md") == (
        "- Status: Accepted; amended by ADR 0172, ADR 0177"
    )


def test_the_decision_names_who_may_replay_and_the_key() -> None:
    decision = flat(ADR)

    for named in (
        "`replayable`",
        "`read`",
        "`wiki_read`",
        "`wiki_page`",
        "`wiki_recall`",
        "1.1.0",
        "`tool_replay_key`",
        "`replay_reads`",
        "`ToolStrategy.replay_key`",
        "`WorkflowGenerationError`",
        "`latest`",
        "`off`",
    ):
        assert named in decision, named

    assert TOOL_REPLAY_KEY_VERSION == 1


def test_the_decision_names_what_the_report_says_of_tool_steps() -> None:
    decision = flat(ADR)

    for field in ("kind", "saved_seconds"):
        assert field in ReplayedStep.model_fields
        assert f"`{field}`" in decision, field

    assert "tool_steps" in WorkflowReplaySummary.model_fields
    assert "`tool_steps`" in decision


def test_each_readme_links_the_decision() -> None:
    for readme in READMES:
        assert README_LINK in readme.read_text(encoding="utf-8"), readme


def test_the_changelog_says_how_tool_steps_replay_and_links_the_decision() -> None:
    entry = unreleased()

    assert f"[ADR 0177]({ADR_URL})" in entry
    assert "### Tool Replay" in CHANGELOG.read_text(encoding="utf-8")

    for named in (
        "`replayable`",
        "`tool implementation-show`",
        "`wiki_recall`",
        "`replay`",
        "`tool_replay_key`",
        "`workflow replays`",
        "`saved_seconds`",
        "`tool_steps`",
    ):
        assert named in entry, named
