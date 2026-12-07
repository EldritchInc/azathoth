"""Tests that an implementation shows what it does and what it may be given (ADR 0163).

The service API shows what an implementation may do and the labels it may
be given, and whether it declared them; `tool implementation-show` says
the same after what the implementation runs.
"""

import contextlib
import io

from pydantic import JsonValue

from azathoth import api
from azathoth.api.tool_artifacts import implementation_detail
from azathoth.cli.tools import _print_tool_implementation
from azathoth.standard import standard_tool_documents
from azathoth.tools import SIDE_EFFECTS, UNDECLARED_DATA_LABELS
from tests.tools.test_tool_declarations import EVERY_LABEL, declaring
from tests.tools.test_tool_guard_contract import IMPLEMENTATION_ID, implementation


def test_an_implementation_shows_what_it_declares(
    instance: api.Azathoth,
) -> None:
    instance.tools.install_standard()
    (document,) = [
        each for each in standard_tool_documents() if each.definition.name == "split_s3_object"
    ]
    (each,) = document.implementations

    shown = instance.tools.implementation(each.id)

    assert (shown.side_effects, shown.side_effects_declared) == (("read", "write"), True)
    assert (shown.data_labels, shown.data_labels_from) == (EVERY_LABEL, "implementation")


ECHO_DOCUMENT: dict[str, JsonValue] = {
    "definition": {
        "id": "81630000-0000-4000-8000-000000000031",
        "name": "echo",
        "description": "Echo the inputs.",
        "version": "1.0.0",
        "input_schema": {"json_schema": {"type": "object"}},
        "output_schema": {"json_schema": {"type": "object"}},
    },
    "implementations": [implementation("python").model_dump(mode="json")],
}
"""A tool whose one implementation runs in Azathoth's process and declares nothing."""


def test_an_implementation_declaring_nothing_shows_what_it_may_do_and_be_given(
    instance: api.Azathoth,
) -> None:
    instance.tools.import_document(ECHO_DOCUMENT)

    shown = instance.tools.implementation(IMPLEMENTATION_ID)

    assert (shown.side_effects, shown.side_effects_declared) == (SIDE_EFFECTS, False)
    assert (shown.data_labels, shown.data_labels_from) == (UNDECLARED_DATA_LABELS, "undeclared")


def shown_on_the_command_line(
    detail: api.ToolImplementationDetail,
) -> str:
    """Return how `tool implementation-show` prints an implementation."""

    out = io.StringIO()

    with contextlib.redirect_stdout(out):
        _print_tool_implementation(detail)

    return out.getvalue()


def test_the_command_line_says_what_an_implementation_does_and_may_be_given(
    instance: api.Azathoth,
) -> None:
    instance.tools.install_standard()
    (document,) = [
        each for each in standard_tool_documents() if each.definition.name == "split_s3_object"
    ]

    shown = shown_on_the_command_line(instance.tools.implementation(document.implementations[0].id))

    assert "Side Effects: read, write\n" in shown
    assert "Data Labels: public, internal, restricted\n" in shown
    assert shown.index("Runtime:") < shown.index("Side Effects:") < shown.index("Source:")


def test_the_command_line_says_what_an_undeclared_implementation_may_do() -> None:
    shown = shown_on_the_command_line(implementation_detail(implementation()))

    assert "Side Effects: undeclared, so any of read, write, delete, send and spend\n" in shown
    assert "Data Labels: undeclared, so public and internal\n" in shown


def test_the_command_line_says_when_an_implementation_does_nothing_more() -> None:
    shown = shown_on_the_command_line(implementation_detail(declaring(side_effects=[])))

    assert "Side Effects: none\n" in shown
