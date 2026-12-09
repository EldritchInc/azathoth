"""Tests for `azathoth wiki judge` and `azathoth wiki weigher` (ADR 0168).

`set` names a workflow and the models its runs may use, `show` says what
is named and `clear` names nothing, each printing what is named after.
"""

from pathlib import Path

import pytest

from azathoth import api
from azathoth.cli import main
from azathoth.cli.configuration import OPENROUTER_API_KEY_ENVIRONMENT_VARIABLE
from azathoth.providers import ModelModality, ProviderModel
from azathoth.revisions import AUTHOR_VARIABLE
from azathoth.wiki import WikiRole
from tests.api.test_invoke import promote
from tests.api.test_models import StaticDirectory
from tests.api.test_runs import COUNT_WORKFLOW_ID, MISSING_ID, stock
from tests.cli.test_catalog_on_a_remote import ALPHA, BETA
from tests.cli.test_workflow_run import configure_database
from tests.wiki.test_wiki_contracts import JUDGE_WORKFLOW_ID, WEIGHER_WORKFLOW_ID, fitting_workflow

JEV = ProviderModel(
    provider="openrouter",
    model="typesafe/jev",
    display_name="Jev",
    input_modalities=frozenset({ModelModality.TEXT}),
    output_modalities=frozenset({ModelModality.DECISION}),
)
"""A decision model the provider serves beside Alpha and Beta."""


