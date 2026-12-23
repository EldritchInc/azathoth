"""Tests that a step's memory is read as its run reads, rendered, and recorded (ADR 0172).

Each read is rendered as lines: a page's subject, then a line for each
claim with its claim ID, confidence and lifetime, an overlay in place of
the claim it covers; a context value as its key and JSON. Only what the
run may see is shown, through the wiki's grants for both. A read longer
than its budget is cut, saying how many lines were. Each lands in the
step's context as a `memory.read` event, which fills its variable when the
template renders, beside the step's bound inputs, never in the run's log.

A step run records what each read read, by its digest, and a journaled run
records the reads themselves before the step's first attempt, so a run
resumed before the step's layer commits gives it what it read then. What a
step's model is asked, memory and all, is what its answers are kept under.
"""

import asyncio
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest

from azathoth.context import (
    Caller,
    Context,
    ContextEvent,
    LineageRun,
    RunLineage,
    create_input_sensitivity_event,
    create_run_caller_event,
)
from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    ContextWriter,
    InMemoryContextRepository,
    run_slice,
)
from azathoth.mutable_context.memory import tree_slice
from azathoth.prompting import (
    MEMORY_READ_EVENT_TYPE,
    ContextPromptStrategy,
    ContextPromptStrategySpec,
    ModelBinding,
    PortfolioModelSelection,
    PromptBinding,
    PromptInputBinding,
    PromptOutputFormat,
    PromptTemplate,
    prompt_replay_key,
)
from azathoth.providers import (
    LanguageModel,
    LanguageModelRegistry,
    ModelCatalog,
    ModelMetadata,
    ModelRequirements,
    ModelResponse,
    Prompt,
)
from azathoth.revisions import json_digest
from azathoth.sensitivity import Sensitivity
from azathoth.strategies import StrategyMetadata
from azathoth.wiki import (
    Claim,
    CompartmentGrant,
    InMemoryCompartmentGrants,
    InMemoryRunMemory,
    InMemoryWikiRepository,
    Reader,
    SubmissionKind,
    WikiAccess,
    caller_compartment,
    run_reader,
    topic_scope,
)
from azathoth.workflows import (
    WORKFLOW_INPUT_EVENT_TYPE,
    ContextRead,
    InMemoryRunJournalRepository,
    JournalMemoryRead,
    LinksRead,
    MemoryAccess,
    MemoryReadKind,
    PageRead,
    RecallRead,
    RecordedRead,
    RunResumeError,
    TopicRead,
    WorkflowConstantValue,
    WorkflowInputBinding,
    WorkflowMemoryReadError,
    WorkflowMetadata,
    WorkflowRunner,
    WorkflowSpecification,
    WorkflowStepSpecification,
    WorkflowStepStatus,
    WorkflowValueBinding,
    WorkflowValueReference,
    create_workflow_input_event,
    describe_recorded,
    providing_memory,
    read_memory,
    resume_point,
)
from azathoth.workflows.memory import (
    claim_line,
    context_lines,
    cut_to,
    page_lines,
    read_step_memory,
)
from tests.model_authorization import generate_workflow_candidate
from tests.wiki.test_wiki_pages import COMMUTES, accepted, claim
from tests.wiki.test_wiki_shapes import GIVEN, short_lived
from tests.wiki.test_wiki_storage import PARK, ROUTE
from tests.workflows.test_step_reads_contract import MODEL, STORY, EchoModel

ALICE = Caller(principal="Alice", authenticated=True)

STEP_ID = UUID("8a000000-0000-4000-8000-000000000801")

NOW = GIVEN.replace(year=2027)

HOUR = timedelta(hours=1)


Stores = tuple[InMemoryWikiRepository, InMemoryRunMemory]


