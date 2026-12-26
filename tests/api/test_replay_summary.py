"""Contract tests for the summary of what replay did across an instance's workflows (ADR 0155).

`runs.replay_summary` reads every kept run once and sums, for each workflow
with a configured or production run, what `runs.replays` reports of it: its
runs, the steps that asked a model, the answers asked and replayed, and
what they spent and saved. Benchmarks' and experiments' runs are not read.
"""

from uuid import UUID

import pytest

from azathoth import api
from azathoth.api.models import RunSource
from azathoth.api.running import replay_totals
from tests.api.test_check import WORKFLOW_ID, answer_step, document
from tests.api.test_replay_report import report, specification
from tests.api.test_restricted_runs import authorized, served
from tests.api.test_runs import COUNT_WORKFLOW_ID, stock
from tests.workflows.test_replaying import NEVER, Asking, Replays, candidate
from tests.workflows.test_replaying import WORKFLOW_ID as ASKING_WORKFLOW_ID

__all__ = ["authorized", "served"]


def test_an_instance_with_no_runs_has_nothing_to_sum(
    authorized: api.Azathoth,
) -> None:
    assert authorized.runs.replay_summary() == api.ReplaySummary(
        workflows=(), spent_usd=0.0, saved_usd=0.0
    )


def test_each_workflow_with_runs_is_summed_as_its_own_report_says(
    authorized: api.Azathoth,
) -> None:
    step = answer_step()
    step["replay"] = {"slots": 0}
    authorized.workflows.import_document(document(step))
    stock(authorized)

    authorized.runs.run(WORKFLOW_ID)
    authorized.runs.run(WORKFLOW_ID, replay=api.ReplayMode.LATEST)
    authorized.runs.run(WORKFLOW_ID, replay=api.ReplayMode.LATEST)
    authorized.runs.run(COUNT_WORKFLOW_ID, input=api.RunInput(payload="one two"))

    summary = authorized.runs.replay_summary()
    asking, counting = summary.workflows
    report = authorized.runs.replays(WORKFLOW_ID)

    assert asking == api.WorkflowReplaySummary(
        workflow_id=WORKFLOW_ID,
        name=authorized.workflows.get(WORKFLOW_ID).name,
        configured_runs=3,
        production_runs=0,
        steps=1,
        asked=1,
        replayed=2,
        spent_usd=report.spent_usd,
        unpriced_asked=report.steps[0].unpriced_asked,
        saved_usd=report.saved_usd,
        unpriced_replayed=report.steps[0].unpriced_replayed,
        saved_seconds=report.saved_seconds,
    )
    assert (counting.workflow_id, counting.configured_runs, counting.steps) == (
        COUNT_WORKFLOW_ID,
        1,
        0,
    )
    assert (counting.asked, counting.replayed) == (0, 0)
    assert summary.spent_usd == asking.spent_usd + counting.spent_usd
    assert summary.saved_usd == asking.saved_usd + counting.saved_usd


def test_a_workflow_configured_but_never_run_is_left_out(
    authorized: api.Azathoth,
) -> None:
    authorized.workflows.import_document(document(answer_step()))

    assert authorized.runs.replay_summary().workflows == ()


def test_totals_sum_what_a_workflows_report_read() -> None:
    replays = Replays()
    runs = [replays.run(candidate(Asking()), draw=NEVER)]
    runs += [replays.run(candidate(Asking())) for _ in range(2)]
    runs.append(replays.run(candidate(Asking()), draw=NEVER))
    sources: dict[UUID, RunSource] = {runs[0].id: "production", runs[3].id: "benchmark"}
    read = report(replays, runs, sources=sources, latest=specification())

    totals = replay_totals(read, name="asking")

    assert totals == api.WorkflowReplaySummary(
        workflow_id=ASKING_WORKFLOW_ID,
        name="asking",
        configured_runs=2,
        production_runs=1,
        steps=1,
        asked=1,
        replayed=2,
        spent_usd=read.spent_usd,
        unpriced_asked=0,
        saved_usd=read.saved_usd,
        unpriced_replayed=0,
        saved_seconds=read.saved_seconds,
    )


def test_a_closed_instance_sums_nothing(
    location: str,
) -> None:
    opened = api.open(location)
    opened.close()

    with pytest.raises(api.InstanceClosedError):
        opened.runs.replay_summary()
