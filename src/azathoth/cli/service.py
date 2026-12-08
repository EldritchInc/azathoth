"""The service API the command line calls (ADR 0120).

Commands the API covers call it through the instance this module opens over
the configured database, so the command line, azathoth-mcp and the local
editor share one way to read and change it. A command run with `--remote`
is given the instance connected to that remote instead (ADR 0140).
"""

import sys
from collections.abc import Sequence

from azathoth import api
from azathoth.cli.bootstrap import current_models
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.persistence import local_repositories, repositories
from azathoth.cli.remote_choice import connected_instance
from azathoth.context import Caller, WorkflowLineage
from azathoth.providers import ModelCatalog, ProviderModel
from azathoth.revisions import Author, AuthorError, LineageRecord, resolve_author


def service_instance(
    configuration: CliRuntimeConfiguration,
) -> api.Instance:
    """Return the service API over the configured database, reaching no provider.

    The instance is made over the command line's own repositories rather
    than opened, so a command treats a database that does not exist yet as
    it always has: an SQLite file is created as it is first used. A command
    run with `--remote` is given the instance connected to that remote.

    Raises:
        DatabaseUnavailableError: The database is PostgreSQL, and the
            `postgres` extra is not installed.
        InvalidArgumentError: The remote's URL is not an http or https URL,
            or its token is not set.
        NotFoundError: No remote has the name `--remote` gave.
    """

    connected = connected_instance(configuration, _local_instance)

    if connected is not None:
        return connected

    return api.Azathoth(repositories(configuration))


def _local_instance(
    configuration: CliRuntimeConfiguration,
) -> api.Azathoth:
    """Return the service API over the configured database, to find a remote it names."""

    return api.Azathoth(local_repositories(configuration))


class CatalogDirectory:
    """One provider's models, as the command line discovered them, for the service API to ask."""

    def __init__(
        self,
        provider: str,
        models: tuple[ProviderModel, ...],
    ) -> None:
        """Serve `models`, every one `provider`'s."""

        self._provider = provider
        self._models = models

    @property
    def provider(
        self,
    ) -> str:
        """Return the provider these models are served by."""

        return self._provider

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return the provider's models, as discovered."""

        return self._models

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one of the provider's models, by its name at the provider."""

        return next((model for model in self._models if model.model == identifier), None)


def catalog_directories(
    catalog: ModelCatalog,
) -> tuple[CatalogDirectory, ...]:
    """Return one directory for each provider of a catalog, serving its models in order."""

    providers = dict.fromkeys(model.provider for model in catalog.models)

    return tuple(
        CatalogDirectory(
            provider,
            tuple(
                ProviderModel.model_validate(model.model_dump())
                for model in catalog.models
                if model.provider == provider
            ),
        )
        for provider in providers
    )


def provider_instance(
    configuration: CliRuntimeConfiguration,
) -> api.Instance:
    """Return the service API over the configured database, serving what the providers serve.

    A command that asks what the providers serve, such as adding a judge,
    calls this one. The models are the ones every other command discovers,
    asked once as the instance is made, so the API and the command line
    never see different models. A command run with `--remote` is given the
    instance connected to that remote, which asks its own providers.

    Raises:
        DatabaseUnavailableError: The database is PostgreSQL, and the
            `postgres` extra is not installed.
        InvalidArgumentError: The remote's URL is not an http or https URL,
            or its token is not set.
        ModelDiscoveryError: A provider that is on could not be discovered.
        NotFoundError: No remote has the name `--remote` gave.
    """

    connected = connected_instance(configuration, _local_instance)

    if connected is not None:
        return connected

    return api.Azathoth(
        repositories(configuration),
        directories=catalog_directories(current_models(configuration)),
    )


def history_line(
    entry: api.WorkflowSummary | api.ToolSummary | api.BenchmarkSummary,
) -> str:
    """Return the start of one history line: revision number, import time and digest prefix."""

    revision = entry.revision
    imported = revision.imported_at.isoformat() if revision.imported_at is not None else "unknown"

    return f"{revision.number}  {imported}  {revision.content_digest[:12]}"


