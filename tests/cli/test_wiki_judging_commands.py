"""Tests for `azathoth wiki judge run` and `azathoth wiki judge waiting` (ADR 0169).

`run` runs the judge the wiki names on what waits and prints what it did:
the verdicts kept, the runs that came to no verdict, what this judge
revision skipped, why it stopped and how much still waits. `waiting` says
what a pass would run next, running nothing, and `wiki receipt` lists a
submission's attempts, and withholds its verdict given `--no-reasons`.
"""

import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from azathoth import api
from azathoth.providers import DeterministicLanguageModel, LanguageModelRegistry
from azathoth.wiki import CONTRACT_SCHEMAS, WikiRole
from tests.api.test_check import document, fixed_to
from tests.api.test_invoke import promote
from tests.api.test_restricted_runs import context_step
from tests.api.test_wiki_judging import ACCEPT, submitted
from tests.cli.test_catalog_on_a_remote import ALPHA
from tests.cli.test_wiki_workflow_commands import JEV, database, said
from tests.wiki.test_wiki_contracts import JUDGE_WORKFLOW_ID

__all__ = ["database"]

ANSWERING_ID = UUID("c1680000-0000-4000-8000-000000000601")
"""A judge whose one step asks Alpha for its verdict."""


def answering_judge() -> dict[str, Any]:
    """Return a judge workflow whose one step asks Alpha for its verdict as JSON."""

    step = context_step(fixed_to(ALPHA.identifier))
    specification = step["specification"]

    assert isinstance(specification, dict)

    specification["output_format"] = "json"
    judging: dict[str, Any] = document(step)
    judging["metadata"]["id"] = str(ANSWERING_ID)
    judging["input_schema"] = CONTRACT_SCHEMAS[WikiRole.JUDGE]["input"]
    judging["output_schema"] = CONTRACT_SCHEMAS[WikiRole.JUDGE]["output"]

    return judging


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
        instance.workflows.import_document(answering_judge())

    return database


def named(
    capsys: pytest.CaptureFixture[str],
    database: Path,
    workflow_id: UUID,
) -> None:
    """Name a workflow the judge, with Alpha and Jev, and promote it."""

    status, _, err = said(
        capsys,
        "wiki",
        "judge",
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


def test_the_weigher_has_no_pass_yet(
    judging: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        said(capsys, "wiki", "weigher", "run")
