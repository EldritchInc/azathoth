"""Tests that `azathoth wiki` says the same here and on a remote (ADRs 0140, 0165, 0169, 0170).

A script of wiki commands runs twice from one start, here over one database
and on a remote serving a copy of it, and each step must print the same
there as here, once the times it recorded, and the IDs only one side made,
are set aside.
"""

import shutil
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import httpx
import pytest

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from azathoth.revisions import AUTHOR_VARIABLE
from azathoth.wiki import Submission, WikiJudging, WikiRole
from tests.api.test_invoke import promote
from tests.api.test_runs import COUNT_WORKFLOW_ID, stock
from tests.api.test_wiki import submission as introducing
from tests.cli.test_catalog_on_a_remote import ALPHA
from tests.cli.test_every_command_on_a_remote import TOKEN_VARIABLE, URL, comparable, said
from tests.cli.test_remote_option import Reaching
from tests.cli.test_wiki_recall_commands import WORDS, serve
from tests.cli.test_wiki_workflow_commands import JEV
from tests.cli.test_workflow_run import configure_database
from tests.remote.test_call_routes import ERIS, Served
from tests.wiki.test_wiki_contracts import JUDGE_WORKFLOW_ID, WEIGHER_WORKFLOW_ID, fitting_workflow
from tests.wiki.test_wiki_shapes import JUDGE, SUBJECT, claim, evidence, verdict

MISSING = "c1650000-0000-4000-8000-0000000009fe"


