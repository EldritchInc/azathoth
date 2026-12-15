"""Tests for `azathoth wiki judge` and `wiki weigher`, `run` and `waiting` (ADR 0169).

`run` runs the judge the wiki names on what waits and prints what it did:
the verdicts kept, the runs that came to no verdict, what this judge
revision skipped, why it stopped and how much still waits. `wiki weigher
run` does the same for the weigher and the claims due a weight. `waiting`
says what a pass would run next, running nothing, and `wiki receipt` lists
a submission's attempts, and withholds its verdict given `--no-reasons`.
"""

import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import DeterministicLanguageModel, LanguageModelRegistry
from azathoth.wiki import CONTRACT_SCHEMAS, SubmissionKind, WikiJudging, WikiRole
from tests.api.test_check import document, fixed_to
from tests.api.test_invoke import promote
from tests.api.test_restricted_runs import context_step
from tests.api.test_wiki_judging import ACCEPT, submitted
from tests.api.test_wiki_weighing import WEIGHT
from tests.cli.test_catalog_on_a_remote import ALPHA
from tests.cli.test_wiki_workflow_commands import JEV, database, said
from tests.wiki.test_wiki_contracts import JUDGE_WORKFLOW_ID, WEIGHER_WORKFLOW_ID
from tests.wiki.test_wiki_shapes import JUDGE, SUBJECT, verdict

__all__ = ["database"]

ANSWERING_ID = UUID("c1680000-0000-4000-8000-000000000601")
"""A judge whose one step asks Alpha for its verdict."""

WEIGHING_ID = UUID("c1680000-0000-4000-8000-000000000602")
"""A weigher whose one step asks Alpha for its weight."""


def answering(
    role: WikiRole = WikiRole.JUDGE,
) -> dict[str, Any]:
    """Return a workflow of the role whose one step asks Alpha for its answer as JSON."""

    step = context_step(fixed_to(ALPHA.identifier))
    specification = step["specification"]

    assert isinstance(specification, dict)

    specification["output_format"] = "json"
    made: dict[str, Any] = document(step)
    made["metadata"]["id"] = str(ANSWERING_ID if role == WikiRole.JUDGE else WEIGHING_ID)
    made["input_schema"] = CONTRACT_SCHEMAS[role]["input"]
    made["output_schema"] = CONTRACT_SCHEMAS[role]["output"]

    return made


