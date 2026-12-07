"""Contract tests that an instance runs no tool that may do what it refuses (ADR 0163).

The word count tool says nothing of what it does, so it may do anything: an
instance refusing any side effect runs it nowhere, and says why. A tool
that declares it does nothing more runs whatever is refused. Allowing the
side effect again lets the word count run.
"""

from uuid import UUID

import pytest

from azathoth import api
from tests.api.test_invoke import promote
from tests.api.test_runs import COUNT_STEP_ID, COUNT_WORKFLOW_ID, stock, tool_step, workflow

WORD_COUNT_IMPLEMENTATION_ID = UUID("22222222-2222-2222-2222-222222222222")

REFUSAL = (
    f"Tool word_count (implementation {WORD_COUNT_IMPLEMENTATION_ID}) may send or spend, which "
    "this instance refuses: it does not declare what it does, so it may do anything. Allow it "
    "with `azathoth tool allow --side-effects send,spend`, or choose a tool that does not."
)


@pytest.fixture
def refusing(
    instance: api.Azathoth,
) -> api.Azathoth:
    """Return an instance holding the word count workflow, refusing tools that send or spend."""

    stock(instance)
    instance.tools.refuse_side_effects(("send", "spend"))

    return instance


def count(
    instance: api.Azathoth,
) -> api.RunResult:
    """Run the word count workflow."""

    return instance.runs.run(COUNT_WORKFLOW_ID, input=api.RunInput(payload="one two three"))


def test_nothing_is_refused_until_it_is_and_then_who_refused_it_is_kept(
    instance: api.Azathoth,
) -> None:
    assert instance.tools.refused_side_effects() == ()

    refused = instance.tools.refuse_side_effects(("spend", "send"))

    assert [each.side_effect for each in refused] == ["send", "spend"]
    assert all(each.refused_by is not None for each in refused)
    assert instance.tools.refused_side_effects() == refused


def test_a_tool_that_may_do_anything_runs_nowhere_anything_is_refused(
    refusing: api.Azathoth,
) -> None:
    result = count(refusing)

    assert result.error == api.RunError(
        code="workflow_execution_failed",
        step_id=COUNT_STEP_ID,
        exception_type="ToolSideEffectRefusedError",
        message=f"Step {COUNT_STEP_ID} ran nothing. {REFUSAL}",
    )


def test_a_tool_declaring_it_does_nothing_refused_could_run(
    refusing: api.Azathoth,
) -> None:
    refusing.tools.install_standard()

    [step] = refusing.runs.readiness(
        workflow(COUNT_WORKFLOW_ID, tool_step(COUNT_STEP_ID, "json_select", runtime="process"))
    ).steps

    assert step.ready
    assert step.problem is None


def test_allowing_a_side_effect_again_lets_the_tool_run(
    refusing: api.Azathoth,
) -> None:
    remaining = refusing.tools.allow_side_effects(("send", "spend"))

    assert remaining == ()
    assert count(refusing).result == 3


def test_readiness_says_why_a_refused_tool_could_not_run(
    refusing: api.Azathoth,
) -> None:
    [step] = refusing.runs.readiness(
        workflow(COUNT_WORKFLOW_ID, tool_step(COUNT_STEP_ID, "word_count"))
    ).steps

    assert not step.ready
    assert step.problem == REFUSAL


def test_a_production_caller_is_told_which_tool_and_how_to_let_it(
    refusing: api.Azathoth,
    location: str,
) -> None:
    promote(location, COUNT_WORKFLOW_ID)

    outcome = refusing.runs.invoke(COUNT_WORKFLOW_ID, input="one two three")

    assert outcome.error is not None
    assert outcome.error.message == f"Step {COUNT_STEP_ID} ran nothing. {REFUSAL}"


@pytest.mark.parametrize("call", ["refuse_side_effects", "allow_side_effects"])
def test_naming_no_side_effect_is_refused(
    instance: api.Azathoth,
    call: str,
) -> None:
    with pytest.raises(api.InvalidArgumentError) as raised:
        getattr(instance.tools, call)(())

    assert str(raised.value) == "Name at least one side effect."
