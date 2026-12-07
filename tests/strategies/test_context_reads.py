"""Tests that every strategy declares what it reads from the run's context by name (ADR 0162).

A step reads from named steps through its bound inputs, and from the run's
context by an event's name. Each strategy declares those names as
`context_reads`: a prompt or a decision template the event types its
event-field bindings name, an `EventFieldStrategy` its one event type, and
a tool or a fixed prompt none. A strategy that declares nothing reads
nothing by name, and a replayed strategy reads what the strategy it stands
in for reads.
"""

from uuid import UUID

from azathoth.context import Context
from azathoth.prompting import (
    ContextDecisionStrategy,
    ContextPromptStrategy,
    PromptBinding,
    PromptInputBinding,
    PromptStrategy,
    PromptTemplate,
)
from azathoth.providers import LanguageModelRegistry, ModelCatalog, ModelMetadata, Prompt
from azathoth.strategies import (
    EventFieldStrategy,
    ReadsContext,
    StrategyMetadata,
    StrategyOutcome,
    context_reads,
)
from azathoth.workflows import WORKFLOW_INPUT_EVENT_TYPE
from azathoth.workflows.replaying import ReplayedStrategy
from tests.examples.test_decision_triage_example import TriageModel
from tests.model_authorization import generate_workflow_candidate
from tests.workflows.test_constant_inputs import RecordingModel, echo_strategy
from tests.workflows.test_step_reads_contract import PROMPTED

METADATA = StrategyMetadata(
    id=UUID("c1620000-0000-4000-8000-000000000101"),
    name="reader",
    description="Read the context.",
    version="1.0.0",
)

TEMPLATE = PromptTemplate(
    text="{story} {note} {summary}",
    bindings=(
        PromptBinding(
            variable_name="story", event_type=WORKFLOW_INPUT_EVENT_TYPE, field_name="input"
        ),
        PromptBinding(variable_name="note", event_type="note.written", field_name="value"),
        PromptInputBinding(variable_name="summary", input_name="summary"),
    ),
)


class Undeclared:
    """A strategy of someone's own that says nothing of what it reads."""

    @property
    def metadata(self) -> StrategyMetadata:
        """Return its metadata."""

        return METADATA

    async def run(
        self,
        context: Context,
    ) -> StrategyOutcome:
        """Return how many events it was given."""

        return StrategyOutcome(output=len(context.events))


def test_a_template_reads_the_event_types_its_event_field_bindings_name() -> None:
    assert TEMPLATE.context_reads == frozenset({WORKFLOW_INPUT_EVENT_TYPE, "note.written"})
    assert PromptTemplate(text="plain").context_reads == frozenset()


def test_a_context_prompt_reads_what_its_template_reads() -> None:
    strategy = ContextPromptStrategy(
        metadata=METADATA,
        template=TEMPLATE,
        language_model=RecordingModel(),
    )

    assert isinstance(strategy, ReadsContext)
    assert context_reads(strategy) == TEMPLATE.context_reads


def test_a_decision_reads_what_its_template_reads() -> None:
    strategy = ContextDecisionStrategy(
        metadata=METADATA,
        template=TEMPLATE,
        questions=(),
        decision_model=TriageModel(),
    )

    assert context_reads(strategy) == TEMPLATE.context_reads


def test_a_fixed_prompt_and_a_tool_read_nothing_by_name() -> None:
    fixed = PromptStrategy(
        metadata=METADATA,
        prompt=Prompt(text="Answer."),
        language_model=RecordingModel(),
    )

    assert context_reads(fixed) == frozenset()
    assert context_reads(echo_strategy()) == frozenset()
    assert isinstance(echo_strategy(), ReadsContext)


def test_an_event_field_strategy_reads_its_one_event_type() -> None:
    strategy = EventFieldStrategy(
        metadata=METADATA,
        event_type="note.written",
        field_name="value",
    )

    assert context_reads(strategy) == frozenset({"note.written"})


def test_a_strategy_that_declares_nothing_reads_nothing_by_name() -> None:
    assert not isinstance(Undeclared(), ReadsContext)
    assert context_reads(Undeclared()) == frozenset()


def test_a_replayed_strategy_reads_what_the_strategy_it_stands_in_for_reads() -> None:
    reader = EventFieldStrategy(metadata=METADATA, event_type="note.written", field_name="value")

    replayed = ReplayedStrategy(strategy=reader, outcome=StrategyOutcome(output=1))

    assert context_reads(replayed) == frozenset({"note.written"})
    assert context_reads(
        ReplayedStrategy(strategy=Undeclared(), outcome=StrategyOutcome(output=1))
    ) == (frozenset())


def test_each_generated_step_declares_what_its_document_names() -> None:
    candidate = generate_workflow_candidate(
        specification=PROMPTED,
        catalog=ModelCatalog(
            models=(ModelMetadata(provider="deterministic", model="echo", display_name="Echo"),)
        ),
        registry=LanguageModelRegistry(models={"deterministic/echo": RecordingModel()}),
    )

    assert [context_reads(step.strategy) for step in candidate.steps] == [
        frozenset({WORKFLOW_INPUT_EVENT_TYPE}),
        frozenset({WORKFLOW_INPUT_EVENT_TYPE}),
        frozenset({WORKFLOW_INPUT_EVENT_TYPE}),
        frozenset(),
    ]