def serve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Have the provider serve Alpha, Beta and Jev, here and on any remote in the same process."""

    def directory(*_: object, **__: object) -> StaticDirectory:
        return StaticDirectory("openrouter", (ALPHA, BETA, JEV))

    monkeypatch.setattr("azathoth.providers.integration.OpenRouterModelDirectory", directory)
    monkeypatch.setattr("azathoth.api.instance.model_directories", lambda _settings: (directory(),))
    monkeypatch.setenv(OPENROUTER_API_KEY_ENVIRONMENT_VARIABLE, "test-openrouter-key")


@pytest.fixture
def database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Path:
    """Point the command line at a database holding a judge, a weigher and the word count workflow.

    Its portfolio authorizes Alpha and Jev.
    """

    serve(monkeypatch)
    monkeypatch.setenv(AUTHOR_VARIABLE, "Eris")
    configured = configure_database(monkeypatch, tmp_path)
    configured.touch()
    monkeypatch.chdir(tmp_path)

    with api.open(configured) as instance:
        stock(instance)
        instance.workflows.import_document(fitting_workflow(WikiRole.JUDGE))
        instance.workflows.import_document(fitting_workflow(WikiRole.WEIGHER))
        instance.portfolio.add(ALPHA.identifier)
        instance.portfolio.add(JEV.identifier)

    return configured


def said(
    capsys: pytest.CaptureFixture[str],
    *arguments: str,
) -> tuple[int, str, str]:
    status = main(arguments)
    printed = capsys.readouterr()

    return status, printed.out, printed.err


def setting(
    role: str = "judge",
    *models: str,
) -> tuple[str, ...]:
    """Return the command naming the word count workflow to a role, by default with Alpha, Jev."""

    given = models or ("--judge-model", ALPHA.identifier, "--decision-model", JEV.identifier)

    named = JUDGE_WORKFLOW_ID if role == "judge" else WEIGHER_WORKFLOW_ID

    return ("wiki", role, "set", str(named), *given)


def test_a_role_is_named_shown_and_cleared(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "wiki", "judge", "show") == (0, "The wiki names no judge.\n", "")

    status, printed, _ = said(capsys, *setting())
    lines = printed.splitlines()

    assert status == 0
    assert lines[:3] == [
        f"Judge: workflow {JUDGE_WORKFLOW_ID}, not in production",
        f"Judge models: {ALPHA.identifier}",
        f"Decision models: {JEV.identifier}",
    ]
    assert lines[3].startswith("Named by Eris at 2")
    assert said(capsys, "wiki", "judge", "show")[1] == printed

    promote(str(database), JUDGE_WORKFLOW_ID)

    assert said(capsys, "wiki", "judge", "show")[1].splitlines()[0] == (
        f"Judge: workflow {JUDGE_WORKFLOW_ID}, revision 1 in production"
    )
    assert said(capsys, "wiki", "weigher", "show")[1] == "The wiki names no weigher.\n"
    assert said(capsys, "wiki", "judge", "clear") == (0, "The wiki names no judge.\n", "")
    assert said(capsys, "wiki", "judge", "clear") == (1, "", "The wiki names no judge.\n")


def test_a_weigher_names_several_models_of_each_kind(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(database) as instance:
        instance.portfolio.add(BETA.identifier)

    status, printed, _ = said(
        capsys,
        *setting(
            "weigher",
            "--judge-model",
            ALPHA.identifier,
            "--judge-model",
            BETA.identifier,
            "--decision-model",
            JEV.identifier,
        ),
    )

    assert status == 0
    assert printed.splitlines()[:2] == [
        f"Weigher: workflow {WEIGHER_WORKFLOW_ID}, not in production",
        f"Judge models: {ALPHA.identifier}, {BETA.identifier}",
    ]


def test_what_is_named_is_printed_as_the_service_apis_json(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(capsys, *setting())

    status, printed, _ = said(capsys, "wiki", "judge", "show", "--output", "json")
    shown = api.WikiWorkflowRole.model_validate_json(printed)

    assert status == 0
    assert shown.role == WikiRole.JUDGE
    assert shown.setting is not None and shown.setting.workflow_id == JUDGE_WORKFLOW_ID


@pytest.mark.parametrize(
    ("models", "refusal"),
    [
        (
            ("--judge-model", JEV.identifier, "--decision-model", JEV.identifier),
            f"{JEV.identifier!r} is a decision model; a judge model is a language model.",
        ),
        (
            ("--judge-model", ALPHA.identifier, "--decision-model", ALPHA.identifier),
            f"{ALPHA.identifier!r} is not a decision model.",
        ),
        (
            ("--judge-model", BETA.identifier, "--decision-model", JEV.identifier),
            f"Model {BETA.identifier!r} is not authorized.",
        ),
    ],
)
def test_a_role_naming_the_wrong_models_is_refused(
    database: Path,
    capsys: pytest.CaptureFixture[str],
    models: tuple[str, ...],
    refusal: str,
) -> None:
    assert said(capsys, *setting("judge", *models)) == (1, "", f"{refusal}\n")
    assert said(capsys, "wiki", "judge", "show")[1] == "The wiki names no judge.\n"


def test_a_workflow_that_does_not_fit_the_role_is_refused(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, printed, refused = said(
        capsys,
        "wiki",
        "judge",
        "set",
        str(COUNT_WORKFLOW_ID),
        "--judge-model",
        ALPHA.identifier,
        "--decision-model",
        JEV.identifier,
    )

    assert (status, printed) == (1, "")
    assert refused == (
        f"Workflow {COUNT_WORKFLOW_ID} does not fit a judge: it declares no input schema; "
        "a judge is given a JudgeInput; it declares no output schema; a judge returns a "
        "JudgeOutput.\n"
    )


def test_a_workflow_the_instance_does_not_hold_is_refused(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(
        capsys,
        "wiki",
        "judge",
        "set",
        str(MISSING_ID),
        "--judge-model",
        ALPHA.identifier,
        "--decision-model",
        JEV.identifier,
    ) == (1, "", f"Workflow {MISSING_ID} is not configured.\n")


def test_both_kinds_of_model_are_required_to_parse(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exited:
        main(("wiki", "judge", "set", str(JUDGE_WORKFLOW_ID), "--judge-model", ALPHA.identifier))

    assert exited.value.code == 2
    assert "--decision-model" in capsys.readouterr().err
