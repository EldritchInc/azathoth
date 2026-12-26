"""The memory a workflow step declares it reads, each read filling one variable (ADR 0172).

A step whose prompt a template renders may declare reads of the wiki and of
the mutable context, beside its bindings. Each read fills one variable of
the template, cut to at most `max_tokens`, so what a step may be shown is
part of what the step is: its reads are kept in its document and counted in
its digests, and a step that declares none serializes as it always did.

A read of the wiki names the subject or question it reads, or the step
input that holds it, so one workflow can read of whatever its input names.
A read of the context reads the instance's slice, or, with `slice:
"agent"`, the slice of the agent the step's run acts for (ADR 0174).
"""

from enum import StrEnum
from typing import Annotated, Any, Final, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from azathoth.context import Context
from azathoth.mutable_context import AGENT_SLICE_PREFIX, agent_slice, check_key
from azathoth.mutable_context.memory import ContextScope, reached
from azathoth.prompting import MEMORY_READ_EVENT_TYPE, template_variables
from azathoth.wiki.pages import MAX_TOPIC_DEPTH
from azathoth.wiki.recall import MAX_RECALLED

MAX_READ_TOKENS: Final = 32_000
"""The most tokens one read may fill its variable with."""

MAX_LINK_HOPS: Final = 3
"""The most links a read of linked pages follows from its subject."""


class MemoryReadKind(StrEnum):
    """What a read reads."""

    PAGE = "page"
    LINKS = "links"
    TOPIC = "topic"
    RECALL = "recall"
    CONTEXT = "context"


class _Read(BaseModel):
    """What every read holds: the variable it fills, and how long it may be."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    variable: str
    max_tokens: int = Field(ge=1, le=MAX_READ_TOKENS)

    @field_validator("variable")
    @classmethod
    def named_as_python_names_are(
        cls,
        variable: str,
    ) -> str:
        """Require a variable named as a template's variables are: a Python name.

        Raises:
            ValueError: It is not one.
        """

        if not variable.isidentifier():
            raise ValueError(
                f"A read fills a variable named as Python names are, such as `about`; "
                f"got {variable!r}."
            )

        return variable

    @property
    def inputs(
        self,
    ) -> tuple[str, ...]:
        """Return the step inputs this read takes what it reads from."""

        return ()

    @model_serializer(mode="wrap")
    def serialize_without_what_it_does_not_name(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the read, omitting the targets it does not name."""

        serialized: dict[str, Any] = handler(self)

        return {name: value for name, value in serialized.items() if value is not None}


class _SubjectRead(_Read):
    """A read of a wiki subject, named in the document or held by a step input."""

    subject: UUID | None = None
    subject_input: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def names_one_subject(
        self,
    ) -> Self:
        """Require the subject, or the input that holds it, but not both.

        Raises:
            ValueError: It names neither, or both.
        """

        if (self.subject is None) == (self.subject_input is None):
            raise ValueError(
                f"A {self._kind()} read names its subject or the input that holds it, "
                "one and not both."
            )

        return self

    @property
    def inputs(
        self,
    ) -> tuple[str, ...]:
        """Return the step input that holds the subject, if one does."""

        return () if self.subject_input is None else (self.subject_input,)

    def _kind(
        self,
    ) -> str:
        """Return the kind of read this is, as documents name it."""

        return str(getattr(self, "kind", "wiki"))


class PageRead(_SubjectRead):
    """Read a wiki subject's page: what stands for it, its links and its topics."""

    kind: Literal[MemoryReadKind.PAGE] = MemoryReadKind.PAGE


class LinksRead(_SubjectRead):
    """Read a subject's page and the pages linked from it, up to `hops` links away."""

    kind: Literal[MemoryReadKind.LINKS] = MemoryReadKind.LINKS
    hops: int = Field(default=1, ge=1, le=MAX_LINK_HOPS)


class TopicRead(_SubjectRead):
    """Read a topic: the subjects in it and the topics it is in, `depth` levels deep."""

    kind: Literal[MemoryReadKind.TOPIC] = MemoryReadKind.TOPIC
    depth: int = Field(default=1, ge=1, le=MAX_TOPIC_DEPTH)


class RecallRead(_Read):
    """Read what the wiki recalls of a question, at most `limit` subjects of it."""

    kind: Literal[MemoryReadKind.RECALL] = MemoryReadKind.RECALL
    asked: str | None = Field(default=None, min_length=1)
    asked_input: str | None = Field(default=None, min_length=1)
    limit: int = Field(default=10, ge=1, le=MAX_RECALLED)

    @model_validator(mode="after")
    def names_one_question(
        self,
    ) -> Self:
        """Require what is asked, or the input that holds it, but not both.

        Raises:
            ValueError: It names neither, or both.
        """

        if (self.asked is None) == (self.asked_input is None):
            raise ValueError(
                "A recall read names what it asks or the input that holds it, one and not both."
            )

        return self

    @property
    def inputs(
        self,
    ) -> tuple[str, ...]:
        """Return the step input that holds what is asked, if one does."""

        return () if self.asked_input is None else (self.asked_input,)


