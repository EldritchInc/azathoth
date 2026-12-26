"""Domain models describing durable tool implementations."""

import re
from typing import Any, Final, Literal, Self, get_args
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from azathoth.sensitivity import Sensitivity, effective_sensitivity
from azathoth.tools.mcp_binding import MCP_TOOL_RUNTIME, McpToolBinding

SideEffect = Literal["read", "write", "delete", "send", "spend"]
"""What a tool may do beyond returning its output (ADR 0163)."""

SIDE_EFFECTS: Final[tuple[SideEffect, ...]] = get_args(SideEffect)
"""Every side effect, in the order they are listed: what an undeclared implementation may do."""

UNDECLARED_DATA_LABELS: Final = (Sensitivity.PUBLIC, Sensitivity.INTERNAL)
"""The labels of the data an implementation that declares none may be given: never restricted."""

PROCESS_TOOL_RUNTIME = "process"
"""The runtime name of tool implementations executed as subprocesses."""

WORKFLOW_TOOL_RUNTIME = "workflow"
"""The runtime name of tool implementations that run child workflows in process (ADR 0159)."""

WORKFLOW_RUN_OPERATION = "run"
"""The operation that invokes one child workflow and returns its result."""

WORKFLOW_LOOP_OPERATION = "loop"
"""The operation that invokes one child workflow until it is done, carrying its state."""

WORKFLOW_MAP_OPERATION = "map"
"""The operation that invokes one child workflow per item of a list, several at a time."""

WORKFLOW_OPERATIONS = (WORKFLOW_RUN_OPERATION, WORKFLOW_LOOP_OPERATION, WORKFLOW_MAP_OPERATION)
"""The operations a workflow implementation may name as its entrypoint."""

WIKI_TOOL_RUNTIME = "wiki"
"""The runtime name of tool implementations that reach the wiki from a step (ADR 0165)."""

WIKI_SUBMIT_OPERATION = "submit"
"""The operation that submits claims on evidence, and returns the receipt at once."""

WIKI_RECEIPT_OPERATION = "receipt"
"""The operation that says where a submission stands."""

WIKI_READ_OPERATION = "read"
"""The operation that reads what stands of a subject, its history, and its submissions."""

WIKI_PAGE_OPERATION = "page"
"""The operation that shows a subject's page and its summary, as the run may see it (ADR 0167)."""

WIKI_RECALL_OPERATION = "recall"
"""The operation that recalls what the wiki knows by a name or description (ADR 0170)."""

WIKI_OPERATIONS = (
    WIKI_SUBMIT_OPERATION,
    WIKI_RECEIPT_OPERATION,
    WIKI_READ_OPERATION,
    WIKI_PAGE_OPERATION,
    WIKI_RECALL_OPERATION,
)
"""The operations a wiki implementation may name as its entrypoint."""

CONTEXT_TOOL_RUNTIME = "context"
"""The runtime name of tool implementations that read and write the mutable context (ADR 0172)."""

CONTEXT_GET_OPERATION = "get"
"""The operation that reads one key of the mutable context, or all of it, as the run may see it."""

CONTEXT_SET_OPERATION = "set"
"""The operation that sets one key of the mutable context, written by the step."""

CONTEXT_OPERATIONS = (CONTEXT_GET_OPERATION, CONTEXT_SET_OPERATION)
"""The operations a context implementation may name as its entrypoint."""

PROCESS_TOOL_TIMEOUT_ENVIRONMENT_VARIABLE = "AZATHOTH_TOOL_TIMEOUT_SECONDS"
"""The variable that tells a process tool its own timeout, in seconds (ADR 0093)."""

TRACEPARENT_ENVIRONMENT_VARIABLE = "TRACEPARENT"
"""The variable carrying the W3C `traceparent` of the step a process tool runs in (ADR 0100)."""

TRACESTATE_ENVIRONMENT_VARIABLE = "TRACESTATE"
"""The variable carrying the W3C `tracestate` of the step a process tool runs in (ADR 0100)."""

