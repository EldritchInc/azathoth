"""Folding a compacted slice's superseded writes, for the Azathoth CLI (ADR 0176)."""

import sys

from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.mutable_context import check_slice, superseded
from azathoth.persistence.repositories import SCHEMA_TABLES, open_repositories


def fold_context(
    slice_id: str,
    *,
    dry_run: bool = False,
) -> int:
    """Remove the writes of a slice of this machine's database that its compaction superseded.

    Each write up to the revision the slice's latest finished compaction
    compacted it through, and that a later write to its key superseded, is
    removed; each key's latest write is kept, an unset still in effect
    included. A slice never compacted folds nothing. With `dry_run`, says
    the same and removes nothing.
    """

    location = CliRuntimeConfiguration.from_environment().location

    try:
        check_slice(slice_id)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    try:
        repositories = open_repositories(location)
        repositories.database.prepare(SCHEMA_TABLES)
        finished = [
            compaction
            for compaction in repositories.context_compactions.compactions(slice_id)
            if compaction.finished
        ]

        if not finished:
            print(f"Slice {slice_id} was never compacted, so nothing is folded.")

            return 0

        compaction = finished[-1]
        removed = (
            superseded(repositories.context.history(slice_id), compaction.through)
            if dry_run
            else repositories.context.fold(slice_id, through=compaction.through)
        )
    except Exception as exc:
        print(
            f"Unable to fold slice {slice_id} in {location.display()}: {exc}",
            file=sys.stderr,
        )

        return 1

    count = len(removed)

    print(
        f"{'Would fold' if dry_run else 'Folded'} {count} superseded "
        f"write{'' if count == 1 else 's'} of slice {slice_id} up to revision "
        f"{compaction.through}, which compaction {compaction.position} compacted it through."
    )

    return 0


__all__ = [
    "fold_context",
]
