"""What a mutable context holds: slices of keyed values, and every write to them (ADR 0172).

A context is kept in slices, each with a revision raised by every write to
it. The instance has a slice of its own, `instance`. An agent's slice is
`agent:` and the agent's ID, so agents add slices without changing what a
slice is. A tree of runs not started for production keeps what its steps
write in a slice of its own, `run:` and its root run's ID, which no other
tree reads; when it acts for an agent, what it writes to the agent's slice
goes in `run:`, its root run's ID, `/agent:` and the agent's ID (ADR 0174).

A value is any JSON value, null included, filed in compartments and given a
label as wiki evidence is, so one grant decides who may read both. What a
compartment means is the workflows' to say: the engine reads no meaning
into its name, and knows nothing of who anyone is.
"""

import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

from azathoth.revisions import Author
from azathoth.sensitivity import Sensitivity, stored_sensitivity
from azathoth.wiki.compartments import EVERYONE_COMPARTMENT
from azathoth.wiki.shapes import MAX_COMPARTMENT_LENGTH, MAX_COMPARTMENTS

CONTEXT_INSTANCE_SLICE: Final = "instance"
"""The slice of the context that is the instance's own."""

AGENT_SLICE_PREFIX: Final = "agent:"
"""What begins the slice of an agent: `agent:` and the agent's ID."""

MAX_CONTEXT_KEY_LENGTH: Final = 255
"""The most characters a context key holds."""

MAX_CONTEXT_VALUE_LENGTH: Final = 65_536
"""The most characters a context value's compact JSON holds."""

RUN_SLICE_PREFIX: Final = "run:"
"""What begins the slice of a tree not started for production: `run:` and its root run's ID."""

TREE_AGENT_SEPARATOR: Final = "/"
"""What parts a tree's slice from the agent's it holds a tree's writes to: `run:<ID>/agent:<ID>`."""

SLICE_REFUSAL: Final = (
    "A context slice is `instance`, `agent:` and an agent's ID, `run:` and a run's ID, or a "
    "run's slice, `/` and an agent's; got {slice!r}."
)
"""Why a slice is refused."""

KEY_REFUSAL: Final = (
    "A context key is one line of 1 to 255 characters, with no space around it; got {key!r}."
)
"""Why a key is refused."""

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")


def agent_slice(
    agent_id: UUID,
) -> str:
    """Return the slice of the context that is an agent's."""

    return f"{AGENT_SLICE_PREFIX}{agent_id}"


def agent_of(
    slice_id: str,
) -> UUID | None:
    """Return the ID of the agent whose slice it is, or None for any other slice.

    Raises:
        ValueError: The slice is not one the context keeps.
    """

    if not check_slice(slice_id).startswith(AGENT_SLICE_PREFIX):
        return None

    return UUID(slice_id.removeprefix(AGENT_SLICE_PREFIX))


def run_slice(
    run_id: UUID,
) -> str:
    """Return the slice a tree not started for production writes: `run:` and its root's ID."""

    return f"{RUN_SLICE_PREFIX}{run_id}"


def run_agent_slice(
    run_id: UUID,
    agent_id: UUID,
) -> str:
    """Return the slice a tree not started for production writes an agent's values to."""

    return f"{run_slice(run_id)}{TREE_AGENT_SEPARATOR}{agent_slice(agent_id)}"


def is_run_slice(
    slice_id: str,
) -> bool:
    """Return whether a slice is a tree's: `run:` and its root run's ID, maybe with an agent's."""

    return slice_id.startswith(RUN_SLICE_PREFIX)


def _names_an_id(
    slice_id: str,
    prefix: str,
) -> bool:
    """Return whether a slice is a prefix and an ID in its canonical form."""

    if not slice_id.startswith(prefix):
        return False

    named = slice_id.removeprefix(prefix)

    try:
        return str(UUID(named)) == named
    except ValueError:
        return False


def check_slice(
    slice_id: str,
) -> str:
    """Return a slice that is the instance's, an agent's, a tree's, or a tree's of an agent's.

    Raises:
        ValueError: It is none of them, or names an agent or a run by
            anything but its ID's canonical form.
    """

    if slice_id == CONTEXT_INSTANCE_SLICE or any(
        _names_an_id(slice_id, prefix) for prefix in (AGENT_SLICE_PREFIX, RUN_SLICE_PREFIX)
    ):
        return slice_id

    tree, separator, agent = slice_id.partition(TREE_AGENT_SEPARATOR)

    if (
        separator
        and _names_an_id(tree, RUN_SLICE_PREFIX)
        and _names_an_id(agent, AGENT_SLICE_PREFIX)
    ):
        return slice_id

    raise ValueError(SLICE_REFUSAL.format(slice=slice_id))


def check_key(
    key: str,
) -> str:
    """Return a key that is one line, with no space around it.

    Raises:
        ValueError: It is empty, too long, more than one line, or begins or
            ends with space.
    """

    if (
        not key
        or len(key) > MAX_CONTEXT_KEY_LENGTH
        or key != key.strip()
        or len(key.splitlines()) != 1
    ):
        raise ValueError(KEY_REFUSAL.format(key=key))

    return key


def check_value(
    value: JsonValue,
) -> JsonValue:
    """Return a value whose compact JSON is no longer than the limit.

    Raises:
        ValueError: It is longer.
    """

    length = len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))

    if length > MAX_CONTEXT_VALUE_LENGTH:
        raise ValueError(
            f"A context value holds at most {MAX_CONTEXT_VALUE_LENGTH} characters of JSON; "
            f"this one holds {length}."
        )

    return value


