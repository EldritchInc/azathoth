"""Tests that the guide, the READMEs and the changelog describe replaying model calls."""

from pathlib import Path

ROOT = Path(__file__).parents[2]

GUIDE = ROOT / "docs" / "replay.md"


def text(
    path: Path,
) -> str:
    """Return a document's text, its lines joined."""

    return " ".join(path.read_text(encoding="utf-8").split())


def test_the_guide_says_how_a_step_replays_and_what_replay_did() -> None:
    guide = text(GUIDE)

    for name in (
        '"replay": {"slots": 9, "scope": "model"}',
        "n/(slots+1)",
        "from 0 to 999",
        "A tool step never replays",
        "Production's answers only",
        "--replay latest",
        "`slots`",
        "`latest`",
        "`off`",
        "--bad",
        "azathoth workflow replays",
        "Stability: 11 of 12 agree (92%)",
        "(2 unpriced)",
        "`replayed_from`",
        "ADR 0153",
    ):
        assert name in guide, name


def test_the_readme_and_changelog_list_the_guide() -> None:
    link = "](https://github.com/EldritchInc/azathoth/blob/main/docs/replay.md)"

    assert link in text(ROOT / "README.md")
    assert link in text(ROOT / "CHANGELOG.md")


def test_the_package_readmes_describe_replay() -> None:
    workflows = text(ROOT / "src" / "azathoth" / "workflows" / "README.md")
    prompting = text(ROOT / "src" / "azathoth" / "prompting" / "README.md")

    for name in (
        "## Replaying Model Calls",
        "`RunReplay`",
        "`ReplayMode`",
        "`ReplayAnswerRepository`",
        "`recorded_answers`",
        "`evict_run`",
        "`replayed_from`",
        "schema version 10",
    ):
        assert name in workflows, name

    for name in (
        "## Replay Keys",
        "`prompt_replay_key`",
        "`decision_replay_key`",
        "`ReplaySettings`",
        "`REPLAY_KEY_VERSION`",
    ):
        assert name in prompting, name


def test_the_cli_and_api_readmes_describe_the_mode_and_the_report() -> None:
    cli = text(ROOT / "src" / "azathoth" / "cli" / "README.md")
    api = text(ROOT / "src" / "azathoth" / "api" / "README.md")

    assert "--replay slots|latest|off" in cli
    assert "replays <WORKFLOW_ID>" in cli
    assert 'replay="slots"' in api
    assert "`instance.runs.replays(workflow_id)`" in api
