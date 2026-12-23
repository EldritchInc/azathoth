"""Tests that a tool implementation says what it does and what it may be given (ADR 0163).

An implementation declares its side effects, from read, write, delete, send
and spend, and the labels of the data it may be given. Either is left out
of its document when undeclared, so an implementation that declares neither
is the one it always was. Undeclared side effects are all five, and
undeclared labels public and internal: never restricted, as a model whose
provider says nothing may not receive restricted data (ADR 0123). The
standard tools declare theirs.
"""

import json

import pytest
from pydantic import ValidationError

from azathoth.revisions import content_digest
from azathoth.sensitivity import Sensitivity
from azathoth.standard import standard_tool_documents
from azathoth.tools import (
    SIDE_EFFECTS,
    UNDECLARED_DATA_LABELS,
    ToolDocument,
    ToolImplementation,
    decode_tool_document,
)
from tests.tools.test_tool_guard_contract import DECLARING_NOTHING, implementation

EVERY_LABEL = (Sensitivity.PUBLIC, Sensitivity.INTERNAL, Sensitivity.RESTRICTED)


def declaring(
    **declared: object,
) -> ToolImplementation:
    """Return the contract's process implementation, declaring what is given."""

    return ToolImplementation.model_validate(
        {**implementation().model_dump(mode="json"), **declared}
    )


# Declaring


def test_side_effects_and_labels_are_kept_in_one_order_whatever_order_they_are_given() -> None:
    found = declaring(side_effects=["spend", "read"], data_labels=["restricted", "public"])

    assert found.side_effects == ("read", "spend")
    assert found.data_labels == (Sensitivity.PUBLIC, Sensitivity.RESTRICTED)
    assert found == declaring(side_effects=["read", "spend"], data_labels=["public", "restricted"])


def test_a_declaration_is_part_of_the_document_and_its_digest() -> None:
    found = declaring(side_effects=["read"], data_labels=["public"])
    serialized = found.model_dump(mode="json")

    assert list(serialized)[-2:] == ["side_effects", "data_labels"]
    assert serialized["side_effects"] == ["read"]
    assert serialized["data_labels"] == ["public"]
    assert content_digest(found) != content_digest(implementation())
    assert ToolImplementation.model_validate_json(found.model_dump_json()) == found


def test_declaring_no_side_effects_is_not_leaving_them_undeclared() -> None:
    found = declaring(side_effects=[])

    assert found.side_effects == ()
    assert found.model_dump(mode="json")["side_effects"] == []
    assert found.side_effects_in_effect == ()
    assert implementation().side_effects is None
    assert implementation().side_effects_in_effect == SIDE_EFFECTS


@pytest.mark.parametrize("runtime", sorted(DECLARING_NOTHING))
def test_an_implementation_declaring_neither_serializes_without_them(
    runtime: str,
) -> None:
    keys, digest = DECLARING_NOTHING[runtime]
    found = implementation(runtime)

    assert list(found.model_dump(mode="json")) == keys
    assert content_digest(found) == digest


@pytest.mark.parametrize(
    ("declared", "message"),
    [
        ({"side_effects": ["read", "read"]}, "An implementation names each side effect once."),
        ({"data_labels": ["public", "public"]}, "An implementation names each data label once."),
        (
            {"data_labels": []},
            "An implementation that declares the data labels it may be given names at least one.",
        ),
    ],
)
def test_a_declaration_that_repeats_itself_or_names_no_label_is_refused(
    declared: dict[str, object],
    message: str,
) -> None:
    with pytest.raises(ValidationError) as raised:
        declaring(**declared)

    assert message in str(raised.value)


@pytest.mark.parametrize(
    "declared",
    [{"side_effects": ["launch"]}, {"data_labels": ["secret"]}],
)
def test_a_side_effect_or_label_azathoth_does_not_know_is_refused(
    declared: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        declaring(**declared)


# What an implementation may be given


def test_undeclared_labels_are_public_and_internal_never_restricted() -> None:
    found = implementation()

    assert found.data_labels is None
    assert found.data_labels_in_effect == UNDECLARED_DATA_LABELS
    assert UNDECLARED_DATA_LABELS == (Sensitivity.PUBLIC, Sensitivity.INTERNAL)
    assert found.may_receive(Sensitivity.INTERNAL)
    assert not found.may_receive(Sensitivity.RESTRICTED)


def test_unlabelled_data_is_internal_to_what_an_implementation_may_receive() -> None:
    assert implementation().may_receive(None)
    assert not declaring(data_labels=["public"]).may_receive(None)


def test_an_implementation_may_receive_exactly_the_labels_it_declares() -> None:
    found = declaring(data_labels=["public", "restricted"])

    assert [found.may_receive(label) for label in EVERY_LABEL] == [True, False, True]


def test_a_document_declaring_them_is_read_as_azathoth_imports_it() -> None:
    document = {
        "definition": {
            "id": "81630000-0000-4000-8000-000000000031",
            "name": "echo",
            "description": "Echo the inputs.",
            "version": "1.0.0",
            "input_schema": {"json_schema": {"type": "object"}},
            "output_schema": {"json_schema": {"type": "object"}},
        },
        "implementations": [
            {
                **implementation().model_dump(mode="json"),
                "side_effects": ["send"],
                "data_labels": ["public"],
            }
        ],
    }

    (found,) = decode_tool_document(json.dumps(document)).implementations

    assert (found.side_effects, found.data_labels) == (("send",), (Sensitivity.PUBLIC,))


# The standard tools


STANDARD_SIDE_EFFECTS = {
    "run_workflow": (),
    "loop_workflow": (),
    "map_workflow": (),
    "json_select": (),
    "json_object": (),
    "json_merge": (),
    "validate_json": (),
    "chunk_text": (),
    "join_text": (),
    "render_template": (),
    "split_s3_object": ("read", "write"),
    "read_s3_object": ("read",),
    "segment_pdf": (),
    "wiki_submit": ("write",),
    "wiki_receipt": ("read",),
    "wiki_read": ("read",),
    "wiki_page": ("read",),
    "wiki_recall": ("read",),
    "context_get": ("read",),
    "context_set": ("write",),
}
"""What each standard tool does beyond returning its output.

A composition tool's children are runs of their own, each step of which
declares and is guarded for itself; recording them is Azathoth's own work.
A wiki tool writes to, or reads, the instance's wiki (ADR 0165), and a
context tool its mutable context (ADR 0172).
"""


def standard() -> list[tuple[ToolDocument, ToolImplementation]]:
    """Return every standard implementation with its document."""

    return [
        (document, each)
        for document in standard_tool_documents()
        for each in document.implementations
    ]


def test_every_standard_implementation_declares_what_it_does() -> None:
    for document, each in standard():
        assert each.side_effects == STANDARD_SIDE_EFFECTS[document.definition.name], each.id


def test_every_standard_implementation_may_be_given_data_of_any_label() -> None:
    for _, each in standard():
        assert each.data_labels == EVERY_LABEL, each.id
