"""The contract a step's reads must keep however much of the run's context it is given.

A step reads its inputs from a named step, a constant, or the run's context
by an event's name. Every shipped workflow document reads only the run's
input by name, and everything else from named steps and constants. The
events the engine reads for itself, the run's input, sensitivity, lineage
and resolved content, are written only into a run's initial context; past
it, a run's log holds what its steps' strategies produced and nothing else.

What each step sends, and what each step reads by name from events an
earlier step produced, is pinned here, so giving a step less of the run's
context must leave every prompt, output and result as it is (ADR 0162).
"""

import asyncio
import json
from pathlib import Path
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from azathoth.context import (
    INPUT_SENSITIVITY_EVENT_TYPE,
    LINEAGE_EVENT_TYPE,
    Context,
    create_input_sensitivity_event,
)
from azathoth.prompting import (
    ContextPromptStrategySpec,
    PortfolioModelSelection,
    PromptBinding,
    PromptInputBinding,
    PromptTemplate,
)
from azathoth.providers import (
    LanguageModelRegistry,
    ModelCatalog,
    ModelMetadata,
    ModelRequirements,
    ModelResponse,
    Prompt,
)
from azathoth.sensitivity import Sensitivity
from azathoth.strategies import EventFieldStrategy, StrategyMetadata
from azathoth.workflows import (
    WORKFLOW_INPUT_EVENT_TYPE,
    WORKFLOW_INPUT_RESOLVED_EVENT_TYPE,
    WorkflowCandidate,
    WorkflowCandidateStep,
    WorkflowConstantValue,
    WorkflowInputBinding,
    WorkflowMetadata,
    WorkflowRun,
    WorkflowRunner,
    WorkflowSpecification,
    WorkflowStepSpecification,
    WorkflowValueBinding,
    WorkflowValueReference,
    create_workflow_input_event,
)
from tests.model_authorization import generate_workflow_candidate

ROOT = Path(__file__).parents[2]

WORKFLOW_DOCUMENTS = tuple(sorted((ROOT / "examples").glob("**/workflows/*.json")))

ENGINE_EVENT_TYPES = frozenset(
    {
        WORKFLOW_INPUT_EVENT_TYPE,
        WORKFLOW_INPUT_RESOLVED_EVENT_TYPE,
        INPUT_SENSITIVITY_EVENT_TYPE,
        LINEAGE_EVENT_TYPE,
    }
)
"""The events the engine reads from a run's context for itself."""

STRATEGY_EVENT_TYPES = frozenset({"strategy.execution.started", "strategy.execution.completed"})
"""The events the executor records around every strategy it runs."""

MODEL = "deterministic/echo"

STORY = "The old ones wait and dream beneath the waves."


# What the shipped workflows read


def reads(
    step: dict[str, JsonValue],
) -> list[str]:
    """Return where one step of a workflow document reads each of its values from."""

    found: list[str] = []
    specification = cast(dict[str, JsonValue], step["specification"])
    template = cast(dict[str, JsonValue], specification.get("template") or {})

    for binding in cast(list[dict[str, JsonValue]], template.get("bindings") or []):
        if "event_type" in binding:
            found.append(f"context {binding['event_type']}")
        else:
            found.append("input")

    for given in cast(list[dict[str, JsonValue]], step.get("inputs") or []):
        source = cast(dict[str, JsonValue], given["source"])

        if "event_type" in source:
            found.append(f"context {source['event_type']}")
        elif "value" in source:
            found.append("constant")
        elif "name" in source:
            found.append("step")
        else:
            found.append(f"unknown {sorted(source)}")

    return found


def test_every_shipped_workflow_reads_only_the_runs_input_by_name() -> None:
    assert len(WORKFLOW_DOCUMENTS) == 22

    by_name: set[str] = set()

    for path in WORKFLOW_DOCUMENTS:
        document = json.loads(path.read_text(encoding="utf-8"))

        for step in document["steps"]:
            for read in reads(step):
                assert not read.startswith("unknown"), (path.name, read)

                if read.startswith("context "):
                    by_name.add(read.removeprefix("context "))

    assert by_name == {WORKFLOW_INPUT_EVENT_TYPE}


# What each step sends


def echoed(
    number: int,
    prompt: str,
) -> str:
    """Return what the echo model answers the prompt it was given as its numbered one."""

    return f"[{number}] {' '.join(prompt.split()[:4])}"


class EchoModel:
    """Answer each prompt with a numbered echo of it, and keep every prompt."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Return the prompt's number and its first words."""

        self.prompts.append(prompt.text)
        text = echoed(len(self.prompts), prompt.text)

        return ModelResponse(
            text=text,
            provider="deterministic",
            model="echo",
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            latency_ms=0,
            estimated_cost_usd=0.0,
        )


def prompt_step(
    number: int,
    text: str,
    *,
    bindings: tuple[PromptBinding | PromptInputBinding, ...],
    inputs: tuple[WorkflowInputBinding, ...] = (),
    after: tuple[UUID, ...] = (),
) -> WorkflowStepSpecification:
    """Return a context prompt step that outputs the model's reply as `reply`."""

    return WorkflowStepSpecification(
        id=UUID(int=number),
        specification=ContextPromptStrategySpec(
            metadata=StrategyMetadata(
                id=UUID(int=100 + number),
                name=f"step {number}",
                description=f"Step {number}.",
                version="1.0.0",
            ),
            template=PromptTemplate(text=text, bindings=bindings),
            model_selection=PortfolioModelSelection(requirements=ModelRequirements()),
        ),
        depends_on=after,
        inputs=inputs,
        outputs=(WorkflowValueBinding(name="reply"),),
    )


