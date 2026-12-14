"""Tests for extraction sources: a tool's extraction of a value it was given (ADR 0168)."""

import asyncio
import json
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import JsonValue, ValidationError

from azathoth.citations import ExtractionHandle, SegmentedText, extraction_handle_from_value
from azathoth.context import (
    Context,
    ContextEvent,
    LineageRun,
    LineageStep,
    StepLineage,
    running_step,
)
from azathoth.inputs import InMemoryContentStore, content_bytes_digest
from azathoth.prompting import (
    CITATIONS_RESOURCE_KIND,
    CitationPolicy,
    ContextPromptStrategy,
    PromptInputBinding,
    PromptOutputFormat,
    PromptTemplate,
)
from azathoth.providers import ModelResponse, Prompt
from azathoth.revisions import content_digest
from azathoth.strategies import StrategyMetadata, StrategyOutcome, StrategyResourceBinding
from azathoth.tools import (
    EXTRACTION_RESOURCE_KIND,
    MCP_TOOL_RUNTIME,
    PROCESS_TOOL_RUNTIME,
    ExtractionOutputError,
    McpServer,
    McpToolBinding,
    ProcessToolExecutor,
    ToolContentAccess,
    ToolImplementation,
    ToolStrategy,
    keep_extraction,
    providing_tool_content,
)
from azathoth.workflows import (
    InMemoryRunJournalRepository,
    WorkflowCandidate,
    WorkflowCandidateStep,
    WorkflowConstantValue,
    WorkflowInputBinding,
    WorkflowMetadata,
    WorkflowRetryPolicy,
    WorkflowRunner,
    WorkflowStepStatus,
    WorkflowValueBinding,
    WorkflowValueReference,
    journaled_extractions,
    journaled_initial_context,
)

TOOL_ID = UUID("c1680000-0000-4000-8000-000000000001")

IMPLEMENTATION_ID = UUID("c1680000-0000-4000-8000-000000000002")

STANDARD_TOOLS = Path(__file__).parents[2] / "src" / "azathoth" / "standard" / "tools"

SOURCE = "import json, sys\njson.dump(json.load(sys.stdin), sys.stdout)\n"


def implementation(
    *,
    extraction_source: str | None = "source",
    extraction_output: str | None = "extraction",
    content_inputs: tuple[str, ...] = (),
) -> ToolImplementation:
    """Return one process implementation extracting from a value it is given."""

    return ToolImplementation(
        id=IMPLEMENTATION_ID,
        tool_id=TOOL_ID,
        tool_version="1.0.0",
        runtime=PROCESS_TOOL_RUNTIME,
        source=SOURCE,
        command=(sys.executable,),
        content_inputs=content_inputs,
        extraction_output=extraction_output,
        extraction_source=extraction_source,
    )


def refusal(
    **fields: object,
) -> str:
    """Return why an implementation, changed as given, is refused."""

    with pytest.raises(ValidationError) as raised:
        ToolImplementation.model_validate({**implementation().model_dump(mode="json"), **fields})

    return str(raised.value)


# Defining one


def test_an_implementation_may_extract_from_a_value_with_no_content_inputs() -> None:
    found = implementation()

    assert (found.extraction_source, found.extraction_output) == ("source", "extraction")
    assert found.content_inputs == ()


def test_an_implementation_may_take_content_inputs_and_an_extraction_source() -> None:
    found = implementation(content_inputs=("document",))

    assert found.content_inputs == ("document",)
    assert found.extraction_source == "source"


def test_an_implementation_dumps_and_reads_back_its_extraction_source() -> None:
    dumped = implementation().model_dump(mode="json")

    assert dumped["extraction_source"] == "source"
    assert ToolImplementation.model_validate(dumped) == implementation()


def test_an_implementation_without_one_dumps_as_it_always_has() -> None:
    dumped = implementation(extraction_source=None, content_inputs=("document",)).model_dump(
        mode="json"
    )

    assert "extraction_source" not in dumped
    assert dumped["extraction_output"] == "extraction"


