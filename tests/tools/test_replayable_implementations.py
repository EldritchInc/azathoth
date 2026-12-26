"""Tests for a tool implementation that says it is replayable (ADR 0177).

A step running a replayable implementation may replay its recorded outputs.
Only an implementation that declares it does nothing but read may say so,
and none given content or keeping an extraction. One that does not say so
serializes as it did, so its digest is unchanged.
"""

import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.api.tool_artifacts import implementation_detail
from azathoth.revisions import content_digest
from azathoth.tools import ToolImplementation

ROOT = Path(__file__).parents[2]

STANDARD = ROOT / "src" / "azathoth" / "standard" / "tools"

REPLAYABLE_STANDARD = {"wiki_recall", "wiki_page", "wiki_read"}

TOOL = UUID("c1770000-0000-4000-8000-000000000001")


def implementation(
    **fields: Any,
) -> ToolImplementation:
    """Return a process implementation of the test tool, with the fields given."""

    return ToolImplementation.model_validate(
        {
            "id": "c1770000-0000-4000-8000-000000000002",
            "tool_id": str(TOOL),
            "tool_version": "1.0.0",
            "runtime": "process",
            "command": ["python3"],
            "source": "print('{}')",
            **fields,
        }
    )


@pytest.mark.parametrize("side_effects", [["read"], []])
def test_an_implementation_that_only_reads_may_be_replayable(
    side_effects: list[str],
) -> None:
    replayable = implementation(side_effects=side_effects, replayable=True)

    assert replayable.replayable
    assert replayable.model_dump(mode="json")["replayable"] is True


@pytest.mark.parametrize(
    ("fields", "refused"),
    [
        ({}, "declares none, so it may do anything"),
        ({"side_effects": ["read", "send"]}, "this one may send"),
        ({"side_effects": ["write", "spend"]}, "this one may write, spend"),
        ({"side_effects": ["read"], "content_inputs": ["document"]}, "is given no content"),
        (
            {
                "side_effects": ["read"],
                "extraction_source": "text",
                "extraction_output": "segments",
            },
            "keeps no extraction",
        ),
    ],
)
def test_an_implementation_that_may_do_more_than_read_is_not_replayable(
    fields: dict[str, Any],
    refused: str,
) -> None:
    with pytest.raises(ValidationError, match=refused):
        implementation(replayable=True, **fields)


def test_an_implementation_not_said_replayable_serializes_as_it_did() -> None:
    plain = implementation(side_effects=["read"])
    said_not = implementation(side_effects=["read"], replayable=False)
    dumped = plain.model_dump(mode="json")

    assert not plain.replayable
    assert "replayable" not in dumped
    assert said_not.model_dump(mode="json") == dumped
    assert content_digest(said_not) == content_digest(plain)
    assert content_digest(implementation(side_effects=["read"], replayable=True)) != (
        content_digest(plain)
    )


def test_an_implementations_detail_says_whether_it_is_replayable() -> None:
    assert implementation_detail(implementation(side_effects=[], replayable=True)).replayable
    assert not implementation_detail(implementation()).replayable


def test_the_standard_wiki_tools_are_replayable_and_no_other_standard_tool_is() -> None:
    replayable: dict[str, str] = {}

    for path in sorted(STANDARD.glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))

        if "definition" not in document:
            continue

        for kept in document["implementations"]:
            if ToolImplementation.model_validate(kept).replayable:
                replayable[document["definition"]["name"]] = kept["version"]

    assert replayable == dict.fromkeys(REPLAYABLE_STANDARD, "1.1.0")
