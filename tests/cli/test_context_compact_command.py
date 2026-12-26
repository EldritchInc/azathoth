"""Tests for `azathoth context compact` (ADR 0176).

It compacts a slice with the compactor named and says, for each group,
what its run set, unset and kept, and why; a compaction left to be carried
on exits 1.
"""

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest

from azathoth import api
from azathoth.cli.context import render_compaction
from azathoth.mutable_context import (
    CompactedGroup,
    CompactionAttemptOutcome,
    CompactorRevision,
    ContextCompaction,
    ContextCompactionAttempt,
)
from azathoth.mutable_context.contracts import CompactGroup
from azathoth.sensitivity import Sensitivity
from tests.api.test_invoke import promote
from tests.cli.test_agent_commands import database, said
from tests.mutable_context.test_compactor_contract import COMPACTOR_WORKFLOW_ID, fitting_workflow

__all__ = ["database"]

AT = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

RUN = UUID("c1760000-0000-4000-8000-000000000401")

COMPACTOR = CompactorRevision(workflow_id=COMPACTOR_WORKFLOW_ID, revision=1)

EVERYONE = CompactGroup(compartments=("everyone",))

JENNIFER = CompactGroup(compartments=("person:jennifer",), sensitivity=Sensitivity.RESTRICTED)

COMPACTION = ContextCompaction(slice="instance", position=1, since=0, through=5, started_at=AT)


@pytest.fixture
def named(
    database: Path,
) -> Path:
    """Name a fitting compactor, in production, in the command line's database."""

    with api.open(database) as instance:
        instance.workflows.import_document(fitting_workflow())
        instance.context.set_compactor(COMPACTOR_WORKFLOW_ID)

    promote(str(database), COMPACTOR_WORKFLOW_ID)

    return database


@pytest.mark.usefixtures("database")
def test_a_context_naming_no_compactor_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "context", "compact") == (1, "", "The context names no compactor.\n")


@pytest.mark.usefixtures("named")
def test_a_slice_written_to_since_its_last_compaction_is_said_to_need_none(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert said(capsys, "context", "compact") == (
        0,
        "Nothing was written to slice instance since it was last compacted.\n",
        "",
    )


def test_a_finished_compaction_says_what_each_groups_run_did() -> None:
    done = CompactedGroup(
        group=EVERYONE,
        compactor=COMPACTOR,
        run_id=RUN,
        invocation_id=None,
        sets=("style",),
        unsets=("draft",),
        kept=("tone",),
        reason="Folded the tone into the style.",
        at=AT,
    )
    idle = done.model_copy(update={"group": JENNIFER, "sets": (), "unsets": (), "kept": ()})
    idle = idle.model_copy(update={"reason": ""})
    passed = api.ContextCompactionPass(
        slice="instance",
        compaction=COMPACTION.model_copy(
            update={"groups": (done, idle), "finished_at": AT, "revision": 7}
        ),
        compacted=(done, idle),
        failed=(),
        stopped=None,
    )

    assert render_compaction(passed) == (
        "Compaction 1 of slice instance, through revision 5: finished at revision 7.\n"
        f"  everyone: set style, unset draft, kept tone  (run {RUN}): "
        "Folded the tone into the style.\n"
        f"  person:jennifer (restricted): nothing changed  (run {RUN})"
    )


def test_a_compaction_left_to_carry_on_says_why() -> None:
    failed = ContextCompactionAttempt(
        slice="instance",
        position=1,
        group=EVERYONE,
        compactor=COMPACTOR,
        attempt=2,
        outcome=CompactionAttemptOutcome.REFUSED,
        message="The budget per day would be crossed.",
        invocation_id=None,
        run_id=RUN,
        at=AT,
    )
    passed = api.ContextCompactionPass(
        slice="instance",
        compaction=COMPACTION,
        compacted=(),
        failed=(failed,),
        stopped=failed.message,
    )

    assert render_compaction(passed) == (
        "Compaction 1 of slice instance, through revision 5: not finished; run it again to "
        "carry it on.\n"
        "  everyone: refused, attempt 2: The budget per day would be crossed.\n"
        "Stopped: The budget per day would be crossed."
    )
