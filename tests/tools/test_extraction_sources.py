"""Tests for extraction sources: a tool's extraction of a value it was given (ADR 0168)."""

import json
import sys
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.revisions import content_digest
from azathoth.tools import (
    MCP_TOOL_RUNTIME,
    PROCESS_TOOL_RUNTIME,
    McpServer,
    McpToolBinding,
    ToolImplementation,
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
