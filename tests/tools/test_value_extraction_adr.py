"""Tests that ADR 0168 says how a tool extracts a citable source from a value it was given.

The refusals it quotes are checked against the engine's own messages once
the engine raises them; these check what it shows a definition, a handle and
a step's resource to look like.
"""

from pathlib import Path

ROOT = Path(__file__).parents[2]

ADR = ROOT / "docs" / "adrs" / "0168-extract-a-citable-source-from-a-value-a-tool-was-given.md"


def adr() -> str:
    """Return the record."""

    return ADR.read_text(encoding="utf-8")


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