def identical_note(
    entry: api.WorkflowSummary | api.ToolSummary | api.BenchmarkSummary,
) -> str:
    """Return the note ending a history line whose revision reverted to an earlier one."""

    identical = entry.revision.identical_to

    return f"  identical to revision {identical}" if identical is not None else ""


def import_note(
    imported: api.WorkflowDetail | api.ToolDetail | api.BenchmarkDetail,
) -> str:
    """Return the note an import names the earlier revision it is identical to with."""

    identical = imported.revision.identical_to

    return f" (identical to revision {identical})" if identical is not None else ""


def author_note(
    entry: api.WorkflowSummary | api.ToolSummary | api.BenchmarkSummary,
) -> str:
    """Return the note a history line names who imported its revision with (ADR 0122)."""

    author = entry.revision.author

    return f"  by {author.name}" if author is not None else ""


def lineage_lines(
    number: int,
    lineage: Sequence[LineageRecord],
) -> tuple[str, ...]:
    """Return the lines `show` names one revision's digest, parent and author with (ADR 0122).

    The parent is named by its number among the lineage's revisions, or by
    its revision digest when it is not one of them.

    Raises:
        LookupError: The lineage records no revision with that number.
    """

    record = next((candidate for candidate in lineage if candidate.number == number), None)

    if record is None:
        raise LookupError(f"Revision {number} has no lineage record.")

    parent = next(
        (candidate for candidate in lineage if candidate.revision_digest == record.parent_digest),
        None,
    )

    if parent is not None:
        parent_line = f"Parent: revision {parent.number}"
    elif record.parent_digest is not None:
        parent_line = f"Parent: {record.parent_digest}"
    else:
        parent_line = "Parent: none"

    return (
        f"Revision Digest: {record.revision_digest}",
        parent_line,
        f"Author: {record.author}" if record.author is not None else "Author: unknown",
    )


def revision_lineage_lines(
    revision: api.Revision,
) -> tuple[str, ...]:
    """Return the lines `show` names a revision's digest, parent and author with (ADR 0122).

    They are the lines `lineage_lines` gives, read from the service API's
    view of the revision, so a revision a remote holds is shown the same
    (ADR 0140).
    """

    if revision.parent_number is not None:
        parent_line = f"Parent: revision {revision.parent_number}"
    elif revision.parent_digest is not None:
        parent_line = f"Parent: {revision.parent_digest}"
    else:
        parent_line = "Parent: none"

    author = revision.author

    if author is None:
        author_line = "Author: unknown"
    elif author.email is None:
        author_line = f"Author: {author.name}"
    else:
        author_line = f"Author: {author.name} <{author.email}>"

    return (f"Revision Digest: {revision.revision_digest}", parent_line, author_line)


def current_author() -> Author | None:
    """Return who a command records as the author, or say why it cannot tell (ADR 0122).

    It is `AZATHOTH_AUTHOR`, or the operating system's username. When neither
    can be used, the reason is printed to standard error and None returned.
    """

    try:
        return resolve_author()
    except AuthorError as exc:
        print(str(exc), file=sys.stderr)

        return None


def local_caller(
    lineage: WorkflowLineage | None,
) -> Caller | None:
    """Return who a command starts a tree as: the author it runs as, never authenticated.

    A run another run's step started records no caller, since its lineage
    carries its root's; nor does a command that cannot tell who runs it,
    whose tree then holds only the compartment everyone holds (ADR 0165).
    """

    if lineage is not None:
        return None

    try:
        return Caller(principal=str(resolve_author()))
    except AuthorError:
        return None


__all__ = [
    "author_note",
    "current_author",
    "local_caller",
    "history_line",
    "lineage_lines",
    "revision_lineage_lines",
    "identical_note",
    "import_note",
    "CatalogDirectory",
    "catalog_directories",
    "provider_instance",
    "service_instance",
]
