"""Tests that each step is given only what it reads (ADR 0162).

A step is given the run's initial context, then the latest event of each
type its strategy reads by name, then the inputs bound for it from named
steps, constants and the run's context. It is given nothing else: no event
another step produced that it did not name. Its evidence records exactly
what it was given, and a strategy that reads an event it did not name
does not find it.
"""

import asyncio
from uuid import UUID

import pytest

from azathoth.context import Context
from azathoth.prompting.models import WORKFLOW_INPUT_BOUND_EVENT_TYPE
from azathoth.strategies import (
    EventFieldStrategy,
    RequiredEventNotFoundError,
    StrategyMetadata,
    StrategyOutcome,
)
from azathoth.workflows import (
    WorkflowCandidate,
    WorkflowCandidateStep,
    WorkflowMetadata,
    WorkflowRun,
    WorkflowRunner,
    WorkflowStepRun,
    WorkflowValueBinding,
)
from tests.workflows.test_step_reads_contract import (
    NOTED,
    field_step,
    initial_context,
    run_prompted,
)


def step(
    run: WorkflowRun,
    number: int,
) -> WorkflowStepRun:
    """Return one step of a run by its number."""

    return next(each for each in run.steps if each.step_id == UUID(int=number))


def given(
    run: WorkflowRun,
    number: int,
) -> list[str]:
    """Return the types of the events one step was given, after the run's initial context."""

    execution = step(run, number).execution

    assert execution is not None

    events = execution.initial_context.events

    assert events[: len(run.initial_context.events)] == run.initial_context.events

    return [event.event_type for event in events[len(run.initial_context.events) :]]


class Undeclared:
    """Read the latest `note.written` without saying so, as a strategy of someone's own might."""

    def __init__(self) -> None:
        self._reader = EventFieldStrategy(
            metadata=StrategyMetadata(
                id=UUID(int=399),
                name="undeclared",
                description="Read a note it never names.",
                version="1.0.0",
            ),
            event_type="note.written",
            field_name="value",
        )

    @property
    def metadata(self) -> StrategyMetadata:
        """Return its metadata."""

        return self._reader.metadata

    async def run(
        self,
        context: Context,
    ) -> StrategyOutcome:
        """Read the note."""

        return await self._reader.run(context)


def workflow(
    *steps: WorkflowCandidateStep,
) -> WorkflowCandidate:
    """Return a workflow of these steps."""

    return WorkflowCandidate(
        metadata=WorkflowMetadata(
            id=UUID("c1620000-0000-4000-8000-000000000003"),
            name="given",
            description="Steps given what they read.",
            version="1.0.0",
        ),
        steps=steps,
    )


def test_a_step_is_given_the_latest_event_of_each_type_it_reads_by_name() -> None:
    run = asyncio.run(WorkflowRunner().run(NOTED, initial_context()))

    assert given(run, 1) == []
    assert given(run, 2) == ["note.written"]
    assert [value.value for value in step(run, 2).values] == [
        run.initial_context.events[0].payload["input"]
    ]


def test_only_the_latest_event_of_a_type_is_given() -> None:
    run = asyncio.run(
        WorkflowRunner().run(
            workflow(
                field_step(1, "workflow.input.received", "input", writes="note.written"),
                field_step(2, "note.written", "value", writes="note.written", after=(UUID(int=1),)),
                field_step(3, "note.written", "source_event_type", after=(UUID(int=2),)),
            ),
            initial_context(),
        )
    )

    assert given(run, 3) == ["note.written"]
    assert [value.value for value in step(run, 3).values] == ["note.written"]

    execution = step(run, 3).execution
    second = step(run, 2).execution

    assert execution is not None
    assert second is not None
    assert execution.initial_context.events[-1] in second.final_context.events


def test_a_step_is_given_no_event_another_step_produced_that_it_did_not_name() -> None:
    run, _ = run_prompted()

    assert given(run, 1) == []
    assert given(run, 2) == [WORKFLOW_INPUT_BOUND_EVENT_TYPE]
    assert given(run, 3) == [WORKFLOW_INPUT_BOUND_EVENT_TYPE]
    assert given(run, 4) == [WORKFLOW_INPUT_BOUND_EVENT_TYPE] * 2


def test_a_strategy_that_reads_an_event_it_did_not_name_does_not_find_it() -> None:
    reader = WorkflowCandidateStep(
        id=UUID(int=2),
        strategy=Undeclared(),
        depends_on=(UUID(int=1),),
        outputs=(WorkflowValueBinding(name="value"),),
    )

    with pytest.raises(RequiredEventNotFoundError) as raised:
        asyncio.run(
            WorkflowRunner().run(
                workflow(
                    field_step(1, "workflow.input.received", "input", writes="note.written"),
                    reader,
                ),
                initial_context(),
            )
        )

    assert str(raised.value) == "No context event found with type 'note.written'."


def test_the_run_is_recorded_as_it_was_when_every_step_was_given_everything() -> None:
    run, model = run_prompted()

    #
    # Each step's events are merged into the run's context as before, so
    # the run's context is its start and every step's events, in step order.
    #
    expected = list(run.initial_context.events)

    for each in run.steps:
        assert each.execution is not None

        produced = each.execution.final_context.events[len(each.execution.initial_context.events) :]
        expected.extend(produced)

    assert list(run.final_context.events) == expected
    assert len(model.prompts) == 4
