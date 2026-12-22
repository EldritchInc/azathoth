"""Tests for the memory a step declares it reads (ADR 0172).

A step whose model's prompt is rendered from a template may declare reads:
of a wiki subject's page, of the pages linked from it up to three hops
away, of a topic, of what the wiki recalls of a question, or of the mutable
context. Each read fills one variable of the template, at most `max_tokens`
long. A read names its subject or question, or the step input that holds
it. A step that declares no reads serializes, and digests, as it always did.
"""

from typing import Any
from uuid import UUID

import pytest
from pydantic import TypeAdapter, ValidationError

from azathoth.prompting import (
    ContextDecisionStrategySpec,
    ContextPromptStrategySpec,
    FixedModelSelection,
    PortfolioModelSelection,
    PromptBinding,
    PromptInputBinding,
    PromptTemplate,
)
from azathoth.providers import (
    ChoiceQuestion,
    DecisionChoice,
    ModelModality,
    ModelRequirements,
)
from azathoth.strategies import StrategyMetadata
from azathoth.tools import ToolRequirement
from azathoth.workflows import (
    MAX_LINK_HOPS,
    MAX_READ_TOKENS,
    ContextRead,
    LinksRead,
    MemoryRead,
    MemoryReadKind,
    PageRead,
    RecallRead,
    ToolStepSpecification,
    TopicRead,
    WorkflowStepSpecification,
)
from azathoth.workflows.value import WorkflowConstantValue, WorkflowInputBinding

STEP_ID = UUID("8a000000-0000-4000-8000-000000000601")

STRATEGY_ID = UUID("8a000000-0000-4000-8000-000000000602")

SUBJECT = UUID("8a000000-0000-4000-8000-000000000603")

METADATA = StrategyMetadata(id=STRATEGY_ID, name="reply", description="Reply to a ticket.")

TEXT = "About them: {about}\nWhat we hold: {held}\nTicket: {ticket}"

READS: TypeAdapter[MemoryRead] = TypeAdapter(MemoryRead)


def read(
    document: dict[str, Any],
) -> MemoryRead:
    """Return the read a document declares."""

    return READS.validate_python(document)


def template(
    text: str = TEXT,
    *bindings: PromptBinding | PromptInputBinding,
) -> PromptTemplate:
    """Return a template binding `ticket` to the step's input, and any other bindings."""

    return PromptTemplate(
        text=text,
        bindings=(PromptInputBinding(variable_name="ticket", input_name="ticket"), *bindings),
    )


def step(
    *reads: MemoryRead,
    text: str = TEXT,
    bindings: tuple[PromptBinding | PromptInputBinding, ...] = (),
    inputs: tuple[str, ...] = ("ticket",),
) -> WorkflowStepSpecification:
    """Return a prompt step that declares reads."""

    return WorkflowStepSpecification(
        id=STEP_ID,
        specification=ContextPromptStrategySpec(
            metadata=METADATA,
            template=template(text, *bindings),
            model_selection=FixedModelSelection(provider="provider-a", model="thinker"),
        ),
        inputs=tuple(
            WorkflowInputBinding(name=name, source=WorkflowConstantValue(value="a value"))
            for name in inputs
        ),
        reads=reads,
    )


ABOUT = PageRead(variable="about", subject=SUBJECT, max_tokens=800)

HELD = ContextRead(variable="held", key="tone", max_tokens=200)


# Each kind of read


def test_a_page_read_names_its_subject() -> None:
    page = read({"kind": "page", "variable": "about", "subject": str(SUBJECT), "max_tokens": 800})

    assert page == ABOUT
    assert page.kind is MemoryReadKind.PAGE


def test_a_links_read_walks_one_hop_unless_told_more() -> None:
    links = read({"kind": "links", "variable": "about", "subject": str(SUBJECT), "max_tokens": 9})

    assert isinstance(links, LinksRead)
    assert links.hops == 1
    assert MAX_LINK_HOPS == 3
    assert LinksRead(variable="about", subject=SUBJECT, hops=3, max_tokens=9).hops == 3


