"""Contract tests that a restricted run's data reaches only a tool that may be given it (ADR 0163).

The word count tool says nothing of the labels it may be given, so it may
be given public and internal data but never restricted data: a restricted
run of it fails, giving it nothing, and readiness says why. Once this
instance declares it may be given restricted data, it is.
"""

from uuid import UUID

import pytest

from azathoth import api
from tests.api.test_invoke import promote
from tests.api.test_runs import COUNT_STEP_ID, COUNT_WORKFLOW_ID, stock, tool_step, workflow

WORD_COUNT_IMPLEMENTATION_ID = UUID("22222222-2222-2222-2222-222222222222")

EVERY = (api.Sensitivity.PUBLIC, api.Sensitivity.INTERNAL, api.Sensitivity.RESTRICTED)

REFUSAL = (
    f"Tool word_count (implementation {WORD_COUNT_IMPLEMENTATION_ID}) may not be given "
    "restricted data: it does not declare the labels it may be given, so it may be given only "
    "public and internal data. If it may, declare so with `azathoth tool policy "
    f"{WORD_COUNT_IMPLEMENTATION_ID} --data-labels public,internal,restricted`; otherwise "
    "choose a tool that may."
)


@pytest.fixture
def stocked(
    instance: api.Azathoth,
) -> api.Azathoth:
    """Return the instance holding the word count workflow and its undeclared tool."""

    stock(instance)

    return instance


def restricted(
    instance: api.Azathoth,
) -> api.RunResult:
    """Run the word count workflow on restricted input."""

    return instance.runs.run(
        COUNT_WORKFLOW_ID,
        input=api.RunInput(payload="one two three"),
        sensitivity=api.Sensitivity.RESTRICTED,
    )


# Runs


def test_an_unlabelled_or_internal_run_gives_the_tool_its_data(
    stocked: api.Azathoth,
) -> None:
    for sensitivity in (None, api.Sensitivity.INTERNAL):
        result = stocked.runs.run(
            COUNT_WORKFLOW_ID,
            input=api.RunInput(payload="one two three"),
            sensitivity=sensitivity,
        )

        assert result.result == 3


def test_a_restricted_run_gives_a_tool_that_says_nothing_of_labels_nothing(
    stocked: api.Azathoth,
) -> None:
    result = restricted(stocked)

    assert not result.succeeded
    assert result.error == api.RunError(
        code="workflow_execution_failed",
        step_id=COUNT_STEP_ID,
        exception_type="ToolDataRefusedError",
        message=f"Step {COUNT_STEP_ID} sent nothing. {REFUSAL}",
    )


def test_once_this_instance_declares_it_may_be_given_restricted_data_it_is(
    stocked: api.Azathoth,
) -> None:
    stocked.tools.declare_data_labels(WORD_COUNT_IMPLEMENTATION_ID, EVERY)

    assert restricted(stocked).result == 3


def test_what_this_instance_declares_can_refuse_what_the_tool_would_take(
    stocked: api.Azathoth,
) -> None:
    stocked.tools.declare_data_labels(WORD_COUNT_IMPLEMENTATION_ID, (api.Sensitivity.PUBLIC,))

    result = stocked.runs.run(COUNT_WORKFLOW_ID, input=api.RunInput(payload="one two"))

    assert result.error is not None
    assert result.error.exception_type == "ToolDataRefusedError"
    assert "this instance declares it may be given only public data." in result.error.message


# Readiness


def test_readiness_says_a_restricted_runs_tool_step_could_not_run_and_why(
    stocked: api.Azathoth,
) -> None:
    document = workflow(COUNT_WORKFLOW_ID, tool_step(COUNT_STEP_ID, "word_count"))

    [unlabelled] = stocked.runs.readiness(document).steps
    readiness = stocked.runs.readiness(document, sensitivity=api.Sensitivity.RESTRICTED)
    [step] = readiness.steps

    assert unlabelled.ready
    assert not readiness.ready
    assert not step.ready
    assert step.tool_implementation_id == WORD_COUNT_IMPLEMENTATION_ID
    assert step.problem == REFUSAL

    stocked.tools.declare_data_labels(WORD_COUNT_IMPLEMENTATION_ID, EVERY)

    assert stocked.runs.readiness(document, sensitivity=api.Sensitivity.RESTRICTED).ready


# Production


def test_a_restricted_invocation_tells_its_caller_which_tool_and_how_to_let_it(
    stocked: api.Azathoth,
    location: str,
) -> None:
    promote(location, COUNT_WORKFLOW_ID)

    refused = stocked.runs.invoke(
        COUNT_WORKFLOW_ID, input="one two three", sensitivity=api.Sensitivity.RESTRICTED
    )

    assert refused.status == "failed"
    assert refused.error is not None
    assert refused.error.message == f"Step {COUNT_STEP_ID} sent nothing. {REFUSAL}"