def reply_of(
    number: int,
    name: str = "reply",
) -> WorkflowInputBinding:
    """Bind an input to a step's reply, by the step's ID."""

    return WorkflowInputBinding(
        name=name,
        source=WorkflowValueReference(producer_step_id=UUID(int=number), name="reply"),
    )


STORY_BINDING = PromptBinding(
    variable_name="story",
    event_type=WORKFLOW_INPUT_EVENT_TYPE,
    field_name="input",
)

PROMPTED = WorkflowSpecification(
    metadata=WorkflowMetadata(
        id=UUID("c1620000-0000-4000-8000-000000000001"),
        name="prompted",
        description="Prompt steps reading by name, from named steps and from constants.",
        version="1.0.0",
    ),
    steps=(
        prompt_step(1, "Summarize: {story}", bindings=(STORY_BINDING,)),
        prompt_step(
            2,
            "Title {summary} after {story}",
            bindings=(
                PromptInputBinding(variable_name="summary", input_name="summary"),
                STORY_BINDING,
            ),
            inputs=(reply_of(1, "summary"),),
            after=(UUID(int=1),),
        ),
        prompt_step(
            3,
            "Rewrite {story} as {tone}",
            bindings=(
                STORY_BINDING,
                PromptInputBinding(variable_name="tone", input_name="tone"),
            ),
            inputs=(WorkflowInputBinding(name="tone", source=WorkflowConstantValue(value="dry")),),
        ),
        prompt_step(
            4,
            "{title} / {rewrite}",
            bindings=(
                PromptInputBinding(variable_name="title", input_name="title"),
                PromptInputBinding(variable_name="rewrite", input_name="rewrite"),
            ),
            inputs=(reply_of(2, "title"), reply_of(3, "rewrite")),
            after=(UUID(int=2), UUID(int=3)),
        ),
    ),
    result=WorkflowValueReference(producer_step_id=UUID(int=4), name="reply"),
)


def initial_context() -> Context:
    """Return a run's initial context: its input, and the label it was given."""

    return Context(
        events=(
            create_workflow_input_event(STORY, producer="test"),
            create_input_sensitivity_event(Sensitivity.INTERNAL, producer="test"),
        )
    )


def run_prompted() -> tuple[WorkflowRun, EchoModel]:
    """Run the prompted workflow, and return the run and its model."""

    model = EchoModel()
    candidate = generate_workflow_candidate(
        specification=PROMPTED,
        catalog=ModelCatalog(
            models=(
                ModelMetadata(
                    provider="deterministic",
                    model="echo",
                    display_name="Echo",
                    context_window_tokens=8_192,
                ),
            )
        ),
        registry=LanguageModelRegistry(models={MODEL: model}),
    )

    return asyncio.run(WorkflowRunner().run(candidate, initial_context())), model


def test_each_step_sends_what_it_reads_from_named_steps_constants_and_the_input() -> None:
    run, model = run_prompted()

    assert sorted(model.prompts[:2]) == sorted([f"Summarize: {STORY}", f"Rewrite {STORY} as dry"])
    assert model.prompts[2:] == [
        f"Title {run_reply(run, 1)} after {STORY}",
        f"{run_reply(run, 2)} / {run_reply(run, 3)}",
    ]
    assert run_reply(run, 4) == echoed(4, model.prompts[3])


def run_reply(
    run: WorkflowRun,
    number: int,
) -> JsonValue:
    """Return what one step of a run replied."""

    step = next(step for step in run.steps if step.step_id == UUID(int=number))

    return next(value.value for value in step.values if value.name == "reply")


def test_past_the_initial_context_a_log_holds_only_what_strategies_produced() -> None:
    run, _ = run_prompted()
    initial = run.initial_context.events
    produced = run.final_context.events[len(initial) :]

    assert run.final_context.events[: len(initial)] == initial
    assert {event.event_type for event in produced} == STRATEGY_EVENT_TYPES
    assert not ENGINE_EVENT_TYPES & {event.event_type for event in produced}


# What a step reads by name from an earlier step's events


def field_step(
    number: int,
    event_type: str,
    field_name: str,
    *,
    writes: str | None = None,
    after: tuple[UUID, ...] = (),
) -> WorkflowCandidateStep:
    """Return a step that reads one field of the latest event of a type, by name."""

    return WorkflowCandidateStep(
        id=UUID(int=number),
        strategy=EventFieldStrategy(
            metadata=StrategyMetadata(
                id=UUID(int=200 + number),
                name=f"field {number}",
                description=f"Read field {number}.",
                version="1.0.0",
            ),
            event_type=event_type,
            field_name=field_name,
            output_event_type=writes,
        ),
        depends_on=after,
        outputs=(WorkflowValueBinding(name="value"),),
    )


NOTED = WorkflowCandidate(
    metadata=WorkflowMetadata(
        id=UUID("c1620000-0000-4000-8000-000000000002"),
        name="noted",
        description="A step reading by name an event an earlier step wrote.",
        version="1.0.0",
    ),
    steps=(
        field_step(1, WORKFLOW_INPUT_EVENT_TYPE, "input", writes="note.written"),
        field_step(2, "note.written", "value", after=(UUID(int=1),)),
    ),
)


def test_a_step_reads_by_name_an_event_an_earlier_step_wrote() -> None:
    run = asyncio.run(WorkflowRunner().run(NOTED, initial_context()))

    second = next(step for step in run.steps if step.step_id == UUID(int=2))

    assert [value.value for value in second.values] == [STORY]
    assert {event.event_type for event in run.final_context.events} >= {"note.written"}

    produced = run.final_context.events[len(run.initial_context.events) :]

    assert not ENGINE_EVENT_TYPES & {event.event_type for event in produced}