@pytest.mark.parametrize("hops", [0, 4])
def test_a_links_read_walks_one_to_three_hops(
    hops: int,
) -> None:
    with pytest.raises(ValidationError):
        LinksRead(variable="about", subject=SUBJECT, hops=hops, max_tokens=9)


def test_a_topic_read_walks_one_level_unless_told_more() -> None:
    topic = read({"kind": "topic", "variable": "about", "subject": str(SUBJECT), "max_tokens": 9})

    assert isinstance(topic, TopicRead)
    assert topic.depth == 1

    with pytest.raises(ValidationError):
        TopicRead(variable="about", subject=SUBJECT, depth=9, max_tokens=9)


def test_a_recall_read_names_what_it_asks_and_how_many_it_recalls() -> None:
    recall = read({"kind": "recall", "variable": "about", "asked": "Eris", "max_tokens": 9})

    assert isinstance(recall, RecallRead)
    assert (recall.asked, recall.limit) == ("Eris", 10)

    with pytest.raises(ValidationError):
        RecallRead(variable="about", asked="Eris", limit=51, max_tokens=9)

    with pytest.raises(ValidationError):
        RecallRead(variable="about", asked="", max_tokens=9)


def test_a_context_read_names_a_key_or_reads_the_whole_slice() -> None:
    assert read({"kind": "context", "variable": "held", "key": "tone", "max_tokens": 200}) == HELD
    assert ContextRead(variable="held", max_tokens=200).key is None

    with pytest.raises(ValidationError, match="A context key is one line"):
        ContextRead(variable="held", key=" tone", max_tokens=200)


# What every read holds


def test_a_read_names_its_subject_or_the_input_that_holds_it() -> None:
    from_input = PageRead(variable="about", subject_input="customer", max_tokens=9)

    assert (from_input.subject, from_input.subject_input) == (None, "customer")

    with pytest.raises(ValidationError, match="names its subject or the input that holds it"):
        PageRead(variable="about", max_tokens=9)

    with pytest.raises(ValidationError, match="names its subject or the input that holds it"):
        PageRead(variable="about", subject=SUBJECT, subject_input="customer", max_tokens=9)


def test_a_recall_names_what_it_asks_or_the_input_that_holds_it() -> None:
    assert RecallRead(variable="about", asked_input="question", max_tokens=9).asked is None

    with pytest.raises(ValidationError, match="names what it asks or the input that holds it"):
        RecallRead(variable="about", max_tokens=9)

    with pytest.raises(ValidationError, match="names what it asks or the input that holds it"):
        RecallRead(variable="about", asked="Eris", asked_input="question", max_tokens=9)


def test_a_read_has_a_budget_of_tokens() -> None:
    assert MAX_READ_TOKENS == 32_000
    assert PageRead(variable="about", subject=SUBJECT, max_tokens=MAX_READ_TOKENS).max_tokens == (
        MAX_READ_TOKENS
    )

    with pytest.raises(ValidationError):
        read({"kind": "page", "variable": "about", "subject": str(SUBJECT)})

    for tokens in (0, MAX_READ_TOKENS + 1):
        with pytest.raises(ValidationError):
            PageRead(variable="about", subject=SUBJECT, max_tokens=tokens)


@pytest.mark.parametrize("variable", ["", "two words", "1st", "a.b", "a{b}"])
def test_a_read_fills_a_variable_named_as_python_names_are(
    variable: str,
) -> None:
    with pytest.raises(ValidationError):
        PageRead(variable=variable, subject=SUBJECT, max_tokens=9)


def test_a_read_of_no_kind_or_with_fields_it_does_not_take_is_refused() -> None:
    with pytest.raises(ValidationError):
        read({"kind": "rumor", "variable": "about", "max_tokens": 9})

    with pytest.raises(ValidationError):
        read({"kind": "context", "variable": "held", "max_tokens": 9, "hops": 2})


# Steps that read


