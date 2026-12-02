"""Tests for `azathoth model providers`, here and on a remote (ADR 0154).

Here, a provider is on when this environment turns it on; on a remote,
when the remote's does. Every provider is listed with the variables that
turn it on and its guide, and no value a variable holds is ever printed.
"""

from pathlib import Path

import httpx
import pytest

from azathoth import api
from azathoth.cli import main
from azathoth.revisions import AUTHOR_VARIABLE
from tests.cli.test_remote_option import Reaching
from tests.cli.test_workflow_run import configure_database
from tests.remote.test_call_routes import ERIS, Served

URL = "http://remote.test"

TOKEN_VARIABLE = "AZATHOTH_ORIGIN_TOKEN"

GUIDES = "https://github.com/EldritchInc/azathoth/blob/main/docs/"

PROVIDER_VARIABLES = (
    "OPENROUTER_API_KEY",
    "AZATHOTH_BEDROCK",
    "AZATHOTH_BEDROCK_PRICING",
    "AWS_REGION",
    "AWS_DEFAULT_REGION",
    "AI_GATEWAY_API_KEY",
    "AZATHOTH_LOCAL_MODELS",
    "AZATHOTH_OLLAMA",
    "OLLAMA_HOST",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "MISTRAL_API_KEY",
    "XAI_API_KEY",
    "NANOGPT_API_KEY",
)


@pytest.fixture(autouse=True)
def no_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Start from an environment that turns no provider on."""

    for variable in PROVIDER_VARIABLES:
        monkeypatch.delenv(variable, raising=False)


def on(
    printed: str,
) -> list[str]:
    """Return the providers the listing says are on."""

    return [line.split()[0] for line in printed.splitlines() if line and line.split()[-1] == "on"]


def test_every_provider_is_listed_with_its_variables_and_guide(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_database(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-never-printed")

    assert main(["model", "providers"]) == 0

    printed = capsys.readouterr()

    assert printed.err == ""
    assert printed.out.startswith(
        "openrouter  on\n"
        "  Variables: OPENROUTER_API_KEY\n"
        f"  Guide: {GUIDES}openrouter.md\n"
        "\n"
        "bedrock     off\n"
        "  Variables: AZATHOTH_BEDROCK, AZATHOTH_BEDROCK_PRICING, AWS_REGION, "
        "AWS_DEFAULT_REGION\n"
        f"  Guide: {GUIDES}bedrock.md\n"
    )
    assert printed.out.endswith(
        f"nanogpt     off\n  Variables: NANOGPT_API_KEY\n  Guide: {GUIDES}nanogpt.md\n"
    )
    assert on(printed.out) == ["openrouter"]


def test_no_value_a_variable_holds_is_printed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_database(monkeypatch, tmp_path)
    held = {
        "AI_GATEWAY_API_KEY": "gw-never-printed",
        "AZATHOTH_OLLAMA": "1",
        "OLLAMA_HOST": "http://ollama.example.internal:11434",
    }

    for variable, value in held.items():
        monkeypatch.setenv(variable, value)

    assert main(["model", "providers"]) == 0

    printed = capsys.readouterr().out

    assert on(printed) == ["ai-gateway", "ollama"]
    assert "gw-never-printed" not in printed
    assert "ollama.example.internal" not in printed


def test_with_no_provider_turned_on_every_one_is_off(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_database(monkeypatch, tmp_path)

    assert main(["model", "providers"]) == 0
    assert on(capsys.readouterr().out) == []


def test_on_a_remote_the_remotes_providers_are_listed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    here = configure_database(monkeypatch, tmp_path)
    here.touch()

    with api.open(here) as instance:
        instance.remotes.add("origin", URL, token_variable=TOKEN_VARIABLE)

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-here")
    monkeypatch.setenv(AUTHOR_VARIABLE, ERIS.name)
    monkeypatch.setenv(TOKEN_VARIABLE, "azr_origin")
    monkeypatch.setattr(
        httpx,
        "Client",
        Reaching(
            Served(
                tmp_path / "remote.db",
                principal=ERIS,
                providers=api.ProviderSettings.from_environment({"AZATHOTH_OLLAMA": "1"}),
            )
        ),
    )

    assert main(["model", "providers"]) == 0

    printed_here = capsys.readouterr().out

    assert main(["model", "providers", "--remote", "origin"]) == 0

    printed_there = capsys.readouterr().out

    assert on(printed_here) == ["openrouter"]
    assert on(printed_there) == ["ollama"]
    assert printed_there.replace(" on\n", " off\n") == printed_here.replace(" on\n", " off\n")
