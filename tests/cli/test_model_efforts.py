"""Tests that the command line and the service API say which efforts a model takes (ADR 0152).

`model show` names a model's efforts, from least to most; `model list` marks
a model that takes any; both say the same here and on a remote. A step's
details name the effort its model was asked for.
"""

import shutil
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from azathoth import api
from azathoth.api.running import _step_detail
from azathoth.cli import main
from azathoth.cli.configuration import OPENROUTER_API_KEY_ENVIRONMENT_VARIABLE
from azathoth.cli.rendering.runs import render_workflow_run
from azathoth.providers import ModelEffort, ProviderModel
from azathoth.revisions import AUTHOR_VARIABLE
from tests.api.test_models import StaticDirectory
from tests.cli.test_remote_option import Reaching
from tests.cli.test_workflow_run import configure_database
from tests.remote.test_call_routes import ERIS, Served
from tests.workflows import test_spend_ledger as spend
from tests.workflows.test_effort_variants import CallingAtEffort

URL = "http://remote.test"

TOKEN_VARIABLE = "AZATHOTH_ORIGIN_TOKEN"

THINKER = ProviderModel(
    provider="openrouter",
    model="example/thinker",
    display_name="Thinker",
    efforts=frozenset({ModelEffort.HIGH, ModelEffort.LOW}),
)

PLAIN = ProviderModel(provider="openrouter", model="example/plain", display_name="Plain")


@pytest.fixture
def served(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[None]:
    """Serve Thinker and Plain here, and at a remote named `origin` over a copy of the database."""

    here = configure_database(monkeypatch, tmp_path)
    here.touch()

    with api.open(here) as instance:
        instance.remotes.add("origin", URL, token_variable=TOKEN_VARIABLE)

    there = tmp_path / "remote.db"
    shutil.copyfile(here, there)

    def directory(*_: object, **__: object) -> StaticDirectory:
        return StaticDirectory("openrouter", (THINKER, PLAIN))

    monkeypatch.setattr("azathoth.providers.integration.OpenRouterModelDirectory", directory)
    monkeypatch.setattr("azathoth.api.instance.model_directories", lambda _settings: (directory(),))
    monkeypatch.setenv(OPENROUTER_API_KEY_ENVIRONMENT_VARIABLE, "test-openrouter-key")
    monkeypatch.setenv(AUTHOR_VARIABLE, ERIS.name)
    monkeypatch.setenv(TOKEN_VARIABLE, "azr_origin")
    monkeypatch.setattr(httpx, "Client", Reaching(Served(there, principal=ERIS)))

    yield


def said(
    capsys: pytest.CaptureFixture[str],
    *arguments: str,
) -> str:
    assert main(arguments) == 0

    return capsys.readouterr().out


def test_model_show_names_a_models_efforts_from_least_to_most_here_and_there(
    served: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    here = said(capsys, "model", "show", THINKER.identifier)
    there = said(capsys, "model", "show", THINKER.identifier, "--remote", "origin")

    assert "Capabilities: none\nEfforts: low, high\nContext Window:" in here
    assert there == here
    assert "Efforts: none\n" in said(capsys, "model", "show", PLAIN.identifier)


def test_model_list_marks_a_model_that_takes_efforts_here_and_there(
    served: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    here = said(capsys, "model", "list")
    there = said(capsys, "model", "list", "--remote", "origin")

    assert here.splitlines() == [
        "openrouter/example/thinker  Thinker  [efforts: low, high]",
        "openrouter/example/plain  Plain",
    ]
    assert there == here


def test_the_service_api_lists_a_models_efforts_from_least_to_most(
    served: None,
    tmp_path: Path,
) -> None:
    with api.open(tmp_path / "azathoth.db") as instance:
        models = {model.identifier: model for model in instance.models.list()}

    assert models[THINKER.identifier].efforts == ("low", "high")
    assert models[PLAIN.identifier].efforts == ()


def test_a_steps_details_name_the_effort_its_model_was_asked_for() -> None:
    run = spend.one_run(CallingAtEffort(0.25, model="acme/small"))
    plain = spend.one_run(spend.Calling(0.25, model="acme/small"))
    detail = _step_detail(run.steps[0])

    assert "Model: acme/small\nEffort: low\n" in render_workflow_run(run)
    assert "Effort:" not in render_workflow_run(plain)
    assert detail.metrics is not None
    assert detail.metrics.effort == "low"
    assert _step_detail(plain.steps[0]).metrics is not None
    assert _step_detail(plain.steps[0]).model_dump()["metrics"]["effort"] is None