class ContextRead(_Read):
    """Read the mutable context the run reads: one key's value, or every value without one.

    `slice` is `agent` for the slice of the agent the run acts for, or
    `agent:` and another agent's ID for that agent's, which the run reads
    when a grant lets its agent read it (ADR 0175); a read of the
    instance's names none, so it is kept as it always was.
    """

    kind: Literal[MemoryReadKind.CONTEXT] = MemoryReadKind.CONTEXT
    key: str | None = None
    slice: str | None = None

    @field_validator("slice")
    @classmethod
    def instance_named_as_none(
        cls,
        named: str | None,
    ) -> str | None:
        """Keep a read of the instance's slice as one that names no slice, and refuse any other.

        Raises:
            ValueError: The slice names none a step reads.
        """

        if named is None:
            return None

        scope = reached(named)

        if scope is ContextScope.INSTANCE:
            return None

        return scope.value if isinstance(scope, ContextScope) else agent_slice(scope)

    @property
    def scope(
        self,
    ) -> ContextScope | UUID:
        """Return whose slice the read reads: the instance's, its agent's, or another agent's ID."""

        return ContextScope.INSTANCE if self.slice is None else reached(self.slice)

    @field_validator("key")
    @classmethod
    def checked_key(
        cls,
        key: str | None,
    ) -> str | None:
        """Require a key that is one line, with no space around it."""

        return None if key is None else check_key(key)


MemoryRead = Annotated[
    PageRead | LinksRead | TopicRead | RecallRead | ContextRead,
    Field(discriminator="kind"),
]
"""One read a step declares, told apart by its `kind`."""


class RecordedRead(BaseModel):
    """What one read of a step read, as its step run records it (ADR 0172).

    `target` is what it read: a subject's ID, what a recall asked, or the
    context's slice and key. `revision` is the revision of the wiki, or of
    the context's slice, it read at; `digest` is the digest of the text it
    filled its variable with, which the step's context holds; `cut` is how
    many lines were cut to fit its budget.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    variable: str
    kind: MemoryReadKind
    target: JsonValue
    revision: int = Field(ge=0)
    digest: str = Field(min_length=1)
    cut: int = Field(default=0, ge=0)


def recorded_reads(
    context: Context,
) -> tuple[RecordedRead, ...]:
    """Return what a step's context says its reads read, in the order they were read."""

    return tuple(
        RecordedRead.model_validate(
            {
                name: event.payload[name]
                for name in RecordedRead.model_fields
                if name in event.payload
            }
        )
        for event in context.by_type(MEMORY_READ_EVENT_TYPE)
    )


def describe_recorded(
    read: RecordedRead,
) -> str:
    """Return one line saying what a read read, as `run show` prints it."""

    target = read.target

    if read.kind is MemoryReadKind.CONTEXT:
        key = target.get("key") if isinstance(target, dict) else None
        read_slice = target.get("slice") if isinstance(target, dict) else None
        whose = (
            "the agent's context"
            if isinstance(read_slice, str) and read_slice.startswith(AGENT_SLICE_PREFIX)
            else "the context"
        )
        what = f"every value of {whose}" if key is None else f"{whose}'s value of {key}"
    elif read.kind is MemoryReadKind.RECALL:
        what = f"what the wiki recalls of {target!r}"
    else:
        what = f"the {read.kind.value} of subject {target}"

    cut = f", {_counted(read.cut, 'line')} cut" if read.cut else ""

    return f"{read.variable}: {what} at revision {read.revision}, digest {read.digest[:12]}{cut}"


def _counted(
    count: int,
    noun: str,
) -> str:
    """Return a count and its noun, plural unless the count is one."""

    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _subject(
    read: PageRead | LinksRead | TopicRead,
    named: str,
) -> str:
    """Return the subject a read reads: named by its ID, or held by an input."""

    if read.subject is not None:
        return f"{named} {read.subject}"

    return f"the {named} of input {read.subject_input}"


def describe_read(
    read: MemoryRead,
) -> str:
    """Return one line saying what fills a read's variable, as `workflow show` prints it."""

    if isinstance(read, PageRead):
        what = f"the page of {_subject(read, 'subject')}"
    elif isinstance(read, LinksRead):
        what = f"the pages up to {_counted(read.hops, 'link')} from {_subject(read, 'subject')}"
    elif isinstance(read, TopicRead):
        topic = _subject(read, "topic")
        what = f"{topic}, {_counted(read.depth, 'level')} deep"
    elif isinstance(read, RecallRead):
        asked = f"input {read.asked_input}" if read.asked is None else repr(read.asked)
        what = f"what the wiki recalls of {asked}, at most {_counted(read.limit, 'subject')}"
    else:
        scope = read.scope
        whose = (
            "the agent's context"
            if scope is ContextScope.AGENT
            else "the context"
            if scope is ContextScope.INSTANCE
            else f"agent {scope}'s context"
        )
        what = f"every value of {whose}" if read.key is None else f"{whose}'s value of {read.key}"

    return f"{read.variable}: {what}, up to {_counted(read.max_tokens, 'token')}"


__all__ = [
    "MAX_LINK_HOPS",
    "MAX_READ_TOKENS",
    "ContextRead",
    "LinksRead",
    "MemoryRead",
    "MemoryReadKind",
    "PageRead",
    "RecallRead",
    "RecordedRead",
    "TopicRead",
    "describe_read",
    "describe_recorded",
    "recorded_reads",
    "template_variables",
]