@pytest.fixture
def stores() -> Stores:
    """Return a wiki holding the route home, the park it passes and its topic."""

    kept = (InMemoryWikiRepository(), InMemoryRunMemory())
    accepted(
        kept,
        claim(ROUTE.id, value={"route": "Neptune Ave"}),
        claim(ROUTE.id, "passes", {"side": "north"}, PARK.id),
        claim(ROUTE.id, topic_scope(COMMUTES.id), True, COMMUTES.id),
        subjects=(ROUTE, PARK, COMMUTES),
    )
    accepted(kept, claim(PARK.id, "open", "dawn to dusk"))

    return kept


@pytest.fixture
def memory(
    stores: Stores,
) -> Iterator[MemoryAccess]:
    """Return the wiki, with team:a granted Alice, and an empty mutable context."""

    grants = InMemoryCompartmentGrants()
    grants.grant(CompartmentGrant(principal="Alice", compartment="team:a", granted_at=GIVEN))

    yield MemoryAccess(WikiAccess(*stores, grants), InMemoryContextRepository())


def alices(
    memory: MemoryAccess,
    label: Sensitivity | None = None,
) -> Reader:
    """Return what a run Alice started reads as."""

    return memory.wiki.reader(lineage(label).step(step_id=STEP_ID, attempt=1))


def lineage(
    label: Sensitivity | None = None,
) -> RunLineage:
    """Return the lineage of a root run Alice started, labelled as given."""

    run = LineageRun(workflow_id=UUID(int=1), run_id=UUID(int=2))

    return RunLineage(run=run, depth=0, root=run, caller=ALICE, sensitivity=label)


def read(
    memory: MemoryAccess,
    *reads: Any,
    context: Context | None = None,
    reader: Reader | None = None,
) -> list[dict[str, Any]]:
    """Read memory as Alice's run does, and return each event's payload."""

    events = read_memory(
        reads,
        step_id=STEP_ID,
        context=context if context is not None else Context(),
        access=memory,
        reader=reader if reader is not None else alices(memory),
        at=NOW,
    )

    assert all(event.event_type == MEMORY_READ_EVENT_TYPE for event in events)

    return [dict(event.payload) for event in events]


def put(
    memory: MemoryAccess,
    key: str,
    value: Any,
    *compartments: str,
    sensitivity: Sensitivity | None = None,
) -> None:
    """Set a key of the instance's slice."""

    memory.context.set_value(
        CONTEXT_INSTANCE_SLICE,
        key,
        value,
        written_by=ContextWriter(),
        written_at=GIVEN,
        compartments=compartments or ("everyone",),
        sensitivity=sensitivity,
    )


# Rendering


def test_lines_that_fit_their_budget_are_kept_whole() -> None:
    assert cut_to(["one", "two"], 100) == ("one\ntwo", 0)


def test_lines_past_a_budget_are_cut_saying_how_many() -> None:
    lines = [f"line {number} " + "x" * 30 for number in range(10)]
    text, cut = cut_to(lines, 40)

    assert cut == 8
    assert text == "\n".join([*lines[:2], "… 8 more lines cut"])


def test_a_budget_too_small_for_any_line_is_given_the_note_alone() -> None:
    assert cut_to(["x" * 300, "y"], 2) == ("… 2 more lines cut", 2)


def test_context_values_are_their_keys_and_json() -> None:
    assert context_lines([("tone", "formal"), ("about", {"likes": ["tea"]})], key=None) == [
        'tone = "formal"',
        'about = {"likes": ["tea"]}',
    ]
    assert context_lines([], key="tone") == ["tone: no value"]
    assert context_lines([], key=None) == ["No values are held."]


def test_a_page_is_its_subject_then_a_line_a_claim_then_its_topics(
    memory: MemoryAccess,
) -> None:
    page = memory.wiki.page(ROUTE.id, step=None, reader=Reader.anyone(), at=NOW)
    route, passes = page.claims[0], next(each for each in page.claims if each.scope == "passes")

    assert route.claim is not None and passes.claim is not None
    assert page_lines(page, lambda _: None) == [
        f"{ROUTE.name} ({ROUTE.id})",
        f'- {{"route": "Neptune Ave"}}  [claim {route.claim.id}; timeless]',
        f'- passes: {{"side": "north"}} -> {PARK.name}  [claim {passes.claim.id}; timeless]',
        f"Topics: {COMMUTES.name}",
    ]


