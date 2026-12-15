"""Tests for `azathoth wiki recall` and `azathoth wiki embedding` (ADR 0170).

`recall` finds the subjects named or described as asked, read in every
compartment, and prints each with its summary and how far each claim may
be trusted. `embedding show` says which embedding model the wiki recalls
descriptions with, `set` names one served and authorized, and `clear`
names none, each printing what is named after.
"""

import json
from pathlib import Path

import pytest

from azathoth import api
from azathoth.cli import main
from azathoth.cli.configuration import OPENROUTER_API_KEY_ENVIRONMENT_VARIABLE
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import ModelModality, ProviderModel
from azathoth.revisions import AUTHOR_VARIABLE
from azathoth.wiki import RecallMethod, Submission, WikiJudging
from tests.api.test_models import StaticDirectory
from tests.cli.test_catalog_on_a_remote import ALPHA, BETA
from tests.cli.test_wiki_commands import TIME_PATTERN
from tests.cli.test_wiki_workflow_commands import JEV
from tests.cli.test_workflow_run import configure_database
from tests.wiki.test_wiki_shapes import JUDGE, claim, evidence, verdict
from tests.wiki.test_wiki_storage import PARK, ROUTE

WORDS = ProviderModel(
    provider="openrouter",
    model="example/words",
    display_name="Words",
    input_modalities=frozenset({ModelModality.TEXT}),
    output_modalities=frozenset({ModelModality.EMBEDDINGS}),
)
"""An embedding model the provider serves beside Alpha, Beta and Jev."""

UNAUTHORIZED = ProviderModel(
    provider="openrouter",
    model="example/unauthorized",
    display_name="Unauthorized",
    input_modalities=frozenset({ModelModality.TEXT}),
    output_modalities=frozenset({ModelModality.EMBEDDINGS}),
)
"""An embedding model the provider serves that the portfolio never authorizes."""


