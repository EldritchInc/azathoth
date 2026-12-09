"""Tests that ADR 0168 says how a tool extracts a citable source from a value it was given.

Each refusal the record quotes is the one the engine raises, word for word,
and what it shows a definition, a handle and a step's resource to look like
is what they are.
"""

import asyncio
import json
import sys
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue, ValidationError

from azathoth.context import Context
from azathoth.inputs import InMemoryContentStore, content_bytes_digest
from azathoth.strategies import StrategyMetadata
from azathoth.tools import (
    MCP_TOOL_RUNTIME,
    PROCESS_TOOL_RUNTIME,
    ExtractionOutputError,
    McpServer,
    McpToolBinding,
    ProcessToolExecutor,
    ToolImplementation,
    ToolStrategy,
    keep_extraction,
)

ROOT = Path(__file__).parents[2]

ADR = ROOT / "docs" / "adrs" / "0168-extract-a-citable-source-from-a-value-a-tool-was-given.md"

TOOLS_README = ROOT / "src" / "azathoth" / "tools" / "README.md"

DOCUMENTS_GUIDE = ROOT / "docs" / "documents.md"

TOOL_ID = UUID("c1680000-0000-4000-8000-000000000101")


def adr() -> str:
    """Return the record."""

    return ADR.read_text(encoding="utf-8")


def quoted(
    message: str,
) -> bool:
    """Return whether the record quotes one message as a block of its own."""

    return f"```text\n{message}\n```" in adr()


def definition_refusal(
    **fields: object,
) -> str:
    """Return the one message refusing a process implementation, changed as given."""

    with pytest.raises(ValidationError) as raised:
        ToolImplementation.model_validate(
            {
                "tool_id": str(TOOL_ID),
                "tool_version": "1.0.0",
                "runtime": PROCESS_TOOL_RUNTIME,
                "source": "print('{}')\n",
                "command": [sys.executable],
                "extraction_output": "extraction",
                "extraction_source": "source",
                **fields,
            }
        )

    (error,) = raised.value.errors()

    return str(error["msg"]).removeprefix("Value error, ")


# What it shows


def test_the_adr_shows_a_definition_naming_its_extraction_source() -> None:
    assert '"extraction_source": "source",\n"extraction_output": "extraction"' in adr()


def test_the_adr_shows_the_handle_an_extraction_of_a_value_is_replaced_by() -> None:
    assert (
        '{"extraction": {"tool": "segment_json", "version": "1.1.0", "digest": '
        '"<SHA-256 of the extraction>", "source_digest": "<SHA-256 of the value>", '
        '"media_type": "application/json"}}'
    ) in adr()


def test_the_adr_shows_the_resource_naming_the_input_extracted_from() -> None:
    assert '"source_input": "source"' in adr()
    assert '{"kind": "extraction", "identifier": "<SHA-256 of the extraction>"' in adr()


def test_the_adr_says_how_the_engine_works_out_a_sources_bytes() -> None:
    text = " ".join(adr().split())

    for rule in (
        "a string is its UTF-8 bytes, and may be extracted as `application/json`",
        "or as any `text/*` type",
        "any other value is its canonical JSON",
        '`sort_keys=True`, `separators=(",", ":")` and `ensure_ascii=False`',
    ):
        assert rule in text, rule


def test_the_adr_keeps_what_did_not_change() -> None:
    text = " ".join(adr().split())

    assert "Content inputs still name only content the run received" in text
    assert "A tool still never writes the content store." in text


# The definitions it refuses


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"extraction_source": None}, id="nothing-to-extract-from"),
        pytest.param({"extraction_output": None}, id="no-extraction-output"),
        pytest.param({"content_inputs": ["source"]}, id="also-a-content-input"),
    ],
)
def test_the_adr_quotes_each_definition_it_refuses(
    fields: dict[str, object],
) -> None:
    assert quoted(definition_refusal(**fields))