TRACE_CONTEXT_ENVIRONMENT_VARIABLES = (
    TRACEPARENT_ENVIRONMENT_VARIABLE,
    TRACESTATE_ENVIRONMENT_VARIABLE,
)
"""The variables carrying a step's trace context to a process tool."""

LINEAGE_ENVIRONMENT_VARIABLE = "AZATHOTH_LINEAGE"
"""The variable carrying the lineage of the step a process tool runs in (ADR 0104)."""

MANAGED_ENVIRONMENT_VARIABLES = (
    PROCESS_TOOL_TIMEOUT_ENVIRONMENT_VARIABLE,
    *TRACE_CONTEXT_ENVIRONMENT_VARIABLES,
    LINEAGE_ENVIRONMENT_VARIABLE,
)
"""The variables the engine sets itself: never inherited, and never grantable."""

ENVIRONMENT_GRANT_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*\*?$"
"""A grant names one variable, or a prefix of names followed by `*` (ADR 0099)."""

ENVIRONMENT_PREFIX_WILDCARD = "*"
"""The suffix that turns a grant into a prefix of variable names."""

_ENVIRONMENT_GRANT = re.compile(ENVIRONMENT_GRANT_PATTERN)

CONTENT_INPUT_NAME_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"
"""A content input is named as a tool input is: letters, digits and underscores (ADR 0114)."""

_CONTENT_INPUT_NAME = re.compile(CONTENT_INPUT_NAME_PATTERN)

_PROCESS_ONLY_FIELDS = (
    "command",
    "timeout_seconds",
)


