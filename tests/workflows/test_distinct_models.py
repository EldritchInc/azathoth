"""Tests that a step can name the steps whose model it must never run on (ADR 0171).

A step's `distinct_from` names steps of its workflow that ask a model.
Distinctness holds both ways, and the same model asked for at another
effort is the same model, while the same model served by another provider
is another. A workflow is refused when two steps that must differ name
the same fixed model, and one naming no step serializes as before.
"""

from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.prompting import (
    FixedModelSelection,
    ModelSelection,
    PortfolioModelSelection,
    PromptStrategySpec,
)
from azathoth.providers import ModelEffort, ModelRequirements, Prompt, same_model
from azathoth.revisions import content_digest
from azathoth.strategies import StrategyMetadata
from azathoth.tools import ToolRequirement
from azathoth.workflows import (
    ToolStepSpecification,
    WorkflowMetadata,
    WorkflowSpecification,
    WorkflowStepSpecification,
)

WORKFLOW_ID = UUID("c1710000-0000-4000-8000-000000000001")

DRAFT = UUID("c1710000-0000-4000-8000-000000000011")

CHECK = UUID("c1710000-0000-4000-8000-000000000012")

SECOND_CHECK = UUID("c1710000-0000-4000-8000-000000000013")

COUNT = UUID("c1710000-0000-4000-8000-000000000014")

MISSING = UUID("c1710000-0000-4000-8000-0000000000ff")

WRITER = FixedModelSelection(provider="provider-a", model="writer")

CHECKER = FixedModelSelection(provider="provider-b", model="checker")

ANY = PortfolioModelSelection(requirements=ModelRequirements())


def prompt(
    step_id: UUID,
    selection: ModelSelection,
    *,
    distinct_from: tuple[UUID, ...] = (),
    depends_on: tuple[UUID, ...] = (),
) -> WorkflowStepSpecification:
    """Return a prompt step on a model selection, naming the steps it must differ from."""

    return WorkflowStepSpecification(
        id=step_id,
        specification=PromptStrategySpec(
            metadata=StrategyMetadata(
                id=step_id,
                name=f"Step {step_id}",
                description="Answer the question.",
                version="1.0.0",
            ),
            prompt=Prompt(text="Answer the question."),
            model_selection=selection,
        ),
        depends_on=depends_on,
        distinct_from=distinct_from,
    )


def counting() -> WorkflowStepSpecification:
    """Return a tool step, which asks no model."""

    return WorkflowStepSpecification(
        id=COUNT,
        specification=ToolStepSpecification(
            requirement=ToolRequirement(name="word_count", version="1.0.0", runtime="python")
        ),
    )


def workflow(
    *steps: WorkflowStepSpecification,
) -> WorkflowSpecification:
    return WorkflowSpecification(
        metadata=WorkflowMetadata(
            id=WORKFLOW_ID, name="Checked draft", description="Draft, then check the draft."
        ),
        steps=steps,
    )


# The same model


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("provider-a/writer", "provider-a/writer", True),
        ("provider-a/writer@low", "provider-a/writer", True),
        ("provider-a/writer@low", "provider-a/writer@high", True),
        ("provider-a/writer", "provider-a/checker", False),
        ("openrouter/vendor/writer", "vendor/writer", False),
        ("provider-a/writer@20240620", "provider-a/writer", False),
    ],
)
def test_the_same_model_at_another_effort_is_the_same_and_another_providers_is_not(
    first: str,
    second: str,
    same: bool,
) -> None:
    assert same_model(first, second) is same
    assert same_model(second, first) is same


# Declaring it


def test_a_step_names_the_steps_it_must_differ_from_and_it_holds_both_ways() -> None:
    declared = workflow(
        prompt(DRAFT, WRITER),
        prompt(CHECK, CHECKER, distinct_from=(DRAFT,), depends_on=(DRAFT,)),
        prompt(SECOND_CHECK, ANY, distinct_from=(DRAFT, CHECK)),
    )

    assert declared.distinct_steps(DRAFT) == {CHECK, SECOND_CHECK}
    assert declared.distinct_steps(CHECK) == {DRAFT, SECOND_CHECK}
    assert declared.distinct_steps(SECOND_CHECK) == {DRAFT, CHECK}
    assert declared.steps[1].model_dump(mode="json")["distinct_from"] == [str(DRAFT)]


