"""Tests for what the context's compactor is given and must return (ADR 0176).

A compactor is given one compartment group of a slice: its values now and
its writes since the slice was last compacted, the latest of them. It
returns the keys to set, each with its value, the keys to unset, and why.
Its schemas are published, and a workflow fits when it takes every input
the engine gives and may say every answer.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue, ValidationError

from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    MAX_CONTEXT_VALUE_LENGTH,
    ContextRepository,
    ContextWriter,
    InMemoryContextRepository,
    agent_slice,
    contracts,
)
from azathoth.mutable_context.__main__ import main
from azathoth.mutable_context.contracts import (
    CONTRACT_SCHEMAS,
    CompactGroup,
    CompactInput,
    CompactOutput,
    CompactSet,
    compact_input,
    compaction_groups,
    contract_examples,
    contract_violations,
    values_at,
)
from azathoth.sensitivity import Sensitivity
from azathoth.workflows import WorkflowSpecification
from tests.api.test_runs import COUNT_STEP_ID, tool_step, workflow

ROOT = Path(__file__).parents[2]

SCHEMAS = ROOT / "docs" / "schemas"

AT = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

WRITER = ContextWriter.of_run(UUID("c1760000-0000-4000-8000-000000000201"))

COMPACTOR_WORKFLOW_ID = UUID("c1760000-0000-4000-8000-000000000202")

EVERYONE = CompactGroup(compartments=("everyone",))

JENNIFER = CompactGroup(compartments=("person:jennifer",), sensitivity=Sensitivity.RESTRICTED)


def fitting_workflow(
    workflow_id: UUID = COMPACTOR_WORKFLOW_ID,
) -> dict[str, JsonValue]:
    """Return a workflow document declaring the compactor's published schemas, to name it."""

    document = workflow(workflow_id, tool_step(COUNT_STEP_ID, "word_count"))
    document["input_schema"] = CONTRACT_SCHEMAS["compactor"]["input"]
    document["output_schema"] = CONTRACT_SCHEMAS["compactor"]["output"]

    return document


def specification(
    **changes: JsonValue,
) -> WorkflowSpecification:
    """Return a fitting workflow, its schemas changed as asked."""

    return WorkflowSpecification.model_validate({**fitting_workflow(), **changes})


def written(
    context: ContextRepository,
    *writes: tuple[str, str | None, CompactGroup],
    slice_id: str = CONTEXT_INSTANCE_SLICE,
) -> None:
    """Set each key to its value, or unset it given None, filed in its group, a minute apart."""

    for minute, (key, value, group) in enumerate(writes):
        when = AT + timedelta(minutes=minute)

        if value is None:
            context.unset_value(slice_id, key, written_by=WRITER, written_at=when)
        else:
            context.set_value(
                slice_id,
                key,
                value,
                written_by=WRITER,
                written_at=when,
                compartments=group.compartments,
                sensitivity=group.sensitivity,
            )


# What a compactor is given


def test_a_compactor_is_given_one_groups_values_and_writes_and_nothing_of_another() -> None:
    context = InMemoryContextRepository()
    written(
        context,
        ("tone", "formal", EVERYONE),
        ("quit_date", "2027-01-15", JENNIFER),
        ("tone", "warm", EVERYONE),
        ("draft", "Dear Brian,", EVERYONE),
        ("draft", None, EVERYONE),
    )

    given = compact_input(context, CONTEXT_INSTANCE_SLICE, EVERYONE, since=0)

    assert given.slice == CONTEXT_INSTANCE_SLICE
    assert given.revision == 5
    assert given.since == 0
    assert [(value.key, value.value) for value in given.values] == [("tone", "warm")]
    assert [write.revision for write in given.history] == [1, 3, 4, 5]
    assert given.left_out == 0
    assert "2027-01-15" not in given.model_dump_json()


def test_a_compactor_is_given_the_writes_since_the_last_compaction_alone() -> None:
    context = InMemoryContextRepository()
    written(context, *((f"key {index}", "value", EVERYONE) for index in range(4)))

    given = compact_input(context, CONTEXT_INSTANCE_SLICE, EVERYONE, since=2)

    assert [write.revision for write in given.history] == [3, 4]
    assert len(given.values) == 4


def test_a_compactor_is_given_the_latest_writes_and_told_how_many_were_left_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(contracts, "MAX_COMPACTION_WRITES", 3)
    context = InMemoryContextRepository()
    written(context, *(("tone", f"draft {index}", EVERYONE) for index in range(5)))

    given = compact_input(context, CONTEXT_INSTANCE_SLICE, EVERYONE, since=0)

    assert [write.revision for write in given.history] == [3, 4, 5]
    assert given.left_out == 2


def test_a_group_holds_its_compartments_in_any_order() -> None:
    context = InMemoryContextRepository()
    shared = CompactGroup(compartments=("team:a", "team:b"))
    written(
        context,
        ("plan", "draft", CompactGroup(compartments=("team:b", "team:a"))),
        slice_id=agent_slice(UUID("c1760000-0000-4000-8000-000000000203")),
    )

    value = context.values(agent_slice(UUID("c1760000-0000-4000-8000-000000000203")))[0]

    assert CompactGroup.of(value) == shared
    assert shared.holds(value)
    assert not EVERYONE.holds(value)


