"""What the context's compactor is given and must return (ADR 0176).

A compactor is given one compartment group of a slice: the compartments
and the label its values are filed under, the values of the group now, and
the group's writes since the slice was last compacted, the latest
`MAX_COMPACTION_WRITES` of them, saying how many earlier ones were left
out. It returns a `CompactOutput`: the keys of the group to set, each with
its new value, the keys to unset, and why. It is never given a value of
another group, so what it returns can draw on nothing filed for anyone
else.

The schemas of each are published under `docs/schemas` and regenerated
with `python -m azathoth.mutable_context docs/schemas`. A workflow fits
when it declares an input and an output schema, its input schema takes
every example input the engine builds, and its output schema allows every
example answer. Fitting is checked when a workflow is named; what a run
returns is checked again when it runs.
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from azathoth.mutable_context.shapes import (
    CONTEXT_INSTANCE_SLICE,
    ContextValue,
    ContextWrite,
    ContextWriteKind,
    ContextWriter,
    check_key,
    check_slice,
    check_value,
)
from azathoth.mutable_context.storage import ContextRepository, InMemoryContextRepository
from azathoth.revisions import Author
from azathoth.sensitivity import Sensitivity

if TYPE_CHECKING:
    from azathoth.workflows import WorkflowSpecification

MAX_COMPACTION_WRITES: Final = 1000
"""The most writes since the last compaction a compactor is given, the latest of them."""

MAX_COMPACTION_CHANGES: Final = 1000
"""The most keys a compactor may set, and the most it may unset, in one answer."""

_CONTRACT: Final = ConfigDict(frozen=True, extra="forbid")


class CompactGroup(BaseModel):
    """The compartments and the label a group of a slice's values is filed under.

    Its compartments are named in order, so a value filed in the same ones in
    another order is of the same group.
    """

    model_config = _CONTRACT

    compartments: tuple[str, ...] = Field(min_length=1)
    sensitivity: Sensitivity | None = None

    @classmethod
    def of(
        cls,
        item: ContextValue | ContextWrite,
    ) -> Self:
        """Return the group a value or a write is filed in."""

        return cls(compartments=tuple(sorted(item.compartments)), sensitivity=item.sensitivity)

    def holds(
        self,
        item: ContextValue | ContextWrite,
    ) -> bool:
        """Return whether a value or a write is filed in this group."""

        return (
            tuple(sorted(item.compartments)) == tuple(sorted(self.compartments))
            and item.sensitivity == self.sensitivity
        )


class CompactInput(BaseModel):
    """What a compactor is given: one group of a slice, its values now, and its recent writes."""

    model_config = _CONTRACT

    slice: str
    group: CompactGroup
    revision: int = Field(ge=0, description="The slice's revision now.")
    since: int = Field(
        ge=0,
        description="The slice's revision when it was last compacted, or 0 if it never was.",
    )
    values: tuple[ContextValue, ...] = Field(
        description="Every value of the group now, by key.",
    )
    history: tuple[ContextWrite, ...] = Field(
        max_length=MAX_COMPACTION_WRITES,
        description="The group's writes since the slice was last compacted, the latest of them, "
        "oldest first.",
    )
    left_out: int = Field(
        ge=0,
        description="How many of the group's writes since then are older than `history` holds.",
    )

    @field_validator("slice")
    @classmethod
    def checked_slice(
        cls,
        slice_id: str,
    ) -> str:
        """Require a slice the context keeps."""

        return check_slice(slice_id)


class CompactSet(BaseModel):
    """A key a compactor sets, and the value it sets it to."""

    model_config = _CONTRACT

    key: str
    value: JsonValue

    @field_validator("key")
    @classmethod
    def checked_key(
        cls,
        key: str,
    ) -> str:
        """Require a key that is one line, with no space around it."""

        return check_key(key)

    @field_validator("value")
    @classmethod
    def checked_value(
        cls,
        value: JsonValue,
    ) -> JsonValue:
        """Require a value no longer than the limit."""

        return check_value(value)


class CompactOutput(BaseModel):
    """What a compactor returns: the keys to set, the keys to unset, and why."""

    model_config = _CONTRACT

    sets: tuple[CompactSet, ...] = Field(default=(), max_length=MAX_COMPACTION_CHANGES)
    unsets: tuple[str, ...] = Field(default=(), max_length=MAX_COMPACTION_CHANGES)
    reason: str = ""

    @field_validator("unsets")
    @classmethod
    def checked_unsets(
        cls,
        keys: tuple[str, ...],
    ) -> tuple[str, ...]:
        """Require each key unset to be one line, with no space around it."""

        return tuple(check_key(key) for key in keys)

    @model_validator(mode="after")
    def check_keys(
        self,
    ) -> Self:
        """Require each key to be set or unset once at most.

        Raises:
            ValueError: A key is set twice, unset twice, or both set and unset.
        """

        named = [change.key for change in self.sets] + list(self.unsets)
        twice = sorted({key for key in named if named.count(key) > 1})

        if twice:
            raise ValueError(
                f"A compaction sets or unsets each key once at most, but names {twice[0]!r} "
                "more than once."
            )

        return self


def values_at(
    history: Sequence[ContextWrite],
    through: int,
) -> tuple[ContextValue, ...]:
    """Return a slice's values, by key, as they stood at a revision, from its history."""

    latest: dict[str, ContextWrite] = {}

    for write in history:
        if write.revision <= through:
            latest[write.key] = write

    return tuple(
        ContextValue.of(write)
        for _, write in sorted(latest.items())
        if write.kind is ContextWriteKind.SET
    )