@pytest.mark.parametrize("path", sorted(STANDARD_TOOLS.glob("*.json")), ids=lambda path: path.stem)
def test_every_standard_tool_reads_and_writes_exactly_as_before(
    path: Path,
) -> None:
    for written in json.loads(path.read_text(encoding="utf-8"))["implementations"]:
        read = ToolImplementation.model_validate(written)

        assert read.extraction_source is None
        assert read.model_dump(mode="json") == written
        assert content_digest(read) == content_digest(ToolImplementation.model_validate(written))


# Refusing one


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        pytest.param(
            {"extraction_output": None},
            "An extraction source names the input a tool extracts from, so an implementation "
            "with one names its extraction output.",
            id="no-extraction-output",
        ),
        pytest.param(
            {"extraction_source": None},
            "An extraction output holds what a tool extracted from its content inputs or its "
            "extraction source, so an implementation with one takes at least one of them.",
            id="nothing-to-extract-from",
        ),
        pytest.param(
            {"content_inputs": ["source"]},
            "Input 'source' cannot be both a content input and the extraction source.",
            id="also-a-content-input",
        ),
        pytest.param(
            {"extraction_source": "the source"},
            "Extraction source 'the source' must be a name of letters, digits and underscores.",
            id="space",
        ),
        pytest.param(
            {"extraction_source": "source\n"},
            "Extraction source 'source\\n' must be a name of letters, digits and underscores.",
            id="trailing-newline",
        ),
    ],
)
def test_an_extraction_source_is_validated(
    fields: dict[str, object],
    message: str,
) -> None:
    assert message in refusal(**fields)


def test_only_a_process_implementation_takes_an_extraction_source() -> None:
    with pytest.raises(ValidationError) as raised:
        ToolImplementation(
            tool_id=TOOL_ID,
            tool_version="1.0.0",
            runtime=MCP_TOOL_RUNTIME,
            mcp=McpToolBinding(
                server=McpServer(url="https://mcp.example.com/mcp"),
                tool="search",
                schema_digest="a" * 64,
            ),
            extraction_output="extraction",
            extraction_source="source",
        )

    assert "Only process tool implementations may take an extraction source." in str(raised.value)


# Keeping one


SEGMENT_SOURCE = """import hashlib
import json
import sys

inputs = json.load(sys.stdin)
given = inputs["source"]

if isinstance(given, str):
    data = given.encode("utf-8")
    value = json.loads(given)
else:
    data = json.dumps(given, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    value = given

blocks = [f"{key}: {value[key]}" for key in sorted(value)]
segments = []
position = 0

for number, block in enumerate(blocks, start=1):
    start = position + (2 if number > 1 else 0)
    segments.append({"id": f"s{number}", "start": start, "end": start + len(block)})
    position = start + len(block)

json.dump(
    {
        "extraction": {
            "tool": "segment_json",
            "version": "1.1.0",
            "source_digest": inputs.get("claimed_digest", hashlib.sha256(data).hexdigest()),
            "media_type": inputs.get("media_type", "application/json"),
            "text": "\\n\\n".join(blocks),
            "segments": segments,
        },
        "count": len(blocks),
    },
    sys.stdout,
)
"""
"""A tool that divides an object, or a string holding one, into a segment per key.

It works its source's digest out as the engine does, unless told to claim
another, and names the media type it is told to.
"""

FACTS: dict[str, JsonValue] = {"revenue_usd": 478834000000, "name": "Apple Inc.", "form": "10-K"}