def test_a_step_with_reads_keeps_them_in_its_document() -> None:
    reading = step(ABOUT, HELD)
    document = reading.model_dump(mode="json")

    assert document["reads"] == [
        {
            "kind": "page",
            "variable": "about",
            "subject": str(SUBJECT),
            "max_tokens": 800,
        },
        {"kind": "context", "variable": "held", "key": "tone", "max_tokens": 200},
    ]
    assert WorkflowStepSpecification.model_validate(document) == reading


def test_a_read_serializes_without_what_it_does_not_name() -> None:
    from_input = PageRead(variable="about", subject_input="customer", max_tokens=9)

    assert READS.dump_python(from_input, mode="json") == {
        "kind": "page",
        "variable": "about",
        "subject_input": "customer",
        "max_tokens": 9,
    }
    assert READS.dump_python(ContextRead(variable="held", max_tokens=9), mode="json") == {
        "kind": "context",
        "variable": "held",
        "max_tokens": 9,
    }


def test_reads_are_part_of_what_a_step_is() -> None:
    plain = step(text="Ticket: {ticket}")
    reading = step(HELD, text="Ticket: {ticket} {held}")

    assert "reads" not in plain.model_dump(mode="json")
    assert plain.definition_digest != reading.definition_digest


def test_a_decision_step_may_read_too() -> None:
    decision = WorkflowStepSpecification(
        id=STEP_ID,
        specification=ContextDecisionStrategySpec(
            metadata=METADATA,
            template=template("Ticket: {ticket}\nWhat we hold: {held}"),
            questions=(
                ChoiceQuestion(
                    name="queue",
                    instructions="Which team?",
                    choices=(DecisionChoice(value="billing"), DecisionChoice(value="shipping")),
                ),
            ),
            model_selection=PortfolioModelSelection(
                requirements=ModelRequirements(
                    required_output_modalities=frozenset({ModelModality.DECISION})
                )
            ),
        ),
        inputs=(WorkflowInputBinding(name="ticket", source=WorkflowConstantValue(value="x")),),
        reads=(HELD,),
    )

    assert decision.reads == (HELD,)


# What a step's reads are checked for


def test_a_tool_step_reads_nothing() -> None:
    with pytest.raises(ValidationError, match="only a step whose prompt a template renders"):
        WorkflowStepSpecification(
            id=STEP_ID,
            specification=ToolStepSpecification(
                requirement=ToolRequirement(name="word_count", version="1.0.0", runtime="python")
            ),
            reads=(HELD,),
        )


def test_a_read_fills_a_variable_its_template_uses() -> None:
    with pytest.raises(
        ValidationError,
        match=(
            f"Workflow step {STEP_ID} reads into variable 'held', which its template does not use"
        ),
    ):
        step(HELD, text="Ticket: {ticket}")


def test_a_read_fills_a_variable_no_binding_fills() -> None:
    with pytest.raises(
        ValidationError,
        match=f"Workflow step {STEP_ID} binds variable 'held' and reads into it too",
    ):
        step(
            HELD,
            text="Ticket: {ticket} {held}",
            bindings=(PromptBinding(variable_name="held", event_type="x.y", field_name="z"),),
        )


def test_a_step_reads_into_each_variable_once() -> None:
    with pytest.raises(
        ValidationError,
        match=f"Workflow step {STEP_ID} reads into variable 'held' more than once",
    ):
        step(HELD, ContextRead(variable="held", max_tokens=9), text="Ticket: {ticket} {held}")


def test_a_read_names_an_input_the_step_declares() -> None:
    reading = PageRead(variable="about", subject_input="customer", max_tokens=9)

    assert step(reading, text="{ticket} {about}", inputs=("ticket", "customer")).reads == (reading,)

    with pytest.raises(
        ValidationError,
        match=(
            f"Workflow step {STEP_ID} reads variable 'about' from input 'customer', "
            "which the step does not declare"
        ),
    ):
        step(reading, text="{ticket} {about}")


def test_a_read_into_a_variable_used_with_a_format_is_still_used() -> None:
    assert step(HELD, text="Ticket: {ticket} {held!s:>10}").reads == (HELD,)