def compaction_groups(
    history: Sequence[ContextWrite],
    *,
    since: int,
    through: int,
) -> tuple[CompactGroup, ...]:
    """Return each group a slice was written in after `since` and up to `through`, in order."""

    groups = {CompactGroup.of(write) for write in history if since < write.revision <= through}

    return tuple(sorted(groups, key=lambda group: (group.compartments, group.sensitivity or "")))


def compact_input(
    context: ContextRepository,
    slice_id: str,
    group: CompactGroup,
    *,
    since: int,
    through: int | None = None,
) -> CompactInput:
    """Return what a compactor is given of one group of a slice, compacted last at `since`.

    It is given the slice as it stood at `through`, its revision now unless
    another is named, so a compaction resumed later is given the same.

    Raises:
        ValueError: The slice is refused.
    """

    every = context.history(slice_id)
    standing = context.revision(slice_id) if through is None else through
    writes = tuple(
        write for write in every if since < write.revision <= standing and group.holds(write)
    )
    history = writes[-MAX_COMPACTION_WRITES:]

    return CompactInput(
        slice=slice_id,
        group=group,
        revision=standing,
        since=since,
        values=tuple(value for value in values_at(every, standing) if group.holds(value)),
        history=history,
        left_out=len(writes) - len(history),
    )


CONTRACT_SCHEMAS: Final[dict[str, dict[str, JsonValue]]] = {
    "compactor": {
        "input": CompactInput.model_json_schema(mode="serialization"),
        "output": CompactOutput.model_json_schema(),
    },
}
"""The published schema of what the compactor is given, `input`, and returns, `output`."""

_GIVEN: Final = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

_OPERATOR: Final = ContextWriter.of_author(Author(name="Operator", email="operator@example.com"))


