"""Exceptions raised by tool execution."""


class ToolExecutionError(RuntimeError):
    """Base exception raised when tool execution fails."""


class UnsupportedToolRuntimeError(ToolExecutionError):
    """Raised when an executor cannot execute an implementation runtime."""


class ToolEntrypointError(ToolExecutionError):
    """Raised when a tool implementation has an invalid entrypoint."""


class ToolDataRefusedError(ToolExecutionError):
    """Raised when a step would give a tool data of a label it may not be given (ADR 0163).

    Nothing is given: the tool does not run.
    """


class ToolSideEffectRefusedError(ToolExecutionError):
    """Raised when a step would run a tool that may do what its instance refuses (ADR 0163).

    The tool does not run.
    """
