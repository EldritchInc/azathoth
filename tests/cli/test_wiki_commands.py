"""Tests for `azathoth wiki`: reading, submitting to and granting compartments of the wiki.

Each command asks the service API's `wiki`, so it reads every compartment,
of any label, as `read_wiki_evidence` does (ADR 0165).
"""

import json
import re
from datetime import datetime
from pathlib import Path
from uuid import UUID

import pytest

from azathoth import api
from azathoth.cli import main
from azathoth.persistence.repositories import open_repositories
from azathoth.revisions import AUTHOR_VARIABLE
from azathoth.wiki import (
    Claim,
    Subject,
    Submission,
    SubmissionKind,
    Verdict,
    VerdictDecision,
    WikiJudging,
    topic_scope,
)
from tests.cli.test_workflow_run import configure_database
from tests.wiki.test_wiki_shapes import JUDGE, SUBJECT, claim, evidence, short_lived
from tests.wiki.test_wiki_storage import ROUTE

TIME_PATTERN = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?\+00:00")

UUID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

MISSING = "c1650000-0000-4000-8000-0000000009ff"


@pytest.fixture
def database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Path:
    """Point the command line at an empty database, as Eris."""

    path = configure_database(monkeypatch, tmp_path)
    path.touch()
    monkeypatch.setenv(AUTHOR_VARIABLE, "Eris Discordia")
    monkeypatch.chdir(tmp_path)

    with api.open(path):
        pass

    return path


def said(
    capsys: pytest.CaptureFixture[str],
    *arguments: str,
) -> tuple[int, str, str]:
    """Run one command; return its status and what it printed, each time as <TIME>."""

    status = main(arguments)
    printed = capsys.readouterr()

    return status, TIME_PATTERN.sub("<TIME>", printed.out), printed.err


def write(
    name: str,
    submission: Submission,
) -> str:
    """Write a submission to a file in the working directory; return its name."""

    Path(name).write_text(submission.model_dump_json(), encoding="utf-8")

    return name


def introducing() -> Submission:
    """Return a submission introducing the route."""

    return Submission(subjects=(ROUTE,), claims=(claim(),), evidence=(evidence(),))


def submitted(
    capsys: pytest.CaptureFixture[str],
    submission: Submission,
) -> UUID:
    """Submit through the command line; return the submission's ID."""

    status, out, _ = said(capsys, "wiki", "submit", write("submission.json", submission))

    assert status == 0

    (found,) = UUID_PATTERN.findall(out)

    return UUID(found)


def decide(
    database: Path,
    submission_id: UUID,
    decision: Verdict,
    at: datetime | None = None,
) -> None:
    """Record the instance's judge's verdict on a submission."""

    WikiJudging(open_repositories(database).wiki).record_verdict(
        submission_id, decision, judge=JUDGE, now=at
    )


def accepting(
    kind: SubmissionKind = SubmissionKind.NEW_FACT,
) -> Verdict:
    return Verdict(decision=VerdictDecision.ACCEPT, kind=kind, judge=JUDGE)


# Submitting and reading