def test_the_adr_quotes_the_refusal_of_another_runtime() -> None:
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

    (error,) = raised.value.errors()

    assert quoted(str(error["msg"]).removeprefix("Value error, "))


# The extractions it refuses


VALUE: JsonValue = {"name": "Apple Inc."}

TEXT = json.dumps(VALUE)

KEEPING = ToolImplementation(
    tool_id=TOOL_ID,
    tool_version="1.1.0",
    runtime=PROCESS_TOOL_RUNTIME,
    source="print('{}')\n",
    command=(sys.executable,),
    extraction_output="extraction",
    extraction_source="source",
)


def keeping_refusal(
    given: dict[str, JsonValue],
    *,
    source_digest: str,
    media_type: str,
) -> str:
    """Return why an extraction segment_json returned of what it was given is refused."""

    with pytest.raises(ExtractionOutputError) as raised:
        keep_extraction(
            KEEPING,
            {
                "extraction": {
                    "tool": "segment_json",
                    "version": "1.1.0",
                    "source_digest": source_digest,
                    "media_type": media_type,
                    "text": "name: Apple Inc.",
                    "segments": [{"id": "s1", "start": 0, "end": 16}],
                }
            },
            tool="segment_json",
            given=given,
            store=InMemoryContentStore(),
        )

    return str(raised.value)


def test_the_adr_quotes_the_refusal_of_an_extraction_of_something_else() -> None:
    other = content_bytes_digest(b"another value")
    message = keeping_refusal({"source": VALUE}, source_digest=other, media_type="application/json")

    assert quoted(message.replace(other, "<SHA-256>"))


def test_the_adr_quotes_the_refusal_of_a_value_called_text() -> None:
    digest = content_bytes_digest(b'{"name":"Apple Inc."}')

    assert quoted(keeping_refusal({"source": VALUE}, source_digest=digest, media_type="text/plain"))


def test_the_adr_quotes_the_refusal_of_text_called_a_pdf() -> None:
    digest = content_bytes_digest(TEXT.encode("utf-8"))

    assert quoted(
        keeping_refusal({"source": TEXT}, source_digest=digest, media_type="application/pdf")
    )


def test_the_adr_quotes_the_refusal_of_a_tool_given_no_such_input() -> None:
    assert quoted(
        keeping_refusal({"reply": VALUE}, source_digest="0" * 64, media_type="application/json")
    )


def test_the_adr_quotes_the_refusal_of_a_run_with_no_content_store() -> None:
    strategy = ToolStrategy(
        metadata=StrategyMetadata(
            id=TOOL_ID,
            name="segment_json",
            description="Divide a value into segments.",
            version="1.1.0",
        ),
        implementation=KEEPING,
        executor=ProcessToolExecutor(),
    )

    with pytest.raises(ExtractionOutputError) as raised:
        asyncio.run(strategy.run(Context()))

    assert quoted(str(raised.value))


# The documents that teach it


def test_the_tools_readme_shows_an_extraction_source_and_quotes_its_refusals() -> None:
    readme = TOOLS_README.read_text(encoding="utf-8")

    assert "### Extraction Sources" in readme
    assert '"extraction_source": "source",\n"extraction_output": "extraction"' in readme
    assert '"source_digest": "<SHA-256 of the value>"' in readme
    assert (
        "```text\nTool segment_json extracts from its 'source' input, but was given no such "
        "input.\n```"
    ) in readme
    assert (
        "```text\nTool segment_json extracts from its 'source' input, which this run cannot "
        "keep: it has no content store.\n```"
    ) in readme


def test_the_documents_guide_points_to_citing_what_a_workflow_fetched() -> None:
    guide = DOCUMENTS_GUIDE.read_text(encoding="utf-8")

    assert "**Citing what a workflow fetched.**" in guide
    assert "(../src/azathoth/tools/README.md#extraction-sources)" in guide
