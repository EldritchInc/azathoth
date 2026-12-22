"""The memory Azathoth's environment configures, as a step's reads reach it (ADR 0172)."""

from azathoth.api.memory import memory_of
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.persistence import local_repositories
from azathoth.workflows.memory import MemoryAccess


def environment_memory() -> MemoryAccess:
    """Return the wiki and mutable context this process's environment configures."""

    return memory_of(local_repositories(CliRuntimeConfiguration.from_environment()))


__all__ = ["environment_memory"]
