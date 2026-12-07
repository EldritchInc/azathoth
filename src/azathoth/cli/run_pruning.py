"""Removing the runs nothing still needs, for the Azathoth CLI (ADR 0160)."""

import sys
from datetime import datetime

from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.persistence.repositories import SCHEMA_TABLES, open_repositories
from azathoth.workflows.run_pruning import plan_pruning, prune


def prune_runs(
    *,
    before: datetime,
    dry_run: bool = False,
) -> int:
    """Remove the runs of this machine's database that finished before a moment.

    Says how many runs were removed and how many that finished before then
    were kept because something names them. With `dry_run`, says the same
    and removes nothing.
    """

    location = CliRuntimeConfiguration.from_environment().location

    try:
        database = open_repositories(location).database
        database.prepare(SCHEMA_TABLES)
        plan = plan_pruning(database, before)

        if not dry_run:
            prune(database, plan)
    except Exception as exc:
        print(
            f"Unable to prune the runs in {location.display()}: {exc}",
            file=sys.stderr,
        )
        return 1

    removed = len(plan.runs)

    print(
        f"{'Would remove' if dry_run else 'Removed'} {removed} "
        f"run{'' if removed == 1 else 's'} that finished before {before.isoformat()}."
    )

    if plan.kept:
        one = plan.kept == 1
        print(
            f"{'Would keep' if dry_run else 'Kept'} {plan.kept} that production, a benchmark, "
            "an experiment, feedback or replay still names, with the runs "
            f"{'it started or was' if one else 'they started or were'} started by."
        )

    return 0


__all__ = [
    "prune_runs",
]