def test_a_workflow_round_trips_what_its_steps_must_differ_from() -> None:
    declared = workflow(prompt(DRAFT, WRITER), prompt(CHECK, CHECKER, distinct_from=(DRAFT,)))

    assert WorkflowSpecification.model_validate(declared.model_dump(mode="json")) == declared


def test_a_step_naming_no_step_serializes_as_before_and_keeps_its_digest() -> None:
    plain = workflow(prompt(DRAFT, WRITER), prompt(CHECK, CHECKER))
    document = plain.model_dump(mode="json")

    assert all("distinct_from" not in step for step in document["steps"])

    document["steps"][1]["distinct_from"] = []

    assert content_digest(WorkflowSpecification.model_validate(document)) == content_digest(plain)


def test_naming_a_step_changes_the_workflows_digest() -> None:
    plain = workflow(prompt(DRAFT, WRITER), prompt(CHECK, CHECKER))
    checked = workflow(prompt(DRAFT, WRITER), prompt(CHECK, CHECKER, distinct_from=(DRAFT,)))

    assert content_digest(checked) != content_digest(plain)


def test_two_steps_must_differ_while_neither_names_a_fixed_model() -> None:
    declared = workflow(prompt(DRAFT, ANY), prompt(CHECK, ANY, distinct_from=(DRAFT,)))

    assert declared.distinct_steps(DRAFT) == {CHECK}


# Refusing it


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        (
            (prompt(DRAFT, WRITER), prompt(CHECK, WRITER, distinct_from=(DRAFT,))),
            f"Workflow step {CHECK} must run on a model other than step {DRAFT}'s, but both "
            "name provider-a/writer.",
        ),
        (
            (
                prompt(DRAFT, WRITER),
                prompt(
                    CHECK,
                    FixedModelSelection(
                        provider="provider-a", model="writer", effort=ModelEffort.HIGH
                    ),
                    distinct_from=(DRAFT,),
                ),
            ),
            f"Workflow step {CHECK} must run on a model other than step {DRAFT}'s, but both "
            "name provider-a/writer.",
        ),
        (
            (prompt(DRAFT, WRITER), prompt(CHECK, CHECKER, distinct_from=(MISSING,))),
            f"Workflow step {CHECK} must run on a model other than step {MISSING}'s, which "
            "the workflow does not have.",
        ),
        (
            (counting(), prompt(CHECK, CHECKER, distinct_from=(COUNT,))),
            f"Workflow step {CHECK} must run on a model other than step {COUNT}'s, but step "
            f"{COUNT} runs a tool and asks no model.",
        ),
    ],
)
def test_a_workflow_whose_steps_cannot_differ_is_refused_saying_why(
    steps: tuple[WorkflowStepSpecification, ...],
    message: str,
) -> None:
    with pytest.raises(ValidationError) as raised:
        workflow(*steps)

    assert message in str(raised.value)


@pytest.mark.parametrize(
    ("named", "message"),
    [
        ((CHECK,), f"Workflow step {CHECK} cannot run on a model other than its own."),
        (
            (DRAFT, DRAFT),
            f"Workflow step {CHECK} names step {DRAFT} more than once in distinct_from.",
        ),
    ],
)
def test_a_step_naming_itself_or_a_step_twice_is_refused(
    named: tuple[UUID, ...],
    message: str,
) -> None:
    with pytest.raises(ValidationError) as raised:
        prompt(CHECK, CHECKER, distinct_from=named)

    assert message in str(raised.value)


def test_a_tool_step_names_no_step_it_must_differ_from() -> None:
    with pytest.raises(ValidationError) as raised:
        WorkflowStepSpecification.model_validate(
            {**counting().model_dump(mode="json"), "distinct_from": [str(DRAFT)]}
        )

    assert (
        f"Workflow step {COUNT} runs a tool, and only a step that asks a model runs on a "
        "model other than another step's."
    ) in str(raised.value)
