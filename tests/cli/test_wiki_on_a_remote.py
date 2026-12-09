"""Tests that `azathoth wiki` says the same here and on a remote (ADRs 0140 and 0165).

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
from azathoth.wiki import Submission, WikiJudging
from tests.api.test_wiki import submission as introducing
from tests.cli.test_every_command_on_a_remote import TOKEN_VARIABLE, URL, comparable, said
from tests.cli.test_remote_option import Reaching
from tests.cli.test_workflow_run import configure_database
from tests.remote.test_call_routes import ERIS, Served
from tests.wiki.test_wiki_shapes import JUDGE, SUBJECT, claim, evidence, verdict

MISSING = "c1650000-0000-4000-8000-0000000009fe"


@pytest.fixture
def started(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[UUID]:
    """Hold an accepted submission and a grant here, copy them to a remote, and name it `origin`.

    Return the accepted submission's ID.
    """

    monkeypatch.setenv(AUTHOR_VARIABLE, ERIS.name)
    here = configure_database(monkeypatch, tmp_path)
    here.touch()
    monkeypatch.chdir(tmp_path)

    with api.open(here) as instance:
        accepted = instance.wiki.submit(introducing()).receipt.submission_id
        instance.wiki.grant("Bob", "work")
        instance.remotes.add("origin", URL, token_variable=TOKEN_VARIABLE)

    WikiJudging(open_repositories(here).wiki).record_verdict(accepted, verdict(), judge=JUDGE)

    Path("submission.json").write_text(
        Submission(claims=(claim(scope="winter"),), evidence=(evidence(),)).model_dump_json(),
        encoding="utf-8",
    )
    Path("bad.json").write_text('{"claims": []}', encoding="utf-8")

    there = tmp_path / "remote.db"
    shutil.copyfile(here, there)
    monkeypatch.setenv(TOKEN_VARIABLE, "azr_origin")
    monkeypatch.setattr(httpx, "Client", Reaching(Served(there, principal=ERIS)))

    yield accepted


def script(
    accepted: UUID,
) -> list[tuple[str, ...]]:
    """Return the script both sides run, each step one command."""

    subject = str(SUBJECT)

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
        ("wiki", "receipt", str(accepted)),
        ("wiki", "receipt", str(accepted), "--output", "json"),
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
    ]


def test_every_wiki_command_says_the_same_here_and_on_a_remote(
    started: UUID,
    capsys: pytest.CaptureFixture[str],
) -> None:
    steps = script(started)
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
        ("wiki", "receipt", MISSING),
        ("wiki", "submit", "bad.json"),
        ("wiki", "grant", "Alice", ""),
        ("wiki", "revoke", "Alice", "family"),
    ]