@pytest.fixture
def judging(
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """Have Alpha accept whatever it is asked, and hold a judge asking it; return the database."""

    monkeypatch.setattr(
        "azathoth.api.instance.language_models",
        lambda _settings, _models: LanguageModelRegistry(
            {
                ALPHA.identifier: DeterministicLanguageModel(
                    provider=ALPHA.provider, model=ALPHA.model, response_text=ACCEPT
                )
            }
        ),
    )

    with api.open(database) as instance:
        instance.workflows.import_document(answering())

    return database


def named(
    capsys: pytest.CaptureFixture[str],
    database: Path,
    workflow_id: UUID,
    *,
    role: str = "judge",
) -> None:
    """Name a workflow to a role, by default the judge, with Alpha and Jev, and promote it."""

    status, _, err = said(
        capsys,
        "wiki",
        role,
        "set",
        str(workflow_id),
        "--judge-model",
        ALPHA.identifier,
        "--decision-model",
        JEV.identifier,
    )

    assert status == 0, err

    promote(str(database), workflow_id)


def waiting_on(
    database: Path,
    *saying: str,
) -> list[UUID]:
    """Submit a claim on evidence saying each thing, each in a scope of its own; return them."""

    with api.open(database) as instance:
        return [
            submitted(instance, said, scope=f"scope-{index}") for index, said in enumerate(saying)
        ]


# Running the judge


def test_a_pass_prints_each_verdict_with_its_run(
    judging: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    named(capsys, judging, ANSWERING_ID)
    first, second = waiting_on(judging, "Take Neptune Ave.", "Ocean Pkwy in winter.")

    status, printed, err = said(capsys, "wiki", "judge", "run")
    lines = printed.splitlines()

    assert (status, err) == (0, "")
    assert lines[0] == "Judged: 2"
    assert lines[1].startswith(f"  {first}: accepted, run ")
    assert lines[2].startswith(f"  {second}: accepted, run ")
    assert lines[3:] == ["Still waiting: 0"]
    assert said(capsys, "wiki", "receipt", str(first))[1].splitlines()[1] == "State: accepted"


def test_a_limit_judges_that_many_and_json_is_the_service_apis(
    judging: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    named(capsys, judging, ANSWERING_ID)
    first, _ = waiting_on(judging, "Take Neptune Ave.", "Ocean Pkwy in winter.")

    status, printed, _ = said(capsys, "wiki", "judge", "run", "--limit", "1", "--output", "json")
    passed = api.WikiJudgingPass.model_validate(json.loads(printed))

    assert status == 0
    assert [each.submission_id for each in passed.judged] == [first]
    assert passed.waiting == 1


def test_a_run_that_comes_to_no_verdict_is_listed_skipped_after_and_retried_when_asked(
    judging: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    named(capsys, judging, JUDGE_WORKFLOW_ID)
    (waiting,) = waiting_on(judging, "Take Neptune Ave.")

    status, printed, _ = said(capsys, "wiki", "judge", "run")
    lines = printed.splitlines()

    assert status == 0
    assert lines[:2] == ["Judged: 0", "No verdict: 1"]
    assert lines[2].startswith(f"  {waiting}: failed, attempt 1, run ")
    assert lines[3:] == ["Still waiting: 1"]

    assert said(capsys, "wiki", "judge", "run")[1].splitlines() == [
        "Judged: 0",
        "Skipped: 1, which this judge revision could not judge before; --retry tries them again",
        f"  {waiting}",
        "Still waiting: 1",
    ]

    retried = said(capsys, "wiki", "judge", "run", "--retry")[1].splitlines()

    assert retried[2].startswith(f"  {waiting}: failed, attempt 2, run ")


def test_a_pass_lists_what_it_made_again_to_be_judged_again(
    judging: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(judging) as instance:
        base = submitted(instance, "Take Neptune Ave.")
        leaning = submitted(instance, "Ocean Pkwy in winter.", scope="winter")
        correction = submitted(instance, "Neptune Ave is closed.")

    wiki = open_repositories(str(judging)).wiki
    decided = WikiJudging(wiki)
    decided.record_verdict(base, verdict(), judge=JUDGE)
    (base_claim,) = [
        history.record.id
        for history in wiki.history(SUBJECT)
        if history.record.submission_id == base
    ]
    decided.record_verdict(leaning, verdict(rests_on=(base_claim,)), judge=JUDGE)
    decided.record_verdict(correction, verdict(kind=SubmissionKind.CORRECTION), judge=JUDGE)
    named(capsys, judging, ANSWERING_ID)

    lines = said(capsys, "wiki", "judge", "run")[1].splitlines()

    assert lines[:2] == ["Judged: 0", "To judge again: 1"]
    assert lines[2].endswith(f" judges {leaning} again: claim {base_claim} superseded")
    assert lines[3:] == ["Still waiting: 1"]

    again = lines[2].split()[0]
    judged = said(capsys, "wiki", "judge", "run")[1].splitlines()

    assert judged[0] == "Judged: 1"
    assert judged[1].startswith(f"  {again}: accepted, run ")
    assert judged[2:] == ["Still waiting: 0"]


def test_what_is_under_review_is_flagged_with_why(
    judging: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(judging) as instance:
        base = submitted(instance, "Take Neptune Ave.")
        leaning = submitted(instance, "Ocean Pkwy in winter.", scope="winter")
        correction = submitted(instance, "Neptune Ave is closed.")

    wiki = open_repositories(str(judging)).wiki
    decided = WikiJudging(wiki)
    decided.record_verdict(base, verdict(), judge=JUDGE)
    (base_claim,) = [
        history.record.id
        for history in wiki.history(SUBJECT)
        if history.record.submission_id == base
    ]
    decided.record_verdict(leaning, verdict(rests_on=(base_claim,)), judge=JUDGE)
    (old,) = [
        history.record.id
        for history in wiki.history(SUBJECT)
        if history.record.submission_id == leaning
    ]
    decided.record_verdict(correction, verdict(kind=SubmissionKind.CORRECTION), judge=JUDGE)
    why = f"its verdict rested on claim {base_claim}, superseded "

    shown = said(capsys, "wiki", "show", str(SUBJECT), "--scope", "winter")[1].splitlines()
    flagged = shown[shown.index(next(line for line in shown if line.startswith("  Claim "))) + 1]

    assert flagged.startswith(f"  Under review: waiting to be judged again; {why}")

    named(capsys, judging, ANSWERING_ID)
    said(capsys, "wiki", "judge", "run")
    receipt = said(capsys, "wiki", "receipt", str(leaning))[1].splitlines()
    (under,) = [line for line in receipt if line.startswith("Under Review: ")]

    assert under.startswith("Under Review: being judged again as ")
    assert why in under
    assert (
        said(capsys, "wiki", "receipt", str(leaning), "--no-reasons")[1].splitlines()[-1]
        == (under.split(";")[0])
    )

    again = under.removeprefix("Under Review: being judged again as ").split(";")[0]

    assert f"Judges Again: {leaning}" in said(capsys, "wiki", "receipt", again)[1].splitlines()

    page = said(capsys, "wiki", "page", str(SUBJECT))[1].splitlines()

    assert page[page.index("Under review:") + 1].startswith(f"  {old}: being judged again as ")


def test_a_receipt_lists_the_attempts_that_came_to_no_verdict(
    judging: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    named(capsys, judging, JUDGE_WORKFLOW_ID)
    (waiting,) = waiting_on(judging, "Take Neptune Ave.")
    said(capsys, "wiki", "judge", "run")

    lines = said(capsys, "wiki", "receipt", str(waiting))[1].splitlines()
    attempts = lines.index("Attempts:")

    assert lines[1] == "State: waiting"
    assert lines[attempts + 1].startswith("  1 failed 2")
    assert f", judge workflow {JUDGE_WORKFLOW_ID}, revision 1, run " in lines[attempts + 1]

    named(capsys, judging, ANSWERING_ID)
    said(capsys, "wiki", "judge", "run")
    decided = said(capsys, "wiki", "receipt", str(waiting))[1].splitlines()

    assert decided[1] == "State: accepted"
    assert "Attempts:" in decided


def test_no_pass_runs_without_a_judge_in_production(
    judging: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "wiki", "judge", "run") == (1, "", "The wiki names no judge.\n")
    assert said(capsys, "wiki", "judge", "run", "--limit", "0")[2] == (
        "A pass judges at least 1 submission, not 0.\n"
    )


def test_a_receipt_asked_for_without_reasons_shows_the_decision_only(
    judging: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    named(capsys, judging, ANSWERING_ID)
    (waiting,) = waiting_on(judging, "Take Neptune Ave.")
    said(capsys, "wiki", "judge", "run")

    told = said(capsys, "wiki", "receipt", str(waiting))[1].splitlines()
    withheld = said(capsys, "wiki", "receipt", str(waiting), "--no-reasons")[1].splitlines()

    assert f"Judge: workflow {ANSWERING_ID}, revision 1" in told
    assert withheld[:3] == told[:3]
    assert withheld[3].startswith("Decided: 2")
    assert withheld[4:] == ["Verdict: withheld"]


# What waits


def test_what_waits_is_shown_and_nothing_runs(
    judging: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first, second = waiting_on(judging, "Take Neptune Ave.", "Ocean Pkwy in winter.")

    assert said(capsys, "wiki", "judge", "waiting")[1].splitlines() == [
        "Judge: none in production",
        "Waiting: 2",
        "Next: 2",
        f"  {first}",
        f"  {second}",
    ]

    named(capsys, judging, JUDGE_WORKFLOW_ID)
    said(capsys, "wiki", "judge", "run", "--limit", "1")

    assert said(capsys, "wiki", "judge", "waiting", "--limit", "1")[1].splitlines() == [
        f"Judge: workflow {JUDGE_WORKFLOW_ID}, revision 1 in production",
        "Waiting: 2",
        "Next: 1",
        f"  {second}",
        "Skipped: 1, which this judge revision could not judge before; --retry tries them again",
        f"  {first}",
    ]

    status, printed, _ = said(capsys, "wiki", "judge", "waiting", "--retry", "--output", "json")
    shown = api.WikiWaiting.model_validate(json.loads(printed))

    assert status == 0
    assert (shown.next, shown.skipped) == ((first, second), ())


# Running the weigher


@pytest.fixture
def weighing(
    database: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """Have Alpha answer a weight whatever it is asked, and hold a weigher asking it."""

    monkeypatch.setattr(
        "azathoth.api.instance.language_models",
        lambda _settings, _models: LanguageModelRegistry(
            {
                ALPHA.identifier: DeterministicLanguageModel(
                    provider=ALPHA.provider, model=ALPHA.model, response_text=WEIGHT
                )
            }
        ),
    )

    with api.open(database) as instance:
        instance.workflows.import_document(answering(WikiRole.WEIGHER))

    return database


def standing_on(
    database: Path,
    *saying: str,
) -> list[UUID]:
    """Submit and accept a claim on evidence saying each thing, each in a scope; return each."""

    made = waiting_on(database, *saying)
    wiki = open_repositories(str(database)).wiki
    judging = WikiJudging(wiki)

    for submission_id in made:
        judging.record_verdict(submission_id, verdict(), judge=JUDGE)

    by_submission = {
        history.record.submission_id: history.record.id for history in wiki.history(SUBJECT)
    }

    return [by_submission[submission_id] for submission_id in made]


def test_a_weighing_pass_prints_each_claim_weighed_with_its_run(
    weighing: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    named(capsys, weighing, WEIGHING_ID, role="weigher")
    first, second = standing_on(weighing, "Take Neptune Ave.", "Ocean Pkwy in winter.")

    status, printed, err = said(capsys, "wiki", "weigher", "run")
    lines = printed.splitlines()

    assert (status, err) == (0, "")
    assert lines[0] == "Weighed: 2"
    assert lines[1].startswith(f"  {first}, run ")
    assert lines[2].startswith(f"  {second}, run ")
    assert lines[3:] == ["Still due: 0"]


def test_a_weighing_limit_weighs_that_many_and_json_is_the_service_apis(
    weighing: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    named(capsys, weighing, WEIGHING_ID, role="weigher")
    first, _ = standing_on(weighing, "Take Neptune Ave.", "Ocean Pkwy in winter.")

    status, printed, _ = said(capsys, "wiki", "weigher", "run", "--limit", "1", "--output", "json")
    passed = api.WikiWeighingPass.model_validate(json.loads(printed))

    assert status == 0
    assert [each.claim_id for each in passed.weighed] == [first]
    assert passed.due == 1


def test_a_weigher_run_that_comes_to_no_weight_is_listed_and_skipped_after(
    weighing: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    named(capsys, weighing, WEIGHER_WORKFLOW_ID, role="weigher")
    (claim_id,) = standing_on(weighing, "Take Neptune Ave.")

    lines = said(capsys, "wiki", "weigher", "run")[1].splitlines()

    assert lines[:2] == ["Weighed: 0", "No weight: 1"]
    assert lines[2].startswith(f"  {claim_id}: failed, attempt 1, run ")
    assert lines[3:] == ["Still due: 1"]
    assert said(capsys, "wiki", "weigher", "run")[1].splitlines() == [
        "Weighed: 0",
        "Skipped: 1, which this weigher revision could not weigh before; --retry tries them again",
        f"  {claim_id}",
        "Still due: 1",
    ]


def test_no_weighing_pass_runs_without_a_weigher(
    weighing: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "wiki", "weigher", "run") == (1, "", "The wiki names no weigher.\n")
    assert said(capsys, "wiki", "weigher", "run", "--limit", "0")[2] == (
        "A pass weighs at least 1 claim, not 0.\n"
    )


def test_what_is_due_a_weight_is_shown_and_nothing_runs(
    weighing: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first, second = standing_on(weighing, "Take Neptune Ave.", "Ocean Pkwy in winter.")

    assert said(capsys, "wiki", "weigher", "waiting")[1].splitlines() == [
        "Weigher: none in production",
        "Due: 2",
        "Next: 2",
        f"  {first}",
        f"  {second}",
    ]

    named(capsys, weighing, WEIGHING_ID, role="weigher")
    said(capsys, "wiki", "weigher", "run", "--limit", "1")

    status, printed, _ = said(capsys, "wiki", "weigher", "waiting", "--output", "json")
    shown = api.WikiWaiting.model_validate(json.loads(printed))

    assert status == 0
    assert (shown.role, shown.next, shown.waiting) == (WikiRole.WEIGHER, (second,), 1)