def test_a_compactor_is_given_the_slice_as_it_stood_when_the_compaction_started() -> None:
    context = InMemoryContextRepository()
    written(context, ("tone", "formal", EVERYONE), ("draft", "Dear Brian,", EVERYONE))
    written(context, ("tone", "warm", EVERYONE), ("draft", None, EVERYONE))

    given = compact_input(context, CONTEXT_INSTANCE_SLICE, EVERYONE, since=0, through=2)

    assert given.revision == 2
    assert [write.revision for write in given.history] == [1, 2]
    assert [(value.key, value.value) for value in given.values] == [
        ("draft", "Dear Brian,"),
        ("tone", "formal"),
    ]


def test_values_are_worked_out_from_the_history_at_any_revision() -> None:
    context = InMemoryContextRepository()
    written(context, ("tone", "formal", EVERYONE), ("tone", None, EVERYONE))
    history = context.history(CONTEXT_INSTANCE_SLICE)

    assert [value.value for value in values_at(history, 1)] == ["formal"]
    assert values_at(history, 2) == ()
    assert values_at(history, 0) == ()


def test_the_groups_written_since_are_named_once_each_in_order() -> None:
    context = InMemoryContextRepository()
    written(
        context,
        ("quit_date", "2027-01-15", JENNIFER),
        ("tone", "formal", EVERYONE),
        ("tone", "warm", EVERYONE),
    )
    history = context.history(CONTEXT_INSTANCE_SLICE)

    assert compaction_groups(history, since=0, through=3) == (EVERYONE, JENNIFER)
    assert compaction_groups(history, since=1, through=3) == (EVERYONE,)
    assert compaction_groups(history, since=0, through=1) == (JENNIFER,)


# What a compactor returns


def test_a_compactor_may_change_nothing_set_unset_or_both() -> None:
    answer = CompactOutput.model_validate(
        {
            "sets": [{"key": "style", "value": {"tone": "brisk"}}],
            "unsets": ["tone"],
            "reason": "Folded the tone into the style.",
        }
    )

    assert answer.sets == (CompactSet(key="style", value={"tone": "brisk"}),)
    assert answer.unsets == ("tone",)
    assert CompactOutput() == CompactOutput(sets=(), unsets=(), reason="")


@pytest.mark.parametrize(
    ("answer", "refused"),
    [
        ({"sets": [{"key": "tone", "value": 1}, {"key": "tone", "value": 2}]}, "'tone'"),
        ({"unsets": ["tone", "tone"]}, "'tone'"),
        ({"sets": [{"key": "tone", "value": 1}], "unsets": ["tone"]}, "'tone'"),
        ({"unsets": [" tone"]}, "key"),
        ({"sets": [{"key": "", "value": 1}]}, "key"),
        ({"sets": [{"key": "tone", "value": "x" * MAX_CONTEXT_VALUE_LENGTH}]}, "characters"),
        ({"keep": ["tone"]}, "keep"),
    ],
)
def test_an_answer_no_compaction_could_make_is_refused(
    answer: dict[str, JsonValue],
    refused: str,
) -> None:
    with pytest.raises(ValidationError, match=refused):
        CompactOutput.model_validate(answer)


# Published schemas and fitting


@pytest.mark.parametrize("side", ["input", "output"])
def test_the_contract_is_published_as_the_engine_reads_it(
    side: str,
) -> None:
    published = SCHEMAS / f"context-compactor-{side}.json"

    assert (
        json.loads(published.read_text(encoding="utf-8")) == CONTRACT_SCHEMAS["compactor"][side]
    ), f"Regenerate {published.name}: python -m azathoth.mutable_context docs/schemas"


def test_the_published_schemas_are_the_models_schemas() -> None:
    assert CONTRACT_SCHEMAS["compactor"]["input"] == CompactInput.model_json_schema(
        mode="serialization"
    )
    assert CONTRACT_SCHEMAS["compactor"]["output"] == CompactOutput.model_json_schema()


def test_the_schemas_are_written_where_asked(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main([str(tmp_path)]) == 0

    written_files = sorted(path.name for path in tmp_path.iterdir())

    assert written_files == ["context-compactor-input.json", "context-compactor-output.json"]
    assert written_files == sorted(
        path.name for path in SCHEMAS.iterdir() if path.name.startswith("context-")
    )
    assert capsys.readouterr().out.count("context-compactor-") == 2


def test_every_example_is_what_the_engine_builds_and_reads() -> None:
    inputs, outputs = contract_examples()

    assert len(inputs) == 3
    assert {CompactInput.model_validate(given).group for given in inputs} == {EVERYONE, JENNIFER}
    assert all(CompactOutput.model_validate(answer) for answer in outputs)


def test_a_workflow_declaring_the_published_schemas_fits() -> None:
    assert contract_violations(specification()) == ()


def test_a_workflow_declaring_no_schemas_does_not_fit() -> None:
    assert contract_violations(specification(input_schema=None, output_schema=None)) == (
        "it declares no input schema; a compactor is given a CompactInput",
        "it declares no output schema; a compactor returns a CompactOutput",
    )


def test_a_workflow_refusing_what_it_is_given_or_may_answer_does_not_fit() -> None:
    narrow: JsonValue = {"type": "object", "required": ["nothing"]}

    (refused_input, refused_output) = contract_violations(
        specification(input_schema=narrow, output_schema=narrow)
    )

    assert refused_input.startswith("its input schema refuses what a compactor is given: ")
    assert refused_output.startswith("its output schema refuses an answer a compactor may give: ")
