"""Tests that a run's tree acts for the agent its root was started for (ADR 0174)."""

from uuid import UUID, uuid4

import pytest

from azathoth.context import (
    RUN_AGENT_EVENT_TYPE,
    Context,
    ContextEvent,
    RunAgentError,
    StepLineage,
    child_lineage,
    create_lineage_event,
    create_run_agent_event,
    run_agent,
    run_lineage,
)
from tests.cli.test_lineage_commands import calling_step

AGENT_ID = UUID("c1740000-0000-4000-8000-000000000001")

WORKFLOW_ID = UUID("c1740000-0000-4000-8000-000000000002")


def acting(
    agent_id: UUID | None,
) -> Context:
    """Return a root run's initial context, recording the agent it acts for, if any."""

    if agent_id is None:
        return Context(events=())

    return Context(events=(create_run_agent_event(agent_id, producer="test"),))


def test_a_context_records_the_agent_its_run_acts_for() -> None:
    event = create_run_agent_event(AGENT_ID, producer="test")

    assert event.event_type == RUN_AGENT_EVENT_TYPE
    assert event.payload == {"agent_id": str(AGENT_ID)}
    assert run_agent(acting(AGENT_ID)) == AGENT_ID


def test_a_context_that_records_no_agent_acts_for_none() -> None:
    assert run_agent(acting(None)) is None


def test_a_context_recording_two_agents_is_refused() -> None:
    context = Context(
        events=(
            create_run_agent_event(AGENT_ID, producer="test"),
            create_run_agent_event(uuid4(), producer="test"),
        )
    )

    with pytest.raises(RunAgentError, match="records its agent once; this one has 2"):
        run_agent(context)


def test_an_event_holding_no_agent_is_refused() -> None:
    context = Context(
        events=(
            ContextEvent(event_type=RUN_AGENT_EVENT_TYPE, payload={"agent": "x"}, producer="t"),
        )
    )

    with pytest.raises(RunAgentError, match="holds no agent"):
        run_agent(context)


def test_a_root_run_acts_for_the_agent_its_context_records() -> None:
    lineage = run_lineage(acting(AGENT_ID), workflow_id=WORKFLOW_ID, run_id=uuid4())

    assert lineage.agent_id == AGENT_ID


def test_every_step_and_child_acts_for_its_roots_agent() -> None:
    root = run_lineage(acting(AGENT_ID), workflow_id=WORKFLOW_ID, run_id=uuid4())
    step = root.step(step_id=uuid4(), attempt=1)
    child = child_lineage(step, workflow_id=uuid4())

    assert step.agent_id == AGENT_ID
    assert child.agent_id == AGENT_ID
    assert StepLineage.model_validate_json(step.model_dump_json()).agent_id == AGENT_ID


def test_a_childs_own_context_names_no_other_agent() -> None:
    child = child_lineage(
        calling_step(0).model_copy(update={"agent_id": AGENT_ID}), workflow_id=uuid4()
    )
    context = Context(events=(*acting(uuid4()).events, create_lineage_event(child)))
    lineage = run_lineage(context, workflow_id=WORKFLOW_ID, run_id=uuid4())

    assert lineage.agent_id == AGENT_ID


def test_a_tree_acting_for_no_agent_names_none_in_its_lineage() -> None:
    root = run_lineage(acting(None), workflow_id=WORKFLOW_ID, run_id=uuid4())
    step = root.step(step_id=uuid4(), attempt=1)

    assert root.agent_id is None
    assert "agent_id" not in step.model_dump(mode="json")
    assert "agent_id" not in child_lineage(step, workflow_id=uuid4()).model_dump(mode="json")