class ToolImplementation(BaseModel):
    """Describe a versioned executable implementation of a tool.

    A process implementation declares the command that interprets its
    source, for example `["bash"]` or `["python3"]`, and optionally a timeout.
    Its source is the script that command runs, so the implementation digest
    covers exactly what executes. Other runtimes declare neither field, and
    an implementation that leaves them unset serializes without them, so its
    documents and content digests are unchanged.

    An MCP implementation runs no source: it declares the binding of the
    tool an MCP server serves that it calls, and may declare a timeout
    (ADR 0119). A workflow implementation runs no source either: its
    entrypoint names the engine's operation it runs, such as `run`, and it
    may declare a timeout (ADR 0159). Every other implementation declares a
    source, and none declares a binding; one without a binding serializes
    without it.

    A process implementation may also grant itself environment variables
    beyond the base environment every process tool receives: exact names, or
    prefixes ending in `*` (ADR 0099), and so may an MCP implementation
    whose server it starts over stdio. An implementation without grants
    serializes without them.

    A process implementation may name some of its inputs content inputs: each
    is given as a file holding the content a handle names, rather than as the
    handle (ADR 0114). An implementation without content inputs serializes
    without them.

    An implementation with content inputs may name an extraction output: the
    output holding what the tool extracted from them, which the engine checks,
    keeps and records, and replaces with a handle naming it (ADR 0114). An
    implementation without one serializes without it.

    A process implementation may instead, or as well, name one of its inputs
    its extraction source: its extraction output is then of the value it was
    given in that input, such as a step's output, which the engine keeps as
    the extraction's source (ADR 0168). An implementation without one
    serializes without it.

    An implementation may declare its side effects, from read, write,
    delete, send and spend, and the labels of the data it may be given
    (ADR 0163). Each is kept in one order, each name once. Undeclared side
    effects are all five, and undeclared labels public and internal, never
    restricted; an implementation that declares neither serializes without
    them, and one that declares no side effects keeps the empty list.

    An implementation may say it is `replayable`: a step running it may then
    replay its recorded outputs instead of running it again (ADR 0177). Only
    one that declares it does nothing but read may say so, and none that
    keeps an extraction or is given content. One that does not say so
    serializes without it.
    """

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=uuid4)
    tool_id: UUID
    tool_version: str = Field(min_length=1)
    version: str = Field(default="1.0.0", min_length=1)
    runtime: str = Field(min_length=1)
    entrypoint: str = Field(default="run", min_length=1)
    source: str | None = Field(default=None, min_length=1)

    command: tuple[str, ...] | None = Field(
        default=None,
        min_length=1,
    )

    timeout_seconds: float | None = Field(
        default=None,
        gt=0.0,
    )

    environment: tuple[str, ...] = ()

    content_inputs: tuple[str, ...] = ()

    extraction_output: str | None = None

    extraction_source: str | None = None

    mcp: McpToolBinding | None = None

    side_effects: tuple[SideEffect, ...] | None = None

    data_labels: tuple[Sensitivity, ...] | None = None

    replayable: bool = False

    @field_validator("side_effects")
    @classmethod
    def order_side_effects(
        cls,
        side_effects: tuple[SideEffect, ...] | None,
    ) -> tuple[SideEffect, ...] | None:
        """Keep side effects in the order they are listed, each named once."""

        if side_effects is None:
            return None

        if len(set(side_effects)) != len(side_effects):
            raise ValueError("An implementation names each side effect once.")

        return tuple(effect for effect in SIDE_EFFECTS if effect in side_effects)

    @field_validator("data_labels")
    @classmethod
    def order_data_labels(
        cls,
        data_labels: tuple[Sensitivity, ...] | None,
    ) -> tuple[Sensitivity, ...] | None:
        """Keep labels from public to restricted, each named once, at least one of them."""

        if data_labels is None:
            return None

        if not data_labels:
            raise ValueError(
                "An implementation that declares the data labels it may be given names at "
                "least one."
            )

        if len(set(data_labels)) != len(data_labels):
            raise ValueError("An implementation names each data label once.")

        return tuple(sorted(data_labels, key=lambda label: label.rank))

    @property
    def side_effects_in_effect(
        self,
    ) -> tuple[SideEffect, ...]:
        """Return what the implementation may do: what it declares, or, undeclared, anything."""

        return SIDE_EFFECTS if self.side_effects is None else self.side_effects

    @property
    def data_labels_in_effect(
        self,
    ) -> tuple[Sensitivity, ...]:
        """Return the labels it may be given: those it declares, or, undeclared, not restricted."""

        return UNDECLARED_DATA_LABELS if self.data_labels is None else self.data_labels

    def may_receive(
        self,
        label: Sensitivity | None,
    ) -> bool:
        """Return whether data of a label may be given to it; unlabelled data is internal."""

        return effective_sensitivity(label) in self.data_labels_in_effect

    @model_validator(mode="after")
    def validate_mcp_binding(self) -> Self:
        """Require a binding and no source of MCP implementations, and the reverse of others.

        Raises:
            ValueError: An MCP implementation declares no binding, or a
                source or an entrypoint; another declares a binding, or no
                source.
        """

        if self.runtime == MCP_TOOL_RUNTIME:
            if self.mcp is None:
                raise ValueError("MCP tool implementations must declare an MCP binding.")

            if self.source is not None:
                raise ValueError(
                    "An MCP tool implementation runs the tool its binding names, so it "
                    "declares no source."
                )

            if "entrypoint" in self.model_fields_set:
                raise ValueError(
                    "An MCP tool implementation runs the tool its binding names, so it "
                    "declares no entrypoint."
                )

            return self

        if self.mcp is not None:
            raise ValueError("Only MCP tool implementations may declare an MCP binding.")

        if self.runtime == WORKFLOW_TOOL_RUNTIME:
            if self.source is not None:
                raise ValueError(
                    "A workflow tool implementation runs the engine's operation its entrypoint "
                    "names, so it declares no source."
                )

            if self.entrypoint not in WORKFLOW_OPERATIONS:
                raise ValueError(
                    f"Workflow tool implementation entrypoint {self.entrypoint!r} names no "
                    f"operation; operations: {', '.join(WORKFLOW_OPERATIONS)}."
                )

            return self

        if self.runtime == WIKI_TOOL_RUNTIME:
            if self.source is not None:
                raise ValueError(
                    "A wiki tool implementation runs the engine's operation its entrypoint "
                    "names, so it declares no source."
                )

            if self.entrypoint not in WIKI_OPERATIONS:
                raise ValueError(
                    f"Wiki tool implementation entrypoint {self.entrypoint!r} names no "
                    f"operation; operations: {', '.join(WIKI_OPERATIONS)}."
                )

            return self

        if self.runtime == CONTEXT_TOOL_RUNTIME:
            if self.source is not None:
                raise ValueError(
                    "A context tool implementation runs the engine's operation its entrypoint "
                    "names, so it declares no source."
                )

            if self.entrypoint not in CONTEXT_OPERATIONS:
                raise ValueError(
                    f"Context tool implementation entrypoint {self.entrypoint!r} names no "
                    f"operation; operations: {', '.join(CONTEXT_OPERATIONS)}."
                )

            return self

        if self.source is None:
            raise ValueError(
                "Tool implementations other than MCP and workflow ones must declare a source."
            )

        return self

    @model_validator(mode="after")
    def validate_extraction_output(self) -> Self:
        """Require a well-formed extraction output, beside content inputs or an extraction source.

        Raises:
            ValueError: The name is malformed, the implementation has nothing
                to extract from, or it names an extraction source without an
                extraction output.
        """

        if self.extraction_output is None:
            if self.extraction_source is not None:
                raise ValueError(
                    "An extraction source names the input a tool extracts from, so an "
                    "implementation with one names its extraction output."
                )

            return self

        if _CONTENT_INPUT_NAME.fullmatch(self.extraction_output) is None:
            raise ValueError(
                f"Extraction output {self.extraction_output!r} must be a name of letters, "
                "digits and underscores."
            )

        if not self.content_inputs and self.extraction_source is None:
            raise ValueError(
                "An extraction output holds what a tool extracted from its content inputs or "
                "its extraction source, so an implementation with one takes at least one of "
                "them."
            )

        return self

    @model_validator(mode="after")
    def validate_extraction_source(self) -> Self:
        """Require a well-formed extraction source, only on process implementations (ADR 0168).

        Raises:
            ValueError: Another runtime declares one, its name is malformed,
                or it is also one of the implementation's content inputs.
        """

        name = self.extraction_source

        if name is None:
            return self

        if self.runtime != PROCESS_TOOL_RUNTIME:
            raise ValueError("Only process tool implementations may take an extraction source.")

        if _CONTENT_INPUT_NAME.fullmatch(name) is None:
            raise ValueError(
                f"Extraction source {name!r} must be a name of letters, digits and underscores."
            )

        if name in self.content_inputs:
            raise ValueError(
                f"Input {name!r} cannot be both a content input and the extraction source."
            )

        return self

    @model_validator(mode="after")
    def validate_content_inputs(self) -> Self:
        """Require well-formed, unique content input names, and only on process implementations.

        Raises:
            ValueError: A name is malformed or repeated, or another runtime
                declares content inputs.
        """

        if not self.content_inputs:
            return self

        if self.runtime != PROCESS_TOOL_RUNTIME:
            raise ValueError("Only process tool implementations may take content inputs.")

        for name in self.content_inputs:
            if _CONTENT_INPUT_NAME.fullmatch(name) is None:
                raise ValueError(
                    f"Content input {name!r} must be a name of letters, digits and underscores."
                )

        if len(set(self.content_inputs)) != len(self.content_inputs):
            raise ValueError("Content inputs must be unique.")

        return self

    @model_validator(mode="after")
    def validate_environment_grants(self) -> Self:
        """Require well-formed, unique grants, and only on process implementations.

        Raises:
            ValueError: A grant is malformed, repeated, names a variable the
                engine manages, or is declared by another runtime.
        """

        if not self.environment:
            return self

        if self.runtime == MCP_TOOL_RUNTIME:
            if self.mcp is not None and not self.mcp.server.is_stdio:
                raise ValueError(
                    "An MCP tool implementation whose server is reached over HTTP starts no "
                    "process, so it may not grant environment variables."
                )
        elif self.runtime != PROCESS_TOOL_RUNTIME:
            raise ValueError(
                "Only process tool implementations, and MCP ones whose server they start, "
                "may grant environment variables."
            )

        for grant in self.environment:
            if _ENVIRONMENT_GRANT.fullmatch(grant) is None:
                raise ValueError(
                    f"Environment grant {grant!r} must be a variable name, "
                    "or a prefix of one followed by '*'."
                )

            if grant == PROCESS_TOOL_TIMEOUT_ENVIRONMENT_VARIABLE:
                raise ValueError(
                    f"{PROCESS_TOOL_TIMEOUT_ENVIRONMENT_VARIABLE} is set by the engine "
                    "from timeout_seconds and cannot be granted."
                )

            if grant in TRACE_CONTEXT_ENVIRONMENT_VARIABLES:
                raise ValueError(
                    f"{grant} is set by the engine from the active trace and cannot be granted."
                )

            if grant == LINEAGE_ENVIRONMENT_VARIABLE:
                raise ValueError(
                    f"{LINEAGE_ENVIRONMENT_VARIABLE} is set by the engine from the running "
                    "step and cannot be granted."
                )

        if len(set(self.environment)) != len(self.environment):
            raise ValueError("Environment grants must be unique.")

        return self

    @model_validator(mode="after")
    def validate_process_configuration(self) -> Self:
        """Require a command for process implementations, and only for them.

        A timeout is a process, an MCP or a workflow implementation's.
        """

        if self.runtime == PROCESS_TOOL_RUNTIME:
            if self.command is None:
                raise ValueError("Process tool implementations must declare a command.")

            if any(not argument for argument in self.command):
                raise ValueError("Process tool implementation command arguments cannot be empty.")

            return self

        if self.command is not None:
            raise ValueError("Only process tool implementations may declare a command.")

        if self.timeout_seconds is not None and self.runtime not in (
            MCP_TOOL_RUNTIME,
            WORKFLOW_TOOL_RUNTIME,
        ):
            raise ValueError(
                "Only process, MCP and workflow tool implementations may declare a timeout."
            )

        return self

    @model_validator(mode="after")
    def validate_replayable(self) -> Self:
        """Require a replayable implementation to declare it only reads, and to keep nothing.

        Raises:
            ValueError: It declares no side effects, or one other than read,
                or it is given content or keeps an extraction.
        """

        if not self.replayable:
            return self

        if self.side_effects is None:
            raise ValueError(
                "A replayable tool implementation declares its side effects, and does "
                "nothing but read; this one declares none, so it may do anything."
            )

        other = [effect for effect in self.side_effects if effect != "read"]

        if other:
            raise ValueError(
                "A replayable tool implementation does nothing but read; this one may "
                f"{', '.join(other)}."
            )

        if self.content_inputs or self.extraction_output is not None:
            raise ValueError(
                "A replayable tool implementation is given no content and keeps no "
                "extraction, since a replayed output names nothing kept."
            )

        return self

    @model_serializer(mode="wrap")
    def serialize_without_unset_process_fields(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the implementation, omitting unset optional fields.

        An MCP implementation is serialized without an entrypoint, which it
        cannot declare.
        """

        serialized: dict[str, Any] = handler(self)

        for name in _PROCESS_ONLY_FIELDS:
            if serialized.get(name) is None:
                serialized.pop(name, None)

        for name in ("source", "mcp"):
            if serialized.get(name) is None:
                serialized.pop(name, None)

        if self.runtime == MCP_TOOL_RUNTIME:
            serialized.pop("entrypoint", None)

        for name in ("environment", "content_inputs", "extraction_output", "extraction_source"):
            if not serialized.get(name):
                serialized.pop(name, None)

        #
        # An undeclared side effect or label is left out, so an implementation
        # that declares neither keeps its document and digest (ADR 0163). One
        # that declares no side effects keeps an empty list: it says so.
        #
        for name in ("side_effects", "data_labels"):
            if serialized.get(name) is None:
                serialized.pop(name, None)

        #
        # An implementation that does not say it is replayable is left as it
        # was, document and digest (ADR 0177).
        #
        if not serialized.get("replayable"):
            serialized.pop("replayable", None)

        return serialized
