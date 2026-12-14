"""Tests that the guides say how long a model call may take, and how to change it."""

from pathlib import Path

import pytest

from azathoth.providers import (
    HOSTED_MODEL_TIMEOUT_SECONDS,
    MODEL_TIMEOUT_VARIABLE,
    ModelTimeoutError,
    model_timeout_seconds,
)
from azathoth.providers.model_timeouts import DISCOVERY_TIMEOUT_SECONDS

PROJECT_ROOT = Path(__file__).parents[2]

INSTALL = PROJECT_ROOT / "docs" / "install.md"

CONTAINER = PROJECT_ROOT / "docs" / "container.md"

PROVIDERS_README = PROJECT_ROOT / "src" / "azathoth" / "providers" / "README.md"

SECTION = "## Optional: Giving a Model Call Longer"

ANCHOR = "install.md#optional-giving-a-model-call-longer"


def text(
    path: Path,
) -> str:
    """Return a document's text."""

    return path.read_text(encoding="utf-8")


def flat(
    path: Path,
) -> str:
    """Return a document's text with its line breaks and runs of spaces made single spaces."""

    return " ".join(text(path).split())


def section(
    path: Path,
    heading: str,
) -> str:
    """Return the text under one heading, up to the next heading at its level or above."""

    document = text(path)
    start = document.index(f"{heading}\n")
    level = heading.split()[0]
    rest = document[start + len(heading) :]
    ends = [
        index
        for index in (rest.find(f"\n{'#' * size} ") for size in range(1, len(level) + 1))
        if index >= 0
    ]

    return " ".join(rest[: min(ends, default=len(rest))].split())


def test_the_numbers_the_guides_give_are_the_ones_azathoth_uses() -> None:
    assert HOSTED_MODEL_TIMEOUT_SECONDS == 600.0
    assert DISCOVERY_TIMEOUT_SECONDS == 30.0
    assert MODEL_TIMEOUT_VARIABLE == "AZATHOTH_MODEL_TIMEOUT_SECONDS"


def test_the_install_guide_says_how_long_a_call_may_take_and_how_to_change_it() -> None:
    guide = section(INSTALL, SECTION)

    for phrase in (
        "waits 600 seconds",
        "`AZATHOTH_MODEL_TIMEOUT_SECONDS`",
        'export AZATHOTH_MODEL_TIMEOUT_SECONDS="1200"',
        '$env:AZATHOTH_MODEL_TIMEOUT_SECONDS = "1200"',
        "never waits more than 30 seconds",
        "its local models document",
        "up to three times",
        "`run_workflow` 1.1.0",
        "`child_timeout_seconds`",
    ):
        assert phrase in guide, phrase


def test_the_install_guide_quotes_the_refusal_azathoth_gives() -> None:
    guide = section(INSTALL, SECTION)

    with pytest.raises(ModelTimeoutError) as refused:
        model_timeout_seconds({MODEL_TIMEOUT_VARIABLE: "ten"})

    assert str(refused.value) in guide


def test_each_new_terminal_sets_the_timeout_again() -> None:
    again = section(INSTALL, "## Each New Terminal")

    assert "`AZATHOTH_MODEL_TIMEOUT_SECONDS`" in again
    assert "#optional-giving-a-model-call-longer" in again


def test_the_container_guide_passes_the_timeout() -> None:
    guide = section(CONTAINER, "## 4. Pass Your Keys")

    assert "-e AZATHOTH_MODEL_TIMEOUT_SECONDS=1200" in guide
    assert ANCHOR in guide


@pytest.mark.parametrize("guide", ("openrouter.md", "ai-gateway.md", "bedrock.md"))
def test_the_providers_that_waited_less_say_how_to_wait_longer(
    guide: str,
) -> None:
    troubleshooting = section(PROJECT_ROOT / "docs" / guide, "## Troubleshooting")

    assert "times out" in troubleshooting
    assert f"]({ANCHOR})" in troubleshooting


def test_the_providers_readme_names_the_timeouts() -> None:
    readme = flat(PROVIDERS_README)

    for phrase in (
        "## Model Call Timeouts",
        "`model_timeout_seconds`",
        "`ModelTimeoutError`, a `ProviderSetupError`",
        "`HOSTED_MODEL_TIMEOUT_SECONDS`, 600",
        "`discovery_timeout_seconds`",
        "`provider_secrets` passes the variable",
    ):
        assert phrase in readme, phrase

    assert "a 30-second timeout, and raises" not in readme