def serve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Have the provider serve Alpha, Beta, Jev and two embedding models, here and on a remote."""

    def directory(*_: object, **__: object) -> StaticDirectory:
        return StaticDirectory("openrouter", (ALPHA, BETA, JEV, WORDS, UNAUTHORIZED))

    monkeypatch.setattr("azathoth.providers.integration.OpenRouterModelDirectory", directory)
    monkeypatch.setattr("azathoth.api.instance.model_directories", lambda _settings: (directory(),))
    monkeypatch.setenv(OPENROUTER_API_KEY_ENVIRONMENT_VARIABLE, "test-openrouter-key")


def remember(
    instance: api.Azathoth,
    location: Path,
) -> None:
    """Keep the route and the park, each accepted."""

    for subject in (ROUTE, PARK):
        made = instance.wiki.submit(
            Submission(
                subjects=(subject,), claims=(claim(subject=subject.id),), evidence=(evidence(),)
            )
        )
        WikiJudging(open_repositories(location).wiki).record_verdict(
            made.receipt.submission_id, verdict(), judge=JUDGE
        )


@pytest.fixture
def database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Path:
    """Point the command line at a database keeping the route and the park, as Eris.

    Its portfolio authorizes Alpha and the Words embedding model.
    """

    serve(monkeypatch)
    monkeypatch.setenv(AUTHOR_VARIABLE, "Eris")
    configured = configure_database(monkeypatch, tmp_path)
    configured.touch()
    monkeypatch.chdir(tmp_path)

    with api.open(configured) as instance:
        instance.portfolio.add(ALPHA.identifier)
        instance.portfolio.add(WORDS.identifier)
        remember(instance, configured)

    return configured


def said(
    capsys: pytest.CaptureFixture[str],
    *arguments: str,
) -> tuple[int, str, str]:
    """Run one command; return its status and what it printed, each time as <TIME>."""

    status = main(arguments)
    printed = capsys.readouterr()

    return status, TIME_PATTERN.sub("<TIME>", printed.out), printed.err


TRUSTED = "accepted; not weighed; evidence 1 document, seen 2 times; last seen <TIME>"
"""How far each claim kept here may be trusted, as a recall prints it: both cite one document."""


# Recalling


@pytest.mark.usefixtures("database")
def test_a_name_recalls_its_subject_with_its_summary_and_veracity(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, printed, err = said(capsys, "wiki", "recall", "the PARK")
    lines = printed.splitlines()

    assert (status, err) == (0, "")
    assert lines[:4] == [
        'Recall: "the PARK", by name or alias',
        "Searched: subject names, aliases",
        "Revision 4 at <TIME>",
        "Matches: 1",
    ]
    assert lines[4:7] == [
        "  1. alias",
        "     Asser Levy Park",
        '       {"route": "Neptune Ave"}',
    ]
    assert lines[7] == "     Veracity:"
    assert lines[8].endswith(f": {TRUSTED}")
    assert len(lines) == 9


@pytest.mark.usefixtures("database")
def test_a_description_recalls_by_shared_words_best_first_and_says_when_cut(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, printed, _ = said(capsys, "wiki", "recall", "Levy Park off Neptune Ave")
    lines = printed.splitlines()

    assert status == 0
    assert lines[:4] == [
        'Recall: "Levy Park off Neptune Ave", by shared words',
        "Searched: subject names, aliases, page summaries",
        "Revision 4 at <TIME>",
        "Matches: 2",
    ]
    assert [line for line in lines if line.startswith("  ") and line[2].isdigit()] == [
        "  1. description, score 0.80",
        "  2. description, score 0.40",
    ]
    assert lines[5] == "     Asser Levy Park"

    status, printed, _ = said(capsys, "wiki", "recall", "Levy Park off Neptune Ave", "--limit", "1")

    assert status == 0
    assert printed.splitlines()[3] == "Matches: 1, cut at the limit"


@pytest.mark.usefixtures("database")
def test_nothing_found_says_what_was_searched(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "wiki", "recall", "Coney Island", "--at", "2026-12-08T13:00:00Z") == (
        0,
        'Recall: "Coney Island", by shared words\n'
        "Searched: subject names, aliases, page summaries\n"
        "Revision 4 at <TIME>\n"
        "Matches: none\n",
        "",
    )


@pytest.mark.usefixtures("database")
def test_a_recall_prints_as_json_when_asked(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = main(("wiki", "recall", "Asser Levy Park", "--output", "json"))
    shown = api.WikiRecall.model_validate_json(capsys.readouterr().out)

    assert status == 0
    assert shown.answer.method == RecallMethod.NAME
    assert [match.subject for match in shown.answer.matches] == [PARK]
    assert shown.sensitivity is None


@pytest.mark.usefixtures("database")
@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (("",), "A recall asks by 1 to 1000 characters.\n"),
        (("x" * 1001,), "A recall asks by 1 to 1000 characters.\n"),
        (("park", "--limit", "0"), "A recall answers with 1 to 50 subjects, not 0.\n"),
        (("park", "--limit", "51"), "A recall answers with 1 to 50 subjects, not 51.\n"),
    ],
)
def test_what_a_recall_cannot_ask_is_refused(
    capsys: pytest.CaptureFixture[str],
    arguments: tuple[str, ...],
    message: str,
) -> None:
    assert said(capsys, "wiki", "recall", *arguments) == (1, "", message)


# The embedding model


@pytest.mark.usefixtures("database")
def test_an_embedding_model_is_named_shown_and_cleared_and_every_naming_kept(
    capsys: pytest.CaptureFixture[str],
) -> None:
    unnamed = "The wiki names no embedding model; it recalls descriptions by shared words.\n"

    assert said(capsys, "wiki", "embedding", "show") == (0, unnamed, "")
    assert said(capsys, "wiki", "embedding", "set", WORDS.identifier) == (
        0,
        f"Embedding model: {WORDS.identifier}, named by Eris at <TIME>\n"
        f"History:\n  <TIME> {WORDS.identifier} by Eris\n",
        "",
    )
    assert said(capsys, "wiki", "embedding", "clear") == (
        0,
        f"{unnamed}History:\n  <TIME> {WORDS.identifier} by Eris\n  <TIME> cleared by Eris\n",
        "",
    )
    assert said(capsys, "wiki", "embedding", "clear") == (
        1,
        "",
        "The wiki names no embedding model.\n",
    )

    status = main(("wiki", "embedding", "show", "--output", "json"))
    shown = api.WikiEmbeddingModel.model_validate_json(capsys.readouterr().out)

    assert status == 0
    assert shown.setting is None
    assert [each.model for each in shown.history] == [WORDS.identifier, None]


@pytest.mark.usefixtures("database")
def test_only_an_authorized_embedding_model_served_now_is_named(
    capsys: pytest.CaptureFixture[str],
) -> None:
    refused = [
        said(capsys, "wiki", "embedding", "set", model)
        for model in (
            ALPHA.identifier,
            UNAUTHORIZED.identifier,
            "openrouter/example/missing",
            "words",
        )
    ]

    assert [(status, out) for status, out, _ in refused] == [(1, "")] * 4
    assert [err for _, _, err in refused] == [
        f"Model {ALPHA.identifier!r} is not an embedding model.\n",
        f"Model {UNAUTHORIZED.identifier!r} is not authorized.\n",
        "Model 'openrouter/example/missing' is not currently available.\n",
        "model: An embedding model is named provider/model, not 'words'.\n",
    ]

    status = main(("wiki", "embedding", "show", "--output", "json"))

    assert status == 0
    assert json.loads(capsys.readouterr().out) == {"setting": None, "history": []}