@pytest.fixture
def started(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[tuple[UUID, UUID]]:
    """Hold an accepted submission, one waiting and a grant here, copy them to a remote `origin`.

    The instance holds a judge and a weigher, both in production, and the
    word count workflow; the providers here and at the remote serve Alpha,
    Beta, Jev and the Words embedding model, and the portfolio authorizes
    Alpha, Jev and Words. Return the accepted submission's ID and the
    waiting one's.
    """

    serve(monkeypatch)
    monkeypatch.setenv(AUTHOR_VARIABLE, ERIS.name)
    here = configure_database(monkeypatch, tmp_path)
    here.touch()
    monkeypatch.chdir(tmp_path)

    with api.open(here) as instance:
        accepted = instance.wiki.submit(introducing()).receipt.submission_id
        instance.wiki.grant("Bob", "work")
        stock(instance)
        instance.workflows.import_document(fitting_workflow(WikiRole.JUDGE))
        instance.workflows.import_document(fitting_workflow(WikiRole.WEIGHER))
        instance.portfolio.add(ALPHA.identifier)
        instance.portfolio.add(JEV.identifier)
        instance.portfolio.add(WORDS.identifier)
        instance.remotes.add("origin", URL, token_variable=TOKEN_VARIABLE)

    WikiJudging(open_repositories(here).wiki).record_verdict(accepted, verdict(), judge=JUDGE)
    promote(str(here), JUDGE_WORKFLOW_ID)
    promote(str(here), WEIGHER_WORKFLOW_ID)

    with api.open(here) as instance:
        waiting = instance.wiki.submit(
            Submission(claims=(claim(scope="spring"),), evidence=(evidence(),))
        ).receipt.submission_id

    Path("submission.json").write_text(
        Submission(claims=(claim(scope="winter"),), evidence=(evidence(),)).model_dump_json(),
        encoding="utf-8",
    )
    Path("bad.json").write_text('{"claims": []}', encoding="utf-8")

    there = tmp_path / "remote.db"
    shutil.copyfile(here, there)
    monkeypatch.setenv(TOKEN_VARIABLE, "azr_origin")
    monkeypatch.setattr(httpx, "Client", Reaching(Served(there, principal=ERIS)))

    yield accepted, waiting


def script(
    accepted: UUID,
    waiting: UUID,
) -> list[tuple[str, ...]]:
    """Return the script both sides run, each step one command."""

    subject, judge, weigher = str(SUBJECT), str(JUDGE_WORKFLOW_ID), str(WEIGHER_WORKFLOW_ID)
    models = ("--judge-model", ALPHA.identifier, "--decision-model", JEV.identifier)

    return [
        ("wiki", "subjects"),
        ("wiki", "subjects", "--output", "json"),
        ("wiki", "show", subject),
        ("wiki", "show", subject, "--output", "json"),
        ("wiki", "show", subject, "--scope", "winter", "--at", "2026-12-08T13:00:00Z"),
        ("wiki", "show", MISSING),
        ("wiki", "history", subject),
        ("wiki", "submissions", subject),
        ("wiki", "page", subject),
        ("wiki", "page", subject, "--output", "json"),
        ("wiki", "page", MISSING),
        ("wiki", "topic", subject, "--depth", "2"),
        ("wiki", "topic", subject, "--depth", "9"),
        ("wiki", "recall", "The way home from NetCost"),
        ("wiki", "recall", "Neptune Ave", "--at", "2026-12-08T13:00:00Z", "--output", "json"),
        ("wiki", "recall", "Coney Island", "--limit", "1"),
        ("wiki", "recall", "Neptune Ave", "--limit", "0"),
        ("wiki", "embedding", "show"),
        ("wiki", "embedding", "set", WORDS.identifier),
        ("wiki", "embedding", "set", ALPHA.identifier),
        ("wiki", "embedding", "show", "--output", "json"),
        ("wiki", "embedding", "clear"),
        ("wiki", "embedding", "clear"),
        ("wiki", "embedding", "show"),
        ("wiki", "receipt", str(accepted)),
        ("wiki", "receipt", str(accepted), "--output", "json"),
        ("wiki", "receipt", str(accepted), "--no-reasons"),
        ("wiki", "receipt", str(accepted), "--no-reasons", "--output", "json"),
        ("wiki", "receipt", MISSING),
        ("wiki", "submit", "submission.json"),
        ("wiki", "submit", "bad.json"),
        ("wiki", "submissions", subject),
        ("wiki", "grants"),
        ("wiki", "grant", "Alice", "family"),
        ("wiki", "grant", "Alice", ""),
        ("wiki", "grants", "--principal", "Alice", "--output", "json"),
        ("wiki", "revoke", "Alice", "family"),
        ("wiki", "revoke", "Alice", "family"),
        ("wiki", "judge", "show"),
        ("wiki", "judge", "set", judge, *models),
        ("wiki", "judge", "set", judge, "--judge-model", JEV.identifier, *models[2:]),
        ("wiki", "judge", "set", MISSING, *models),
        ("wiki", "judge", "set", str(COUNT_WORKFLOW_ID), *models),
        ("wiki", "judge", "show", "--output", "json"),
        ("wiki", "judge", "waiting"),
        ("wiki", "judge", "run", "--limit", "1"),
        ("wiki", "judge", "run", "--limit", "0"),
        ("wiki", "judge", "run", "--output", "json"),
        ("wiki", "judge", "waiting", "--output", "json"),
        ("wiki", "judge", "run"),
        ("wiki", "receipt", str(waiting)),
        ("wiki", "judge", "waiting", "--retry", "--limit", "1"),
        ("wiki", "weigher", "set", weigher, *models),
        ("wiki", "weigher", "waiting"),
        ("wiki", "weigher", "run", "--limit", "1"),
        ("wiki", "weigher", "run", "--limit", "0"),
        ("wiki", "weigher", "run", "--output", "json"),
        ("wiki", "weigher", "waiting", "--retry", "--output", "json"),
        ("wiki", "weigher", "show"),
        ("wiki", "weigher", "clear"),
        ("wiki", "weigher", "clear"),
        ("wiki", "weigher", "show", "--output", "json"),
        ("wiki", "judge", "clear"),
    ]


def test_every_wiki_command_says_the_same_here_and_on_a_remote(
    started: tuple[UUID, UUID],
    capsys: pytest.CaptureFixture[str],
) -> None:
    steps = script(*started)
    here = [said(capsys, *step) for step in steps]
    there = [said(capsys, *step, "--remote", "origin") for step in steps]

    for step, step_here, step_there in zip(steps, here, there, strict=True):
        compared_here, compared_there = comparable(step_here, step_there)

        assert compared_there == compared_here, step

    failed = [step for step, (status, _, _) in zip(steps, here, strict=True) if status != 0]

    assert failed == [
        ("wiki", "show", MISSING),
        ("wiki", "page", MISSING),
        ("wiki", "topic", str(SUBJECT), "--depth", "9"),
        ("wiki", "recall", "Neptune Ave", "--limit", "0"),
        ("wiki", "embedding", "set", ALPHA.identifier),
        ("wiki", "embedding", "clear"),
        ("wiki", "receipt", MISSING),
        ("wiki", "submit", "bad.json"),
        ("wiki", "grant", "Alice", ""),
        ("wiki", "revoke", "Alice", "family"),
        ("wiki", "judge", "set", str(JUDGE_WORKFLOW_ID), "--judge-model", JEV.identifier)
        + ("--decision-model", JEV.identifier),
        ("wiki", "judge", "set", MISSING, "--judge-model", ALPHA.identifier)
        + ("--decision-model", JEV.identifier),
        ("wiki", "judge", "set", str(COUNT_WORKFLOW_ID), "--judge-model", ALPHA.identifier)
        + ("--decision-model", JEV.identifier),
        ("wiki", "judge", "run", "--limit", "0"),
        ("wiki", "weigher", "run", "--limit", "0"),
        ("wiki", "weigher", "clear"),
    ]
