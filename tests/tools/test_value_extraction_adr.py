"""Tests that ADR 0168 says how a tool extracts a citable source from a value it was given.

Each refusal the record quotes is the one the engine raises, word for word,
and what it shows a definition, a handle and a step's resource to look like
is what they are.
"""

import sys
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.tools import (
    MCP_TOOL_RUNTIME,
    PROCESS_TOOL_RUNTIME,
    McpServer,
    McpToolBinding,
    ToolImplementation,
)

ROOT = Path(__file__).parents[2]

ADR = ROOT / "docs" / "adrs" / "0168-extract-a-citable-source-from-a-value-a-tool-was-given.md"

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