def test_an_overlay_stands_in_place_of_the_claim_it_covers(
    stores: Stores,
    memory: MemoryAccess,
) -> None:
    storm = Claim(
        subject_id=PARK.id, scope="open", value="closed for the storm", lifetime=short_lived()
    )
    accepted(stores, storm, kind=SubmissionKind.OVERLAY)
    page = memory.wiki.page(PARK.id, step=None, reader=Reader.anyone(), at=GIVEN + HOUR)
    (standing,) = page.claims

    assert standing.base is not None and standing.overlay is not None
    assert storm.lifetime.until is not None
    assert claim_line(standing, None) == (
        f'- open: "closed for the storm"  [claim {standing.overlay.id}; '
        f"short-lived until {storm.lifetime.until.isoformat()}; "
        f"in place of claim {standing.base.id}]"
    )


# Reading


def test_a_page_read_fills_its_variable_and_says_what_it_read(
    memory: MemoryAccess,
) -> None:
    (payload,) = read(memory, PageRead(variable="about", subject=PARK.id, max_tokens=800))

    assert payload["step_id"] == str(STEP_ID)
    assert payload["variable"] == "about"
    assert payload["kind"] == "page"
    assert payload["target"] == str(PARK.id)
    assert payload["revision"] == memory.wiki.revision()
    assert payload["cut"] == 0
    assert payload["text"].startswith(f'{PARK.name} ({PARK.id})\n- open: "dawn to dusk"')
    assert "Linked from: The way home from NetCost (passes)" in payload["text"]
    assert len(payload["digest"]) == 64


def test_a_links_read_adds_the_pages_its_subject_links_to(
    memory: MemoryAccess,
) -> None:
    (payload,) = read(memory, LinksRead(variable="near", subject=ROUTE.id, max_tokens=800))

    assert payload["text"].startswith(f"{ROUTE.name} ({ROUTE.id})")
    assert f"\n\n{PARK.name} ({PARK.id}) (1 link away)\n" in payload["text"]


def test_a_topic_read_adds_the_page_of_each_subject_in_it(
    memory: MemoryAccess,
) -> None:
    (payload,) = read(memory, TopicRead(variable="kin", subject=COMMUTES.id, max_tokens=800))

    assert payload["text"].startswith(f"{COMMUTES.name} ({COMMUTES.id})\nMembers: {ROUTE.name}")
    assert f"\n\n{ROUTE.name} ({ROUTE.id}) (in the topic, 1 level down)\n" in payload["text"]


def test_a_recall_read_says_what_it_searched_then_each_page(
    memory: MemoryAccess,
) -> None:
    (payload,) = read(memory, RecallRead(variable="known", asked="the park", max_tokens=800))

    assert payload["target"] == "the park"
    assert payload["text"].startswith(
        f'"the park" recalled by subject names, aliases: 1 subject.\n\n{PARK.name} ({PARK.id})\n'
    )


def test_a_recall_that_finds_nothing_says_so(
    memory: MemoryAccess,
) -> None:
    (payload,) = read(memory, RecallRead(variable="known", asked="zzz qqq", max_tokens=800))

    assert payload["text"] == (
        '"zzz qqq" recalled by subject names, aliases, page summaries: nothing found.'
    )


def test_a_read_takes_its_subject_from_the_input_that_holds_it(
    memory: MemoryAccess,
) -> None:
    context = Context(
        events=(
            ContextEvent(
                event_type="workflow.input.bound",
                payload={"name": "place", "value": str(PARK.id)},
                producer="test",
            ),
        )
    )
    (payload,) = read(
        memory,
        PageRead(variable="about", subject_input="place", max_tokens=800),
        context=context,
    )

    assert payload["target"] == str(PARK.id)


