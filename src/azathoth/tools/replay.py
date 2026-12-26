"""The key a replayable tool's recorded outputs are kept and found under (ADR 0177).

A tool call is known by the implementation that runs, named by its content
digest, the inputs it is given, and, for a tool that reads what the
instance keeps, what it reads at: for the wiki's tools, the wiki's
revision, the reader its run reads as, its caller and, for a tree not
started for production, the tree whose own memory it also reads. So an
output is never given for another caller's, another reader's or another
tree's, and a changed wiki asks again. A key names its version and that it
is a tool's, so it never matches a model's.
"""

from collections.abc import Mapping
from typing import Final, Protocol, runtime_checkable

from pydantic import JsonValue

from azathoth.revisions.digest import json_digest
from azathoth.tools.implementation import ToolImplementation

TOOL_REPLAY_KEY_VERSION: Final = 1
"""The version of what a tool's replay key holds, so a key never matches one made otherwise."""


@runtime_checkable
class ReadsAtReplay(Protocol):
    """An executor whose tools read what the instance keeps, and can say what they read at."""

    def replay_reads(
        self,
        implementation: ToolImplementation,
    ) -> JsonValue:
        """Return what the implementation would read at, run now by the running step, or None."""

        ...


def replay_reads(
    executor: object,
    implementation: ToolImplementation,
) -> JsonValue:
    """Return what an executor's implementation reads at, or None when it reads nothing kept."""

    if isinstance(executor, ReadsAtReplay):
        return executor.replay_reads(implementation)

    return None


def tool_replay_key(
    *,
    implementation: str,
    inputs: Mapping[str, JsonValue],
    reads: JsonValue = None,
) -> str:
    """Return the digest a tool call's recorded outputs are kept and found under.

    `implementation` is the content digest of the implementation that runs,
    `inputs` what it is given, and `reads` what it reads at, or None.
    """

    return json_digest(
        {
            "version": TOOL_REPLAY_KEY_VERSION,
            "kind": "tool",
            "implementation": implementation,
            "inputs": dict(inputs),
            "reads": reads,
        }
    )


__all__ = [
    "TOOL_REPLAY_KEY_VERSION",
    "ReadsAtReplay",
    "replay_reads",
    "tool_replay_key",
]
