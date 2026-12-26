"""Tests for `azathoth context fold` (ADR 0176).

It removes, from this machine's database, the writes of a slice that its
latest finished compaction superseded; a slice never compacted folds
nothing. With `--dry-run` it says the same and removes nothing. It never
runs on a remote.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from azathoth import api
from azathoth.cli.parsing.targets import NEVER_ON_A_REMOTE
from azathoth.mutable_context import CONTEXT_INSTANCE_SLICE, ContextCompaction
from azathoth.persistence.repositories import open_repositories
from tests.cli.test_agent_commands import database, said

__all__ = ["database"]

AT = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def drafted(
    database: Path,
    *,
    finished: bool = True,
) -> None:
    """Write a tone three times, and keep a compaction through the second write."""

    with api.open(database) as instance:
        for tone in ("formal", "warm", "brisk"):
            instance.context.set("tone", tone)

    open_repositories(database).context_compactions.record(
        ContextCompaction(
            slice=CONTEXT_INSTANCE_SLICE,
            position=1,
            since=0,
            through=2,
            started_at=AT,
            finished_at=AT if finished else None,
            revision=2 if finished else None,
        )
    )


def kept(
    database: Path,
) -> list[int]:
    """Return the revisions of every write kept of the instance's slice."""

    return [
        write.revision
        for write in open_repositories(database).context.history(CONTEXT_INSTANCE_SLICE)
    ]


def test_a_compacted_slice_is_folded_through_its_compaction(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    drafted(database)

    assert said(capsys, "context", "fold", "--dry-run") == (
        0,
        "Would fold 2 superseded writes of slice instance up to revision 2, which "
        "compaction 1 compacted it through.\n",
        "",
    )
    assert kept(database) == [1, 2, 3]
    assert said(capsys, "context", "fold") == (
        0,
        "Folded 2 superseded writes of slice instance up to revision 2, which compaction 1 "
        "compacted it through.\n",
        "",
    )
    assert kept(database) == [3]


def test_a_slice_whose_compaction_is_unfinished_folds_nothing(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    drafted(database, finished=False)

    assert said(capsys, "context", "fold") == (
        0,
        "Slice instance was never compacted, so nothing is folded.\n",
        "",
    )
    assert kept(database) == [1, 2, 3]


@pytest.mark.usefixtures("database")
def test_a_slice_the_context_does_not_keep_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, out, err = said(capsys, "context", "fold", "--slice", "people")

    assert (status, out) == (1, "")
    assert "people" in err


def test_context_fold_never_runs_on_a_remote() -> None:
    assert NEVER_ON_A_REMOTE["context fold"] == (
        "context fold removes writes from this machine's database, so it takes no --remote."
    )
