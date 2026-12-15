"""The wiki Azathoth's environment configures, as wiki tools reach it (ADR 0165)."""

from azathoth.api.wiki import access_of
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.persistence import local_repositories
from azathoth.wiki import WikiAccess


def environment_wiki() -> WikiAccess:
    """Return the wiki this process's environment configures, read afresh for each call."""

    return access_of(local_repositories(CliRuntimeConfiguration.from_environment()))


__all__ = ["environment_wiki"]
