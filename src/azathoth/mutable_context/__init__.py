"""The mutable context: slices of keyed values that runs and operators read and write (ADR 0172)."""

from azathoth.mutable_context.shapes import (
    AGENT_SLICE_PREFIX,
    CONTEXT_INSTANCE_SLICE,
    MAX_CONTEXT_KEY_LENGTH,
    MAX_CONTEXT_VALUE_LENGTH,
    RUN_SLICE_PREFIX,
    ContextValue,
    ContextWrite,
    ContextWriteKind,
    ContextWriter,
    agent_of,
    agent_slice,
    check_key,
    check_slice,
    is_run_slice,
    run_slice,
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
    "RUN_SLICE_PREFIX",
    "ContextRepository",
    "ContextValue",
    "ContextWrite",
    "ContextWriteKind",
    "ContextWriter",
    "InMemoryContextRepository",
    "SQLiteContextRepository",
    "SqlContextRepository",
    "agent_of",
    "agent_slice",
    "check_key",
    "check_slice",
    "is_run_slice",
    "run_slice",
]
