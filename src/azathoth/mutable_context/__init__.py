"""The mutable context: slices of keyed values that runs and operators read and write (ADR 0172)."""

from azathoth.mutable_context.shapes import (
    AGENT_SLICE_PREFIX,
    CONTEXT_INSTANCE_SLICE,
    MAX_CONTEXT_KEY_LENGTH,
    MAX_CONTEXT_VALUE_LENGTH,
    ContextValue,
    ContextWrite,
    ContextWriteKind,
    ContextWriter,
    agent_slice,
    check_key,
    check_slice,
)
from azathoth.mutable_context.storage import (
    CONTEXT_TABLES,
    ContextRepository,
    InMemoryContextRepository,
    SqlContextRepository,
    SQLiteContextRepository,
)

__all__ = [
    "AGENT_SLICE_PREFIX",
    "CONTEXT_INSTANCE_SLICE",
    "CONTEXT_TABLES",
    "MAX_CONTEXT_KEY_LENGTH",
    "MAX_CONTEXT_VALUE_LENGTH",
    "ContextRepository",
    "ContextValue",
    "ContextWrite",
    "ContextWriteKind",
    "ContextWriter",
    "InMemoryContextRepository",
    "SQLiteContextRepository",
    "SqlContextRepository",
    "agent_slice",
    "check_key",
    "check_slice",
]
