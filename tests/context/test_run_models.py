"""Tests for the models a run may use, recorded in its initial context (ADR 0168).

A run started with models to use records them in its root's initial
context; they travel down its tree in each child's lineage, as its label
and budget do, so a child in its own process is held to them too. A run
recording none may use any model its steps select.
"""

from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from azathoth.context import (
    RUN_CALLER_EVENT_TYPE,
    RUN_MODELS_EVENT_TYPE,
    Caller,
    Context,
    LineageRun,
    LineageStep,
    RunModels,
    RunModelsError,
    StepLineage,
    child_lineage,
    create_lineage_event,
    create_run_models_event,
    decode_step_lineage,
    encode_step_lineage,
    run_lineage,
    run_models,
)
from azathoth.workflows import create_production_invocation

COUNT = UUID("c1680000-0000-4000-8000-000000000201")

CHILD = UUID("c1680000-0000-4000-8000-000000000202")

ROOT_RUN = UUID("c1680000-0000-4000-8000-000000000211")

CHILD_RUN = UUID("c1680000-0000-4000-8000-000000000212")

STEP_ID = UUID("c1680000-0000-4000-8000-000000000221")

MODELS = RunModels(language=("openrouter/example/alpha",), decision=("ai-gateway/typesafe/jev",))


def given(
    models: RunModels = MODELS,
) -> Context:
    return Context(events=(create_run_models_event(models, producer="test"),))


# The event


def test_a_run_given_models_records_them_in_its_initial_context() -> None:
    (event,) = given().events

    assert event.event_type == RUN_MODELS_EVENT_TYPE == "workflow.run.models"
    assert event.payload == {
        "language": ["openrouter/example/alpha"],
        "decision": ["ai-gateway/typesafe/jev"],
    }
    assert run_models(given()) == MODELS
    assert run_models(Context()) is None


def test_a_context_records_a_runs_models_once() -> None:
    twice = Context(events=(*given().events, *given().events))

    with pytest.raises(RunModelsError, match="once"):
        run_models(twice)


def test_models_a_run_may_use_are_at_least_one_of_some_kind() -> None:
    with pytest.raises(ValidationError, match="at least one model"):
        RunModels(language=(), decision=())


# Which models


@pytest.mark.parametrize(
    ("identifier", "decides", "allowed"),
    [
        ("openrouter/example/alpha", False, True),
        ("openrouter/example/alpha@high", False, True),
        ("openrouter/example/beta", False, False),
        ("ai-gateway/typesafe/jev", True, True),
        ("ai-gateway/typesafe/jev", False, False),
        ("openrouter/example/alpha", True, False),
    ],
)
def test_a_model_is_allowed_only_as_the_kind_it_is_named(
    identifier: str,
    decides: bool,
    allowed: bool,
) -> None:
    assert MODELS.allows(identifier, decides=decides) is allowed


def test_a_refusal_names_the_models_a_run_may_use() -> None:
    assert MODELS.refusal("openrouter/example/beta", decides=False) == (
        "openrouter/example/beta is not a model this run may use; it may use "
        "openrouter/example/alpha."
    )
    assert MODELS.refusal("openrouter/example/alpha", decides=True) == (
        "openrouter/example/alpha is not a decision model this run may use; it may use "
        "ai-gateway/typesafe/jev."
    )


# Down the tree


def test_a_root_run_carries_its_models_to_its_steps() -> None:
    lineage = run_lineage(given(), workflow_id=COUNT, run_id=ROOT_RUN)
    step = lineage.step(step_id=STEP_ID, attempt=1)

    assert (lineage.models, step.models) == (MODELS, MODELS)


def test_a_child_is_held_to_its_roots_models_in_process_and_across_a_process() -> None:
    step = run_lineage(given(), workflow_id=COUNT, run_id=ROOT_RUN).step(step_id=STEP_ID, attempt=1)
    crossed = decode_step_lineage(encode_step_lineage(step))

    for parent in (step, crossed):
        context = Context(events=(create_lineage_event(child_lineage(parent, workflow_id=CHILD)),))
        child = run_lineage(context, workflow_id=CHILD, run_id=CHILD_RUN)

        assert (child.root.run_id, child.models) == (ROOT_RUN, MODELS)
        assert child.step(step_id=STEP_ID, attempt=1).models == MODELS


def test_lineage_without_models_dumps_as_it_always_did() -> None:
    step = StepLineage(
        step=LineageStep(workflow_id=COUNT, run_id=ROOT_RUN, step_id=STEP_ID, attempt=1),
        depth=0,
        root=LineageRun(workflow_id=COUNT, run_id=ROOT_RUN),
    )

    assert "models" not in step.model_dump(mode="json")
    assert step.model_copy(update={"models": MODELS}).model_dump(mode="json")["models"] == {
        "language": ["openrouter/example/alpha"],
        "decision": ["ai-gateway/typesafe/jev"],
    }


# A production invocation


def test_a_production_invocation_records_its_models_just_before_its_caller() -> None:
    invocation = create_production_invocation(
        workflow_id=uuid4(),
        payload="one two",
        caller=Caller(principal="Ada"),
        models=MODELS,
    )
    kinds = [event.event_type for event in invocation.initial_context.events]

    assert run_models(invocation.initial_context) == MODELS
    assert kinds[-2:] == [RUN_MODELS_EVENT_TYPE, RUN_CALLER_EVENT_TYPE]


def test_a_child_records_no_models_of_its_own() -> None:
    step = run_lineage(given(), workflow_id=COUNT, run_id=ROOT_RUN).step(step_id=STEP_ID, attempt=1)
    lineage = child_lineage(step, workflow_id=CHILD)

    assert (
        run_models(
            create_production_invocation(
                workflow_id=CHILD, payload=None, lineage=lineage
            ).initial_context
        )
        is None
    )

    with pytest.raises(ValueError, match="carries its root's"):
        create_production_invocation(
            workflow_id=CHILD, payload=None, lineage=lineage, models=MODELS
        )