FACTS_JSON = json.dumps(FACTS, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

FACTS_TEXT = json.dumps(FACTS, indent=2)

WORKFLOW_ID = UUID("c1680000-0000-4000-8000-000000000003")

SEGMENT_STEP = UUID("c1680000-0000-4000-8000-000000000004")

CITED_STEP = UUID("c1680000-0000-4000-8000-000000000005")

RUN_ID = UUID("c1680000-0000-4000-8000-000000000010")


class RecordingStore(InMemoryContentStore):
    """A content store that remembers everything put in it."""

    def __init__(self) -> None:
        super().__init__()
        self.puts: list[bytes] = []

    def put(
        self,
        content: bytes,
    ) -> str:
        """Remember the content, then store it."""

        self.puts.append(content)

        return super().put(content)


def segmenting(
    *,
    extraction_source: str | None = "source",
) -> ToolStrategy:
    """Return the segmenting tool as a strategy named segment_json."""

    return ToolStrategy(
        metadata=StrategyMetadata(
            id=TOOL_ID,
            name="segment_json",
            description="Divide a value into a segment per key.",
            version="1.1.0",
        ),
        implementation=ToolImplementation(
            id=IMPLEMENTATION_ID,
            tool_id=TOOL_ID,
            tool_version="1.1.0",
            runtime=PROCESS_TOOL_RUNTIME,
            source=SEGMENT_SOURCE,
            command=(sys.executable,),
            extraction_output="extraction",
            extraction_source=extraction_source,
        ),
        executor=ProcessToolExecutor(),
    )


def keep_value(
    source: JsonValue,
    *,
    store: InMemoryContentStore | None = None,
    access: bool = True,
    knobs: dict[str, JsonValue] | None = None,
) -> StrategyOutcome:
    """Run the segmenting tool over a value in a step; return what it did.

    The knobs are further inputs, telling the tool to claim another digest
    or name another media type.
    """

    content_store = store if store is not None else InMemoryContentStore()
    step = StepLineage(
        step=LineageStep(workflow_id=WORKFLOW_ID, run_id=RUN_ID, step_id=SEGMENT_STEP, attempt=1),
        depth=0,
        root=LineageRun(workflow_id=WORKFLOW_ID, run_id=RUN_ID),
    )
    context = Context(
        events=tuple(
            ContextEvent(
                event_type="workflow.input.bound",
                payload={"name": name, "value": value},
                producer="workflow-runner",
            )
            for name, value in (("source", source), *(knobs or {}).items())
        )
    )

    async def execute() -> StrategyOutcome:
        with running_step(step):
            if not access:
                return await segmenting().run(context)

            with providing_tool_content(
                ToolContentAccess(store=content_store, initial_context=lambda run_id: None)
            ):
                return await segmenting().run(context)

    return asyncio.run(execute())


def kept(
    outcome: StrategyOutcome,
    store: InMemoryContentStore,
) -> SegmentedText:
    """Return the extraction an outcome's handle names, from the store."""

    assert isinstance(outcome.output, dict)

    handle = extraction_handle_from_value(outcome.output["extraction"])

    assert isinstance(handle, ExtractionHandle)

    found = SegmentedText.load(store, handle.digest)

    assert found is not None

    return found


def test_an_extraction_of_a_value_keeps_the_values_canonical_json_and_the_extraction() -> None:
    store = InMemoryContentStore()

    outcome = keep_value(FACTS, store=store)
    extraction = kept(outcome, store)

    assert extraction.source_digest == content_bytes_digest(FACTS_JSON.encode("utf-8"))
    assert store.get(extraction.source_digest) == FACTS_JSON.encode("utf-8")
    assert [extraction.segment_text(each) for each in extraction.segments] == [
        "form: 10-K",
        "name: Apple Inc.",
        "revenue_usd: 478834000000",
    ]
    assert isinstance(outcome.output, dict)
    assert outcome.output["count"] == 3


def test_a_values_digest_does_not_depend_on_the_order_of_its_keys() -> None:
    store = InMemoryContentStore()
    reordered = dict(reversed(list(FACTS.items())))

    assert kept(keep_value(reordered, store=store), store) == kept(
        keep_value(FACTS, store=store), store
    )


def test_an_extraction_of_a_string_keeps_its_bytes_exactly() -> None:
    store = InMemoryContentStore()

    extraction = kept(keep_value(FACTS_TEXT, store=store), store)

    assert extraction.source_digest == content_bytes_digest(FACTS_TEXT.encode("utf-8"))
    assert store.get(extraction.source_digest) == FACTS_TEXT.encode("utf-8")


def test_a_string_may_be_extracted_as_text() -> None:
    store = InMemoryContentStore()

    extraction = kept(
        keep_value(FACTS_TEXT, store=store, knobs={"media_type": "text/plain"}), store
    )

    assert extraction.media_type == "text/plain"


def test_an_extraction_of_a_value_is_recorded_with_the_input_it_was_of() -> None:
    store = InMemoryContentStore()
    outcome = keep_value(FACTS, store=store)
    extraction = kept(outcome, store)

    assert outcome.resources[1] == StrategyResourceBinding(
        kind=EXTRACTION_RESOURCE_KIND,
        identifier=extraction.digest(),
        attributes={
            "tool": "segment_json",
            "version": "1.1.0",
            "source_digest": extraction.source_digest,
            "media_type": "application/json",
            "segments": 3,
            "source_input": "source",
        },
    )


@pytest.mark.parametrize(
    ("source", "knobs", "message"),
    [
        pytest.param(
            FACTS,
            {"claimed_digest": content_bytes_digest(b"other")},
            "Tool segment_json returned an extraction of content "
            f"{content_bytes_digest(b'other')}, which it was not given.",
            id="other-digest",
        ),
        pytest.param(
            FACTS,
            {"media_type": "text/plain"},
            "Tool segment_json returned an extraction of its 'source' input as text/plain; "
            "a JSON value is extracted as application/json.",
            id="value-as-text",
        ),
        pytest.param(
            FACTS_TEXT,
            {"media_type": "application/pdf"},
            "Tool segment_json returned an extraction of its 'source' input as "
            "application/pdf; text is extracted as application/json or a text/* type.",
            id="string-as-pdf",
        ),
    ],
)
def test_an_extraction_must_be_of_the_value_the_tool_was_given(
    source: JsonValue,
    knobs: dict[str, JsonValue],
    message: str,
) -> None:
    store = RecordingStore()

    with pytest.raises(ExtractionOutputError) as raised:
        keep_value(source, store=store, knobs=knobs)

    assert str(raised.value) == message
    assert store.puts == []


def test_a_tool_given_no_value_under_its_extraction_source_is_refused() -> None:
    with pytest.raises(ExtractionOutputError) as raised:
        keep_extraction(
            implementation(),
            {"extraction": {}},
            tool="segment_json",
            given={"reply": FACTS},
            store=InMemoryContentStore(),
        )

    assert str(raised.value) == (
        "Tool segment_json extracts from its 'source' input, but was given no such input."
    )


def test_a_run_with_no_content_store_refuses_the_tool_before_it_runs() -> None:
    with pytest.raises(ExtractionOutputError) as raised:
        keep_value(FACTS, access=False)

    assert str(raised.value) == (
        "Tool segment_json extracts from its 'source' input, which this run cannot keep: "
        "it has no content store."
    )


# Citing one


def citing_workflow(
    model: Any,
    *,
    policy: CitationPolicy,
) -> WorkflowCandidate:
    """Return a workflow that divides the facts, then answers from them with citations."""

    return WorkflowCandidate(
        metadata=WorkflowMetadata(
            id=WORKFLOW_ID,
            name="Cite what was fetched",
            description="Divide fetched facts into segments, then answer from them, citing them.",
            version="1.0.0",
        ),
        steps=(
            WorkflowCandidateStep(
                id=SEGMENT_STEP,
                strategy=segmenting(),
                inputs=(
                    WorkflowInputBinding(name="source", source=WorkflowConstantValue(value=FACTS)),
                ),
                outputs=(WorkflowValueBinding(name="facts", path=("extraction",)),),
            ),
            WorkflowCandidateStep(
                id=CITED_STEP,
                strategy=ContextPromptStrategy(
                    metadata=StrategyMetadata(
                        id=UUID("c1680000-0000-4000-8000-000000000006"),
                        name="brief",
                        description="Say the company's revenue, citing the facts.",
                        version="1.0.0",
                    ),
                    template=PromptTemplate(
                        text="{facts}\n\nWhat was the revenue? Cite the segment.",
                        bindings=(PromptInputBinding(variable_name="facts", input_name="facts"),),
                    ),
                    language_model=model,
                    output_format=PromptOutputFormat.JSON,
                    citations=policy,
                ),
                depends_on=(SEGMENT_STEP,),
                inputs=(
                    WorkflowInputBinding(
                        name="facts",
                        source=WorkflowValueReference(producer_step_id=SEGMENT_STEP, name="facts"),
                    ),
                ),
                outputs=(WorkflowValueBinding(name="brief"),),
                retry_policy=WorkflowRetryPolicy(max_attempts=1, initial_delay_seconds=0.0),
            ),
        ),
    )


class CitingModel:
    """A language model that answers with one reply, keeping the prompt it was shown."""

    def __init__(
        self,
        reply: JsonValue,
    ) -> None:
        self._reply = reply
        self.prompts: list[Prompt] = []

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Record the prompt and answer with the reply."""

        self.prompts.append(prompt)

        return ModelResponse(
            text=json.dumps(self._reply),
            provider="test",
            model="citing",
            prompt_tokens=1,
            completion_tokens=2,
            total_tokens=3,
            latency_ms=0,
            estimated_cost_usd=0.0,
        )


def run_citing(
    reply: JsonValue,
    *,
    policy: CitationPolicy | None = None,
) -> tuple[Any, InMemoryContentStore, CitingModel]:
    """Run the citing workflow with a model giving one reply; return the run, store and model."""

    journal = InMemoryRunJournalRepository()
    store = InMemoryContentStore()
    model = CitingModel(reply)
    access = ToolContentAccess(
        store=store,
        initial_context=lambda run_id: journaled_initial_context(journal, run_id),
        kept_extractions=lambda run_id: journaled_extractions(journal, run_id),
    )
    runner = WorkflowRunner(journal=journal, content=access)
    result = asyncio.run(
        runner.run_recording_failures(
            citing_workflow(model, policy=policy if policy is not None else CitationPolicy()),
            Context(),
        )
    )

    return result, store, model


def revenue(
    quote: str = "478834000000",
    segment: str = "s3",
) -> dict[str, JsonValue]:
    """Return a reply citing the facts for the revenue."""

    return {
        "revenue": quote,
        "citation": {"source": "facts", "segment": segment, "quote": quote},
    }


def test_a_cited_step_shows_its_model_the_segments_of_what_was_fetched() -> None:
    _, _, model = run_citing(revenue())

    assert model.prompts == [
        Prompt(
            text='<source name="facts">\n[s1] form: 10-K\n\n[s2] name: Apple Inc.\n\n'
            "[s3] revenue_usd: 478834000000\n</source>\n\nWhat was the revenue? Cite the segment."
        )
    ]


def test_a_citation_of_what_was_fetched_is_checked_by_the_engine_and_recorded() -> None:
    result, store, _ = run_citing(revenue())
    cited = result.steps[1]

    assert cited.status is WorkflowStepStatus.EXECUTED

    check = cited.execution.output["citation"]

    assert check["status"] == "verified"
    assert check["anchor"]["selectors"][0]["exact"] == "478834000000"
    assert check["anchor"].get("origin") is None

    (record,) = (
        resource
        for resource in cited.execution.resources
        if resource.kind == CITATIONS_RESOURCE_KIND
    )
    stored = store.get(record.identifier)

    assert stored is not None
    assert json.loads(stored) == {"checks": [check]}


def test_a_citation_the_fetched_value_does_not_hold_is_kept_as_unverified() -> None:
    result, _, _ = run_citing(
        revenue(quote="500000000000"), policy=CitationPolicy(on_unverified="keep")
    )
    cited = result.steps[1]

    assert cited.status is WorkflowStepStatus.EXECUTED
    assert cited.execution.output["citation"]["status"] == "quote_not_found"


def test_the_fetched_value_and_its_extraction_are_both_kept() -> None:
    result, store, _ = run_citing(revenue())
    segment = result.steps[0]

    (record,) = (
        resource
        for resource in segment.execution.resources
        if resource.kind == EXTRACTION_RESOURCE_KIND
    )

    assert record.attributes["source_input"] == "source"
    assert store.get(str(record.attributes["source_digest"])) == FACTS_JSON.encode("utf-8")
    assert store.contains(record.identifier)