def _example_context() -> InMemoryContextRepository:
    """Return a context whose instance slice was written by an operator, in two groups."""

    context = InMemoryContextRepository()

    for minute, (key, value) in enumerate(
        (("tone", "formal"), ("tone", "warm"), ("draft", "Dear Brian,"), ("tone", "brisk"))
    ):
        context.set_value(
            CONTEXT_INSTANCE_SLICE,
            key,
            value,
            written_by=_OPERATOR,
            written_at=_GIVEN + timedelta(minutes=minute),
        )

    context.unset_value(
        CONTEXT_INSTANCE_SLICE,
        "draft",
        written_by=_OPERATOR,
        written_at=_GIVEN + timedelta(minutes=5),
    )
    context.set_value(
        CONTEXT_INSTANCE_SLICE,
        "quit_date",
        "2027-01-15",
        written_by=_OPERATOR,
        written_at=_GIVEN + timedelta(minutes=6),
        compartments=("person:jennifer",),
        sensitivity=Sensitivity.RESTRICTED,
    )

    return context


def contract_examples() -> tuple[tuple[JsonValue, ...], tuple[JsonValue, ...]]:
    """Return inputs the engine builds for the compactor, and every kind of answer, as JSON."""

    context = _example_context()
    everyone = CompactGroup(compartments=("everyone",))
    jennifer = CompactGroup(compartments=("person:jennifer",), sensitivity=Sensitivity.RESTRICTED)
    inputs = (
        compact_input(context, CONTEXT_INSTANCE_SLICE, everyone, since=0),
        compact_input(context, CONTEXT_INSTANCE_SLICE, everyone, since=3),
        compact_input(context, CONTEXT_INSTANCE_SLICE, jennifer, since=0),
    )
    outputs = (
        CompactOutput(),
        CompactOutput(sets=(CompactSet(key="tone", value="brisk, warm when asked"),)),
        CompactOutput(unsets=("tone",), reason="No run reads it any more."),
        CompactOutput(
            sets=(CompactSet(key="style", value={"tone": "brisk", "sign_off": "Best"}),),
            unsets=("tone",),
            reason="Folded the tone into the style.",
        ),
    )

    return (
        tuple(each.model_dump(mode="json") for each in inputs),
        tuple(each.model_dump(mode="json") for each in outputs),
    )


def contract_violations(
    specification: "WorkflowSpecification",
) -> tuple[str, ...]:
    """Return why a workflow does not fit the compactor: nothing when it fits.

    It fits when it declares an input and an output schema, its input
    schema takes every input the engine gives in `contract_examples`, and
    its output schema allows every answer there. The first violation of
    each schema is said.
    """

    from azathoth.evaluation import json_schema_validator, json_schema_violations

    inputs, outputs = contract_examples()
    found: list[str] = []
    sides = (
        (
            "input",
            specification.input_schema,
            inputs,
            "a compactor is given a CompactInput",
            "refuses what a compactor is given",
        ),
        (
            "output",
            specification.output_schema,
            outputs,
            "a compactor returns a CompactOutput",
            "refuses an answer a compactor may give",
        ),
    )

    for side, schema, examples, expected, refuses in sides:
        if schema is None:
            found.append(f"it declares no {side} schema; {expected}")

            continue

        validator = json_schema_validator(schema)

        for example in examples:
            violations = json_schema_violations(validator, example)

            if violations:
                first = violations[0]
                found.append(f"its {side} schema {refuses}: {first.path}: {first.message}")

                break

    return tuple(found)


def write_schemas(
    directory: Path,
) -> tuple[Path, ...]:
    """Write the compactor's published schemas into a directory; return the files written."""

    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    for role, schemas in CONTRACT_SCHEMAS.items():
        for side, schema in schemas.items():
            path = directory / f"context-{role}-{side}.json"
            path.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
            written.append(path)

    return tuple(written)


__all__ = [
    "CONTRACT_SCHEMAS",
    "MAX_COMPACTION_CHANGES",
    "MAX_COMPACTION_WRITES",
    "CompactGroup",
    "CompactInput",
    "CompactOutput",
    "CompactSet",
    "compact_input",
    "compaction_groups",
    "contract_examples",
    "contract_violations",
    "values_at",
    "write_schemas",
]