def test_an_input_that_holds_no_subject_cannot_be_read(
    memory: MemoryAccess,
) -> None:
    context = Context(
        events=(
            ContextEvent(
                event_type="workflow.input.bound",
                payload={"name": "place", "value": "the park"},
                producer="test",
            ),
        )
    )

    with pytest.raises(WorkflowMemoryReadError, match='holds "the park", not a subject\'s ID'):
        read(
            memory, PageRead(variable="about", subject_input="place", max_tokens=9), context=context
        )


def test_a_read_past_its_budget_is_cut(
    memory: MemoryAccess,
) -> None:
    (payload,) = read(memory, LinksRead(variable="near", subject=ROUTE.id, max_tokens=30))

    assert payload["cut"] > 0
    assert payload["text"].endswith(f"… {payload['cut']} more lines cut")


# The context, through the wiki's grants


def test_a_context_read_shows_what_the_run_may_see(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")
    put(memory, "mine", "Alice's", caller_compartment(ALICE))
    put(memory, "team", "granted", "team:a")
    put(memory, "theirs", "not shown", "team:b")
    put(memory, "secret", "not shown either", sensitivity=Sensitivity.RESTRICTED)

    (payload,) = read(memory, ContextRead(variable="held", max_tokens=800))

    assert payload["text"] == 'mine = "Alice\'s"\nteam = "granted"\ntone = "formal"'
    assert payload["target"] == {"slice": "instance", "key": None}
    assert payload["revision"] == 5


def test_a_restricted_run_sees_restricted_values(
    memory: MemoryAccess,
) -> None:
    put(memory, "secret", "shown", sensitivity=Sensitivity.RESTRICTED)

    (payload,) = read(
        memory,
        ContextRead(variable="held", key="secret", max_tokens=800),
        reader=alices(memory, Sensitivity.RESTRICTED),
    )

    assert payload["text"] == 'secret = "shown"'


def test_a_key_the_run_may_not_see_reads_as_no_value(
    memory: MemoryAccess,
) -> None:
    put(memory, "theirs", "not shown", "team:b")

    (payload,) = read(memory, ContextRead(variable="held", key="theirs", max_tokens=800))

    assert payload["text"] == "theirs: no value"


def test_a_trial_trees_context_read_shows_its_own_values_over_the_instances(
    memory: MemoryAccess,
) -> None:
    run = LineageRun(workflow_id=UUID(int=1), run_id=UUID(int=2))
    trial = RunLineage(run=run, depth=0, root=run, caller=ALICE)
    put(memory, "tone", "formal")
    put(memory, "pace", "slow")
    memory.context.set_value(
        run_slice(run.run_id),
        "tone",
        "trial",
        written_by=ContextWriter.of_run(run.run_id),
        written_at=GIVEN,
    )

    assert tree_slice(trial) == f"run:{run.run_id}"
    assert tree_slice(trial.model_copy(update={"production": True})) is None
    assert tree_slice(None) is None

    (payload,) = [
        dict(event.payload)
        for event in read_memory(
            (ContextRead(variable="held", max_tokens=800),),
            step_id=STEP_ID,
            context=Context(),
            access=memory,
            reader=alices(memory),
            at=NOW,
            over=tree_slice(trial),
        )
    ]

    assert payload["text"] == 'pace = "slow"\ntone = "trial"'
    assert payload["target"] == {"slice": "instance", "key": None, "over": f"run:{run.run_id}"}
    assert payload["revision"] == 2


def test_a_trial_runs_step_is_read_its_trees_values_and_a_production_runs_is_not(
    memory: MemoryAccess,
) -> None:
    run = LineageRun(workflow_id=UUID(int=1), run_id=UUID(int=2))
    trial = RunLineage(run=run, depth=0, root=run, caller=ALICE)
    put(memory, "tone", "formal")
    memory.context.set_value(
        run_slice(run.run_id),
        "tone",
        "trial",
        written_by=ContextWriter.of_run(run.run_id),
        written_at=GIVEN,
    )

    def held(
        lineage: RunLineage,
    ) -> Any:
        read = asyncio.run(
            read_step_memory(
                (ContextRead(variable="held", key="tone", max_tokens=800),),
                step_id=STEP_ID,
                context=Context(),
                access=memory,
                lineage=lineage,
                at=NOW,
            )
        )
        (event,) = read.by_type(MEMORY_READ_EVENT_TYPE)

        return event.payload["text"]

    assert held(trial) == 'tone = "trial"'
    assert held(trial.model_copy(update={"production": True})) == 'tone = "formal"'


def test_a_run_with_no_lineage_reads_what_everyone_may_see() -> None:
    assert run_reader(None, frozenset(), None) == Reader(ceiling=Sensitivity.INTERNAL)


# Rendering into a prompt


def test_a_variable_no_binding_fills_takes_the_latest_read_into_it() -> None:
    template = PromptTemplate(
        text="{held} / {story}",
        bindings=(
            PromptBinding(
                variable_name="story", event_type=WORKFLOW_INPUT_EVENT_TYPE, field_name="input"
            ),
        ),
    )
    context = Context(
        events=(
            create_workflow_input_event(STORY, producer="test"),
            ContextEvent(
                event_type=MEMORY_READ_EVENT_TYPE,
                payload={"variable": "held", "text": "earlier"},
                producer="test",
            ),
            ContextEvent(
                event_type=MEMORY_READ_EVENT_TYPE,
                payload={"variable": "held", "text": 'tone = "formal"'},
                producer="test",
            ),
        )
    )

    assert template.render(context) == Prompt(text=f'tone = "formal" / {STORY}')


def reading_workflow(
    *reads: Any,
) -> WorkflowSpecification:
    """Return a workflow whose one step reads memory, then the run's input."""

    return WorkflowSpecification(
        metadata=WorkflowMetadata(
            id=UUID("8a000000-0000-4000-8000-000000000802"),
            name="reading",
            description="Read memory, then answer.",
            version="1.0.0",
        ),
        steps=(
            WorkflowStepSpecification(
                id=STEP_ID,
                specification=ContextPromptStrategySpec(
                    metadata=StrategyMetadata(
                        id=UUID(int=901), name="answer", description="Answer.", version="1.0.0"
                    ),
                    template=PromptTemplate(
                        text="{held}\nAbout: {place}\n{story}",
                        bindings=(
                            PromptBinding(
                                variable_name="story",
                                event_type=WORKFLOW_INPUT_EVENT_TYPE,
                                field_name="input",
                            ),
                            PromptInputBinding(variable_name="place", input_name="place"),
                        ),
                    ),
                    model_selection=PortfolioModelSelection(requirements=ModelRequirements()),
                ),
                inputs=(
                    WorkflowInputBinding(
                        name="place", source=WorkflowConstantValue(value=str(PARK.id))
                    ),
                    WorkflowInputBinding(name="count", source=WorkflowConstantValue(value=3)),
                ),
                outputs=(WorkflowValueBinding(name="reply"),),
                reads=reads,
            ),
        ),
        result=WorkflowValueReference(producer_step_id=STEP_ID, name="reply"),
    )


def candidate_of(
    model: LanguageModel,
    *reads: Any,
) -> Any:
    """Return the reading workflow made executable on a model."""

    return generate_workflow_candidate(
        specification=reading_workflow(*reads),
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


def started() -> Context:
    """Return the initial context of a run Alice started."""

    return Context(
        events=(
            create_workflow_input_event(STORY, producer="test"),
            create_input_sensitivity_event(Sensitivity.INTERNAL, producer="test"),
            create_run_caller_event(ALICE, producer="test"),
        )
    )


def run_reading(
    memory: MemoryAccess,
    *reads: Any,
    given: bool = True,
    journal: InMemoryRunJournalRepository | None = None,
    model: Any = None,
) -> tuple[Any, Any]:
    """Run the reading workflow as Alice, with its memory given to the runner or made current."""

    model = EchoModel() if model is None else model
    candidate = candidate_of(model, *reads)

    if given:
        run = asyncio.run(
            WorkflowRunner(memory=memory, journal=journal).run_recording_failures(
                candidate, started()
            )
        )
    else:
        with providing_memory(memory):
            run = asyncio.run(
                WorkflowRunner(journal=journal).run_recording_failures(candidate, started())
            )

    return run, model


@pytest.mark.parametrize("given", [True, False])
def test_a_step_sends_its_model_the_memory_it_read(
    memory: MemoryAccess,
    given: bool,
) -> None:
    put(memory, "tone", "formal")
    put(memory, "mine", "Alice's", caller_compartment(ALICE))
    put(memory, "theirs", "not shown", "team:b")

    run, model = run_reading(memory, ContextRead(variable="held", max_tokens=800), given=given)

    assert model.prompts == [f'mine = "Alice\'s"\ntone = "formal"\nAbout: {PARK.id}\n{STORY}']
    assert run.steps[0].status is WorkflowStepStatus.EXECUTED


def test_what_a_step_read_is_kept_in_its_own_context_and_not_the_runs_log(
    memory: MemoryAccess,
) -> None:
    run, _ = run_reading(memory, PageRead(variable="held", subject_input="place", max_tokens=800))

    execution = run.steps[0].execution

    assert execution is not None

    (event,) = execution.initial_context.by_type(MEMORY_READ_EVENT_TYPE)

    assert event.payload["variable"] == "held"
    assert event.payload["target"] == str(PARK.id)
    assert not run.final_context.by_type(MEMORY_READ_EVENT_TYPE)


def test_a_step_whose_memory_cannot_be_read_fails_once(
    memory: MemoryAccess,
) -> None:
    run, model = run_reading(memory, RecallRead(variable="held", asked_input="count", max_tokens=9))

    assert model.prompts == []

    (step,) = run.steps

    assert step.status is WorkflowStepStatus.FAILED
    assert len(step.attempts) == 1
    assert step.attempts[0].failure is not None
    assert step.attempts[0].failure.exception_type == "WorkflowMemoryReadError"


# Recording


TONE = ContextRead(variable="held", key="tone", max_tokens=100)


def test_a_step_run_records_what_each_read_read(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")

    run, _ = run_reading(memory, TONE)
    (step,) = run.steps
    target: dict[str, Any] = {"slice": "instance", "key": "tone", "over": f"run:{run.id}"}

    assert step.reads == (
        RecordedRead(
            variable="held",
            kind=MemoryReadKind.CONTEXT,
            target=target,
            revision=1,
            digest=json_digest('tone = "formal"'),
        ),
    )
    assert step.model_dump(mode="json")["reads"] == [
        {
            "variable": "held",
            "kind": "context",
            "target": target,
            "revision": 1,
            "digest": json_digest('tone = "formal"'),
            "cut": 0,
        }
    ]


def test_a_step_that_reads_nothing_records_and_serializes_no_reads(
    memory: MemoryAccess,
) -> None:
    run, _ = run_reading(memory)
    (step,) = run.steps

    assert step.reads == ()
    assert "reads" not in step.model_dump(mode="json")


class FailingModel(EchoModel):
    """Keep each prompt, then fail."""

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Keep the prompt, and fail."""

        self.prompts.append(prompt.text)

        raise RuntimeError("The model is away.")


def test_a_step_that_failed_records_what_it_read(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")

    run, model = run_reading(memory, TONE, model=FailingModel())
    (step,) = run.steps

    assert model.prompts == [f'tone = "formal"\nAbout: {PARK.id}\n{STORY}']
    assert step.status is WorkflowStepStatus.FAILED
    assert [read.digest for read in step.reads] == [json_digest('tone = "formal"')]


def test_a_journaled_run_records_its_reads_before_the_first_attempt(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")
    journal = InMemoryRunJournalRepository()

    run, _ = run_reading(memory, TONE, journal=journal)
    entries = journal.entries(run.id)

    assert [entry.event.type for entry in entries][:3] == [
        "run.started",
        "memory.read",
        "attempt.started",
    ]

    read = entries[1].event

    assert isinstance(read, JournalMemoryRead)
    assert read.step_id == STEP_ID
    assert [event.payload["text"] for event in read.events] == ['tone = "formal"']


def test_a_run_resumed_before_its_layer_commits_is_given_what_it_read_then(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")
    journal = InMemoryRunJournalRepository()
    first, _ = run_reading(memory, TONE, journal=journal)

    #
    # The run stopped once the step had read, before its first attempt.
    #
    stopped = InMemoryRunJournalRepository()

    for entry in journal.entries(first.id)[:2]:
        stopped.append(entry)

    put(memory, "tone", "brisk")
    model = EchoModel()
    resumed = asyncio.run(
        WorkflowRunner(memory=memory, journal=stopped).resume(
            candidate_of(model, TONE), run_id=first.id
        )
    )

    assert model.prompts == [f'tone = "formal"\nAbout: {PARK.id}\n{STORY}']
    assert resumed.steps[0].reads == first.steps[0].reads
    assert [entry.event.type for entry in stopped.entries(first.id)].count("memory.read") == 1


def test_a_journal_reads_a_steps_memory_once_in_its_layer(
    memory: MemoryAccess,
) -> None:
    put(memory, "tone", "formal")
    journal = InMemoryRunJournalRepository()
    run, model = run_reading(memory, TONE, journal=journal)
    entries = journal.entries(run.id)
    twice = [*entries[:2], entries[1].model_copy(update={"position": 3})]

    with pytest.raises(RunResumeError, match="reads memory twice in one layer"):
        resume_point(twice, run_id=run.id, workflow=candidate_of(model, TONE))


def test_changed_memory_is_a_changed_prompt_and_so_another_replay_key() -> None:
    template = PromptTemplate(text="{held}")
    strategy = ContextPromptStrategy(
        metadata=StrategyMetadata(id=UUID(int=902), name="answer", description="Answer."),
        template=template,
        language_model=EchoModel(),
        model_binding=ModelBinding(identifier=MODEL),
    )

    def keyed(
        text: str,
    ) -> str | None:
        return strategy.replay_key(
            Context(
                events=(
                    ContextEvent(
                        event_type=MEMORY_READ_EVENT_TYPE,
                        payload={"variable": "held", "text": text},
                        producer="test",
                    ),
                )
            )
        )

    assert keyed('tone = "formal"') == keyed('tone = "formal"')
    assert keyed('tone = "formal"') != keyed('tone = "brisk"')
    assert keyed('tone = "formal"') == prompt_replay_key(
        model=MODEL,
        prompt=Prompt(text='tone = "formal"'),
        output_format=PromptOutputFormat.TEXT,
    )


def test_run_show_says_what_each_read_read() -> None:
    digest = json_digest("x")

    assert (
        describe_recorded(
            RecordedRead(
                variable="held",
                kind=MemoryReadKind.CONTEXT,
                target={"slice": "instance", "key": "tone"},
                revision=3,
                digest=digest,
                cut=2,
            )
        )
        == f"held: the context's value of tone at revision 3, digest {digest[:12]}, 2 lines cut"
    )
    assert (
        describe_recorded(
            RecordedRead(
                variable="held",
                kind=MemoryReadKind.CONTEXT,
                target={"slice": "instance", "key": None},
                revision=3,
                digest=digest,
            )
        )
        == f"held: every value of the context at revision 3, digest {digest[:12]}"
    )
    assert (
        describe_recorded(
            RecordedRead(
                variable="known",
                kind=MemoryReadKind.RECALL,
                target="the park",
                revision=7,
                digest=digest,
                cut=1,
            )
        )
        == f"known: what the wiki recalls of 'the park' at revision 7, digest {digest[:12]}, "
        "1 line cut"
    )
    assert (
        describe_recorded(
            RecordedRead(
                variable="about",
                kind=MemoryReadKind.LINKS,
                target=str(PARK.id),
                revision=7,
                digest=digest,
            )
        )
        == f"about: the links of subject {PARK.id} at revision 7, digest {digest[:12]}"
    )