def _check_compartments(
    compartments: tuple[str, ...],
) -> tuple[str, ...]:
    """Return compartments each named once, as one line no longer than the limit.

    Raises:
        ValueError: One is named twice, is empty, too long, or more than one line.
    """

    if not compartments:
        raise ValueError("A context value is filed in at least one compartment.")

    if len(compartments) > MAX_COMPARTMENTS:
        raise ValueError(
            f"A context value is filed in at most {MAX_COMPARTMENTS} compartments, "
            f"not {len(compartments)}."
        )

    for name in compartments:
        if not name or len(name) > MAX_COMPARTMENT_LENGTH or len(name.splitlines()) != 1:
            raise ValueError(
                f"A compartment is one line of 1 to {MAX_COMPARTMENT_LENGTH} characters; "
                f"got {name!r}."
            )

    if len(set(compartments)) != len(compartments):
        raise ValueError("A context value is filed in each compartment once.")

    return compartments


class ContextWriter(BaseModel):
    """Who made a write: a run and maybe its step, an author, or an operator who gave no name."""

    model_config = _FROZEN

    run_id: UUID | None = None
    step_id: UUID | None = None
    author: Author | None = None

    @classmethod
    def of_run(
        cls,
        run_id: UUID,
        step_id: UUID | None = None,
    ) -> Self:
        """Return the writer that is a run, and the step of it that wrote, if one did."""

        return cls(run_id=run_id, step_id=step_id)

    @classmethod
    def of_author(
        cls,
        author: Author,
    ) -> Self:
        """Return the writer that is an author."""

        return cls(author=author)

    @model_validator(mode="after")
    def check_writer(
        self,
    ) -> Self:
        """Refuse a writer that names both a run and an author, or a step with no run.

        Raises:
            ValueError: It names both, or a step with no run.
        """

        if self.run_id is not None and self.author is not None:
            raise ValueError("A context write names the run that made it or its author, not both.")

        if self.step_id is not None and self.run_id is None:
            raise ValueError("A context write names a step only beside its run.")

        return self


class _Written(BaseModel):
    """What a value and a write both hold: where, what it is filed in, and who wrote it when."""

    model_config = _FROZEN

    slice: str
    key: str
    compartments: tuple[str, ...] = (EVERYONE_COMPARTMENT,)
    sensitivity: Sensitivity | None = None
    revision: int = Field(ge=1)
    written_by: ContextWriter
    written_at: AwareDatetime

    @field_validator("slice")
    @classmethod
    def checked_slice(
        cls,
        slice_id: str,
    ) -> str:
        """Require the instance's slice or an agent's."""

        return check_slice(slice_id)

    @field_validator("key")
    @classmethod
    def checked_key(
        cls,
        key: str,
    ) -> str:
        """Require one line, with no space around it."""

        return check_key(key)

    @field_validator("compartments")
    @classmethod
    def checked_compartments(
        cls,
        compartments: tuple[str, ...],
    ) -> tuple[str, ...]:
        """Require each compartment named once."""

        return _check_compartments(compartments)

    @field_validator("sensitivity")
    @classmethod
    def as_kept(
        cls,
        label: Sensitivity | None,
    ) -> Sensitivity | None:
        """Keep a label as data keeps it: none for internal."""

        return None if label is None else stored_sensitivity(label)

    @field_validator("written_at")
    @classmethod
    def in_utc(
        cls,
        moment: datetime,
    ) -> datetime:
        """Keep the time as the same moment in UTC."""

        return moment.astimezone(UTC)


class ContextWriteKind(StrEnum):
    """What a write did: set a key's value, or unset it."""

    SET = "set"
    UNSET = "unset"


class ContextWrite(_Written):
    """One write to a slice, kept as it was made: a set with its value, or an unset.

    `revision` is the slice's revision the write raised it to. An unset
    carries no value, and is filed in the compartments, and labelled, as the
    value it removed was, so a reader who could not see the value does not
    see it removed either.
    """

    kind: ContextWriteKind
    value: JsonValue = None

    @field_validator("value")
    @classmethod
    def checked_value(
        cls,
        value: JsonValue,
    ) -> JsonValue:
        """Require a value no longer than the limit."""

        return check_value(value)

    @model_validator(mode="after")
    def check_unset(
        self,
    ) -> Self:
        """Refuse an unset that carries a value.

        Raises:
            ValueError: It does.
        """

        if self.kind is ContextWriteKind.UNSET and self.value is not None:
            raise ValueError("An unset carries no value.")

        return self


class ContextValue(_Written):
    """A key's value in a slice: what its latest set wrote, at the revision that set raised."""

    value: JsonValue

    @field_validator("value")
    @classmethod
    def checked_value(
        cls,
        value: JsonValue,
    ) -> JsonValue:
        """Require a value no longer than the limit."""

        return check_value(value)

    @classmethod
    def of(
        cls,
        write: ContextWrite,
    ) -> Self:
        """Return the value a set wrote.

        Raises:
            ValueError: The write is an unset, which leaves no value.
        """

        if write.kind is ContextWriteKind.UNSET:
            raise ValueError("An unset leaves no value.")

        return cls.model_validate(write.model_dump(exclude={"kind"}))


__all__ = [
    "AGENT_SLICE_PREFIX",
    "CONTEXT_INSTANCE_SLICE",
    "MAX_CONTEXT_KEY_LENGTH",
    "MAX_CONTEXT_VALUE_LENGTH",
    "ContextValue",
    "ContextWrite",
    "ContextWriteKind",
    "ContextWriter",
    "agent_of",
    "agent_slice",
    "check_key",
    "check_slice",
    "check_value",
]