@pytest.mark.usefixtures("database")
def test_a_submission_waits_for_the_judge(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, out, err = said(capsys, "wiki", "submit", write("submission.json", introducing()))
    (submission_id,) = UUID_PATTERN.findall(out)

    assert (status, err) == (0, "")
    assert out == f"Submitted {submission_id}; it waits for the instance's judge.\n"
    assert said(capsys, "wiki", "receipt", submission_id) == (
        0,
        f"Submission: {submission_id}\nState: waiting\nSubmitted: <TIME>\n",
        "",
    )
    assert said(capsys, "wiki", "show", str(SUBJECT)) == (
        0,
        f"Subject: The way home from NetCost\nID: {SUBJECT}\nScope: the whole subject\n"
        "At: <TIME>\nStands: nothing\nSubmissions: 1 waiting\n",
        "",
    )


def test_what_stands_its_history_and_the_submissions_are_shown_once_accepted(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = submitted(capsys, introducing())
    decide(database, first, accepting())
    overlay = submitted(
        capsys,
        Submission(
            claims=(claim(lifetime=short_lived(hours=10_000)),),
            evidence=(evidence(),),
            kind=SubmissionKind.OVERLAY,
        ),
    )
    decide(database, overlay, accepting(SubmissionKind.OVERLAY))
    history = open_repositories(database).wiki.history(SUBJECT)
    base, covering = (entry.record.id for entry in history)

    assert said(capsys, "wiki", "show", str(SUBJECT)) == (
        0,
        f"Subject: The way home from NetCost\nID: {SUBJECT}\nScope: the whole subject\n"
        'At: <TIME>\nStands: {"route": "Neptune Ave"}\n'
        f"  Claim {covering}: overlay, accepted <TIME>, short-lived until <TIME> (stated), "
        f"in place of {base}\n"
        "  Veracity: accepted; not weighed; evidence 1 document, seen 2 times; "
        "last seen <TIME>\n"
        'Underneath: {"route": "Neptune Ave"}\n'
        f"  Claim {base}: new_fact, accepted <TIME>, timeless (stated)\n"
        "  Veracity: accepted; not weighed; evidence 1 document, seen 2 times; "
        "last seen <TIME>\n"
        "Submissions: 2 accepted\n",
        "",
    )
    assert said(capsys, "wiki", "history", str(SUBJECT)) == (
        0,
        "History of The way home from NetCost:\n"
        f'  {base} {{"route": "Neptune Ave"}}\n'
        "    new_fact, accepted <TIME>, timeless (stated)\n"
        f'  {covering} {{"route": "Neptune Ave"}}\n'
        "    overlay, accepted <TIME>, short-lived until <TIME> (stated)\n",
        "",
    )
    assert said(capsys, "wiki", "submissions", str(SUBJECT)) == (
        0,
        "Submissions of The way home from NetCost:\n"
        f"  {first}: accepted, submitted <TIME>, 1 claim, 1 item of evidence, "
        "its evidence seen up to 2 times\n"
        f"  {overlay}: accepted, submitted <TIME>, 1 claim, 1 item of evidence, as overlay, "
        "its evidence seen up to 2 times\n",
        "",
    )
    assert said(capsys, "wiki", "receipt", str(first)) == (
        0,
        f"Submission: {first}\nState: accepted\nSubmitted: <TIME>\nDecided: <TIME>\n"
        f"Judge: workflow {JUDGE.workflow_id}, revision 3\nAccepted As: new_fact\n",
        "",
    )
    assert said(capsys, "wiki", "subjects") == (
        0,
        f"Subjects:\n  {SUBJECT}  The way home from NetCost\n",
        "",
    )


def test_a_rejection_and_missing_evidence_say_why(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    rejected = submitted(capsys, introducing())
    decide(
        database,
        rejected,
        Verdict(decision=VerdictDecision.REJECT, reason="No one named the road.", judge=JUDGE),
    )
    short = submitted(
        capsys,
        Submission(subjects=(ROUTE,), claims=(claim(),), evidence=(evidence(source="source-18"),)),
    )
    decide(
        database,
        short,
        Verdict(
            decision=VerdictDecision.INSUFFICIENT,
            missing=("Which day?", "From where?"),
            judge=JUDGE,
        ),
    )

    assert said(capsys, "wiki", "receipt", str(rejected))[1].endswith(
        "Reason: No one named the road.\n"
    )
    assert said(capsys, "wiki", "receipt", str(short))[1].endswith(
        "Missing: Which day?; From where?\n"
    )


@pytest.mark.usefixtures("database")
def test_a_reading_prints_as_json_when_asked(
    capsys: pytest.CaptureFixture[str],
) -> None:
    submitted(capsys, introducing())

    status = main(("wiki", "show", str(SUBJECT), "--output", "json"))
    page = api.WikiPage.model_validate_json(capsys.readouterr().out)

    assert status == 0
    assert page.subject == ROUTE
    assert json.loads(page.model_dump_json())["sensitivity"] is None


@pytest.mark.usefixtures("database")
def test_a_restricted_reading_says_so(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, out, _ = said(
        capsys,
        "wiki",
        "submit",
        write("submission.json", introducing()),
        "--sensitivity",
        "restricted",
    )

    assert status == 0
    assert said(capsys, "wiki", "show", str(SUBJECT))[1].endswith(
        "Submissions: 1 waiting\nSensitivity: restricted\n"
    )


@pytest.mark.usefixtures("database")
def test_what_the_wiki_keeps_nothing_of_or_cannot_keep_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    Path("bad.json").write_text('{"claims": []}', encoding="utf-8")

    assert said(capsys, "wiki", "show", MISSING) == (
        1,
        "",
        f"The wiki keeps nothing of subject {MISSING}.\n",
    )
    assert said(capsys, "wiki", "receipt", MISSING) == (
        1,
        "",
        f"The wiki keeps no submission {MISSING}.\n",
    )
    assert said(capsys, "wiki", "submit", "bad.json")[0] == 1
    assert said(capsys, "wiki", "submit", "nowhere.json")[2].startswith(
        "Unable to read nowhere.json:"
    )


def test_a_submission_made_again_says_how_often(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = submitted(capsys, introducing())

    assert said(capsys, "wiki", "submit", "submission.json") == (
        0,
        f"Submitted {first} again; it has been made 2 times, and waits for the instance's judge.\n",
        "",
    )

    decide(database, first, accepting())

    assert said(capsys, "wiki", "submit", "submission.json") == (
        0,
        f"Submitted {first} again; it has been made 3 times, and was accepted.\n",
        "",
    )

    (base,) = (entry.record.id for entry in open_repositories(database).wiki.history(SUBJECT))

    assert said(capsys, "wiki", "submissions", str(SUBJECT))[1] == (
        "Submissions of The way home from NetCost:\n"
        f"  {first}: accepted, submitted <TIME>, 1 claim, 1 item of evidence, "
        "made 3 times, last <TIME>\n"
    )
    assert said(capsys, "wiki", "show", str(SUBJECT))[1].endswith(
        f"  Claim {base}: new_fact, accepted <TIME>, timeless (stated), made 3 times\n"
        "  Veracity: accepted; not weighed; evidence 1 document, seen 3 times; "
        "last seen <TIME>\n"
        "Submissions: 1 accepted\n"
    )
    assert (
        "    new_fact, accepted <TIME>, timeless (stated), made 3 times\n"
        in said(capsys, "wiki", "history", str(SUBJECT))[1]
    )
    assert "\nMade: 3 times\n" in said(capsys, "wiki", "receipt", str(first))[1]


@pytest.mark.usefixtures("database")
def test_evidence_seen_more_often_than_its_submission_was_made_says_so(
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = submitted(capsys, introducing())
    submitted(
        capsys,
        Submission(subjects=(ROUTE,), claims=(claim(scope="winter"),), evidence=(evidence(),)),
    )

    assert said(capsys, "wiki", "submissions", str(SUBJECT))[1].startswith(
        "Submissions of The way home from NetCost:\n"
        f"  {first}: waiting, submitted <TIME>, 1 claim, 1 item of evidence, "
        "its evidence seen up to 2 times\n"
    )


# Grants


@pytest.mark.usefixtures("database")
def test_a_compartment_is_granted_listed_and_revoked(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "wiki", "grants") == (0, "Grants: none\n", "")
    assert said(capsys, "wiki", "grant", "Alice", "family") == (
        0,
        "Granted Alice the compartment family.\n"
        "Grants:\n  Alice: family, by Eris Discordia, <TIME>\n",
        "",
    )
    said(capsys, "wiki", "grant", "Bob", "work")
    assert said(capsys, "wiki", "grants", "--principal", "Bob") == (
        0,
        "Grants:\n  Bob: work, by Eris Discordia, <TIME>\n",
        "",
    )
    assert said(capsys, "wiki", "revoke", "Alice", "family") == (
        0,
        "Revoked the compartment family from Alice.\nGrants: none\n",
        "",
    )
    assert said(capsys, "wiki", "revoke", "Alice", "family") == (
        1,
        "",
        "'Alice' holds no grant of 'family'.\n",
    )


# Pages and topics


@pytest.mark.usefixtures("database")
def test_a_page_and_a_topic_are_printed_from_their_claims(
    capsys: pytest.CaptureFixture[str],
    database: Path,
) -> None:
    commutes = Subject(id=UUID("c1670000-0000-4000-8000-000000000401"), name="Commutes")
    first = submitted(
        capsys,
        Submission(
            subjects=(ROUTE, commutes),
            claims=(
                claim(),
                Claim(
                    subject_id=SUBJECT,
                    scope=topic_scope(commutes.id),
                    value=True,
                    lifetime=claim().lifetime,
                    links_to=commutes.id,
                ),
            ),
            evidence=(evidence(),),
        ),
    )
    decide(database, first, accepting())
    made = [entry.record.id for entry in open_repositories(database).wiki.history(SUBJECT)]
    trusted = "accepted; not weighed; evidence 1 document, seen 1 time; last seen <TIME>"
    status, printed, err = said(capsys, "wiki", "page", str(SUBJECT))
    lines = printed.splitlines()

    assert (status, err) == (0, "")
    assert lines[:4] == [
        "The way home from NetCost",
        '  {"route": "Neptune Ave"}',
        "Topics: Commutes",
        "Veracity:",
    ]
    assert sorted(lines[4:]) == sorted(f"  {claim_id}: {trusted}" for claim_id in made)
    assert said(capsys, "wiki", "topic", str(commutes.id), "--depth", "2") == (
        0,
        "Topic: Commutes\nTopics it is in: none\nMembers:\n  1 The way home from NetCost\n",
        "",
    )
    assert said(capsys, "wiki", "page", MISSING) == (
        1,
        "",
        f"The wiki keeps nothing of subject {MISSING}.\n",
    )

    status = main(("wiki", "page", str(SUBJECT), "--output", "json"))
    shown = api.WikiSubjectPage.model_validate_json(capsys.readouterr().out)

    assert status == 0
    assert shown.page.subject == ROUTE
