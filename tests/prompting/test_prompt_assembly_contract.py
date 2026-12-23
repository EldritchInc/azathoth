"""Contract tests pinning how a prompt step builds its prompt and its replay key today.

Memory in a step (ADR 0172) adds declared reads to prompt steps, rendered
into the prompt and named in its replay key. These tests pin what a step
that declares no reads sends, the key its answers are kept under, and the
digests of its definition, so that every change to them is a deliberate one.
"""

from uuid import UUID

from azathoth.context import Context, ContextEvent
from azathoth.prompting import (
    REPLAY_KEY_VERSION,
    ContextPromptStrategy,
    ContextPromptStrategySpec,
    FixedModelSelection,
    ModelBinding,
    PromptBinding,
    PromptInputBinding,
    PromptOutputFormat,
    PromptTemplate,
    prompt_replay_key,
)
from azathoth.prompting.models import WORKFLOW_INPUT_BOUND_EVENT_TYPE
from azathoth.providers import DeterministicLanguageModel, Prompt
from azathoth.revisions.digest import json_digest
from azathoth.strategies import StrategyMetadata
from azathoth.workflows import WorkflowStepSpecification
from azathoth.workflows.value import WorkflowConstantValue, WorkflowInputBinding

STEP_ID = UUID("8a000000-0000-4000-8000-000000000001")

STRATEGY_ID = UUID("8a000000-0000-4000-8000-000000000002")

MODEL = "provider-a/thinker"

TEMPLATE = PromptTemplate(
    text='Ticket: {ticket}\nMessage: {message}\nReply as {{"verdict": "…"}}.',
    bindings=(
        PromptInputBinding(variable_name="ticket", input_name="ticket"),
        PromptBinding(
            variable_name="message",
            event_type="customer.message.received",
            field_name="message",
        ),
    ),
)

CONTEXT = Context(
    events=(
        ContextEvent(
            event_type=WORKFLOW_INPUT_BOUND_EVENT_TYPE,
            payload={"name": "ticket", "value": "an earlier ticket"},
            producer="runner",
        ),
        ContextEvent(
            event_type="customer.message.received",
            payload={"message": "Where is my order?"},
            producer="test",
        ),
        ContextEvent(
            event_type=WORKFLOW_INPUT_BOUND_EVENT_TYPE,
            payload={"name": "ticket", "value": {"subject": "Rückgabe", "lines": [1, 2]}},
            producer="runner",
        ),
    )
)

RENDERED = (
    'Ticket: {"subject":"Rückgabe","lines":[1,2]}\n'
    "Message: Where is my order?\n"
    'Reply as {"verdict": "…"}.'
)

PROMPT_KEY = "e11d0b5aa5701ce4f0866738ec8a6269820899e7b4ca609fd83e6fa09fe66883"
"""The replay key of the rendered prompt, sent to the thinker and read as text."""

STEP_DOCUMENT = {
    "id": str(STEP_ID),
    "specification": {
        "metadata": {
            "id": str(STRATEGY_ID),
            "name": "triage",
            "description": "Triage a ticket.",
            "version": "1.0.0",
        },
        "template": {
            "text": TEMPLATE.text,
            "bindings": [
                {"variable_name": "ticket", "input_name": "ticket"},
                {
                    "variable_name": "message",
                    "event_type": "customer.message.received",
                    "field_name": "message",
                },
            ],
        },
        "model_selection": {"provider": "provider-a", "model": "thinker"},
    },
    "depends_on": [],
    "inputs": [{"name": "ticket", "source": {"value": "a ticket"}}],
    "outputs": [],
    "conditions": [],
    "retry_policy": {
        "max_attempts": 1,
        "initial_delay_seconds": 0.0,
        "backoff_multiplier": 1.0,
        "maximum_delay_seconds": None,
    },
    "failure_policy": "fail_workflow",
}

STEP_DIGEST = "85d8433f7fb494b9cb4c5542ceccaed1fb58c2716387388d23287dbe725908cf"
"""The digest of the step's document, which is also its definition's."""


def metadata() -> StrategyMetadata:
    """Return the metadata of the step these tests build."""

    return StrategyMetadata(id=STRATEGY_ID, name="triage", description="Triage a ticket.")


def step() -> WorkflowStepSpecification:
    """Return a prompt step that declares no reads."""

    return WorkflowStepSpecification(
        id=STEP_ID,
        specification=ContextPromptStrategySpec(
            metadata=metadata(),
            template=TEMPLATE,
            model_selection=FixedModelSelection(provider="provider-a", model="thinker"),
        ),
        inputs=(
            WorkflowInputBinding(name="ticket", source=WorkflowConstantValue(value="a ticket")),
        ),
    )


def strategy(*, binding: ModelBinding | None = None) -> ContextPromptStrategy:
    """Return the step's strategy, bound to the thinker unless told otherwise."""

    return ContextPromptStrategy(
        metadata=metadata(),
        template=TEMPLATE,
        language_model=DeterministicLanguageModel(provider="provider-a", model="thinker"),
        model_binding=binding,
    )


def test_a_template_renders_strings_as_they_are_and_other_values_as_compact_json() -> None:
    assert TEMPLATE.render(CONTEXT) == Prompt(text=RENDERED)


def test_a_prompt_of_text_serializes_as_its_text_alone() -> None:
    assert TEMPLATE.render(CONTEXT).model_dump(mode="json") == {"text": RENDERED}


def test_a_template_reads_the_event_types_its_event_bindings_name() -> None:
    assert TEMPLATE.context_reads == frozenset({"customer.message.received"})


def test_a_replay_key_digests_the_model_the_prompt_and_how_the_answer_is_read() -> None:
    key = prompt_replay_key(
        model=MODEL,
        prompt=Prompt(text=RENDERED),
        output_format=PromptOutputFormat.TEXT,
    )

    assert REPLAY_KEY_VERSION == 1
    assert key == json_digest(
        {
            "version": 1,
            "model": MODEL,
            "request": {"prompt": {"text": RENDERED}},
            "reading": {"output_format": "text"},
        }
    )
    assert key == PROMPT_KEY


def test_a_replay_key_changes_with_the_model_its_effort_the_prompt_and_the_reading() -> None:
    keys = {
        prompt_replay_key(model=model, prompt=Prompt(text=text), output_format=output_format)
        for model in (MODEL, f"{MODEL}@low", "provider-b/thinker")
        for text in (RENDERED, f"{RENDERED} ")
        for output_format in PromptOutputFormat
    }

    assert len(keys) == 3 * 2 * len(PromptOutputFormat)


def test_a_prompt_step_keys_its_answers_by_the_prompt_it_would_send() -> None:
    bound = strategy(binding=ModelBinding(identifier=MODEL))

    assert bound.replay_key(CONTEXT) == PROMPT_KEY
    assert strategy().replay_key(CONTEXT) is None


def test_a_prompt_step_without_reads_serializes_as_it_always_has() -> None:
    assert step().model_dump(mode="json") == STEP_DOCUMENT


def test_a_prompt_step_without_reads_keeps_its_digests() -> None:
    assert json_digest(step().model_dump(mode="json")) == STEP_DIGEST
    assert step().definition_digest == STEP_DIGEST
