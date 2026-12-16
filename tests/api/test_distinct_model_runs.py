"""Contract tests that a run never runs a step on a model a step it must differ from ran on.

The instance serves Alpha and Beta, each answering with its own name, and
authorizes Beta, then Alpha. A draft runs on Beta, its first; a check that
must differ from it runs on Alpha. A step tried alone has no step to differ
from, and a run whose steps cannot each have a model of their own is not
started.
"""

from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth import api
from tests.api.test_check import ALPHA, ANSWER_STEP_ID, BETA, WORKFLOW_ID, answer_step, document
from tests.api.test_check import identifier as named
from tests.api.test_restricted_runs import authorized, served

__all__ = ["authorized", "served"]

CHECK_STEP_ID = UUID("d0000000-0000-4000-8000-000000000171")


def checked() -> dict[str, JsonValue]:
    """Return a workflow drafting an answer, then checking it on a model of its own."""

    draft = answer_step()
    check = answer_step()
    specification = check["specification"]

    assert isinstance(specification, dict)
    assert isinstance(specification["metadata"], dict)

    check["id"] = str(CHECK_STEP_ID)
    specification["metadata"] = {**specification["metadata"], "name": "check"}
    check["depends_on"] = [str(ANSWER_STEP_ID)]
    check["distinct_from"] = [str(ANSWER_STEP_ID)]
    check["outputs"] = [{"name": "checked", "path": []}]

    return document(draft, check)


def test_a_check_runs_on_a_model_other_than_the_drafts(
    authorized: api.Azathoth,
) -> None:
    authorized.workflows.import_document(checked())

    result = authorized.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"))
    steps = {step.step_id: step.output for step in authorized.runs.get(result.run_id).steps}

    assert steps == {ANSWER_STEP_ID: BETA.display_name, CHECK_STEP_ID: ALPHA.display_name}


def test_a_check_records_the_model_it_passed_over_and_the_draft_none(
    authorized: api.Azathoth,
) -> None:
    authorized.workflows.import_document(checked())

    result = authorized.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"))
    passed = {step.step_id: step.passed_over for step in authorized.runs.get(result.run_id).steps}

    assert passed == {ANSWER_STEP_ID: (), CHECK_STEP_ID: (named(BETA),)}


def test_a_check_tried_alone_has_no_draft_to_differ_from(
    authorized: api.Azathoth,
) -> None:
    trial = authorized.runs.try_step(
        checked(),
        CHECK_STEP_ID,
        input=api.RunInput(payload="claim 412"),
    )

    assert trial.step.output == BETA.display_name


def test_a_run_whose_steps_cannot_each_have_a_model_of_their_own_is_not_started(
    served: api.Azathoth,
) -> None:
    served.portfolio.add(named(BETA))
    served.workflows.import_document(checked())

    with pytest.raises(api.RunNotStartedError) as raised:
        served.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"))

    assert str(raised.value) == (
        "No models could be chosen so that each workflow step runs on a model other than the "
        f"steps it must differ from: step {ANSWER_STEP_ID} may use {named(BETA)}; "
        f"step {CHECK_STEP_ID} may use {named(BETA)}."
    )
