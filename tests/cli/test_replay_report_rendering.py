"""Tests for rendering how a workflow's steps were answered (ADR 0153)."""

from uuid import UUID

from azathoth import api
from azathoth.cli.rendering.replays import render_replay_report, render_replay_summary

WORKFLOW_ID = UUID("a1530000-0000-4000-8000-0000000000a1")

STEP_ID = UUID("a1530000-0000-4000-8000-0000000000a2")


def step(**changes: object) -> api.ReplayedStep:
    """Return a step asked 14 times and replayed 38, changed as given."""

    fields: dict[str, object] = {
        "step_id": STEP_ID,
        "replay_slots": 9,
        "replay_scope": "model",
        "asked": 14,
        "replayed": 38,
        "spent_usd": 0.0042,
        "unpriced_asked": 0,
        "saved_usd": 0.0189,
        "unpriced_replayed": 2,
        "compared": 12,
        "agreeing": 11,
        **changes,
    }

    return api.ReplayedStep.model_validate(fields)


def report(*steps: api.ReplayedStep) -> api.ReplayReport:
    """Return a report of the steps given."""

    return api.ReplayReport(
        workflow_id=WORKFLOW_ID,
        configured_runs=12,
        production_runs=40,
        steps=steps,
        spent_usd=sum(each.spent_usd for each in steps),
        saved_usd=sum(each.saved_usd for each in steps),
    )


def test_a_report_shows_its_totals_then_each_step() -> None:
    assert render_replay_report(report(step())) == (
        f"Workflow: {WORKFLOW_ID}\n"
        "Runs: 12 configured, 40 production\n"
        "Spent: $0.004200\n"
        "Saved: $0.018900\n"
        "\n"
        f"Step {STEP_ID}\n"
        "  Replay: 9 slots, scope model\n"
        "  Asked: 14\n"
        "  Replayed: 38 (73%)\n"
        "  Spent: $0.004200\n"
        "  Saved: $0.018900 (2 unpriced)\n"
        "  Stability: 11 of 12 agree (92%)"
    )


def test_a_step_that_does_not_replay_and_was_never_asked_twice_says_so() -> None:
    rendered = render_replay_report(
        report(step(replay_slots=None, replay_scope=None, replayed=0, compared=0, agreeing=0))
    )

    assert "  Replay: none\n" in rendered
    assert "  Replayed: 0 (0%)\n" in rendered
    assert rendered.endswith("  Stability: no question asked twice")


def test_a_report_with_no_step_that_asked_a_model_says_so() -> None:
    assert render_replay_report(report()).endswith("\n\nNo step asked a model.")


def summary(*workflows: api.WorkflowReplaySummary) -> api.ReplaySummary:
    """Return a summary of the workflows given."""

    return api.ReplaySummary(
        workflows=workflows,
        spent_usd=sum(each.spent_usd for each in workflows),
        saved_usd=sum(each.saved_usd for each in workflows),
    )


def workflow(**changes: object) -> api.WorkflowReplaySummary:
    """Return a workflow whose one step was asked 14 times and replayed 38, changed as given."""

    fields: dict[str, object] = {
        "workflow_id": WORKFLOW_ID,
        "name": "label tickets",
        "configured_runs": 12,
        "production_runs": 40,
        "steps": 1,
        "asked": 14,
        "replayed": 38,
        "spent_usd": 0.0042,
        "unpriced_asked": 0,
        "saved_usd": 0.0189,
        "unpriced_replayed": 2,
        **changes,
    }

    return api.WorkflowReplaySummary.model_validate(fields)


def test_a_summary_shows_its_totals_then_each_workflow() -> None:
    other = UUID("a1530000-0000-4000-8000-0000000000a3")
    counting = workflow(
        workflow_id=other,
        name="count words",
        configured_runs=3,
        production_runs=0,
        steps=0,
        asked=0,
        replayed=0,
        spent_usd=0.0,
        saved_usd=0.0,
        unpriced_replayed=0,
    )

    assert render_replay_summary(summary(workflow(), counting)) == (
        "Workflows: 2\n"
        "Spent: $0.004200\n"
        "Saved: $0.018900\n"
        "\n"
        f"Workflow {WORKFLOW_ID} (label tickets)\n"
        "  Runs: 12 configured, 40 production\n"
        "  Steps that asked a model: 1\n"
        "  Asked: 14\n"
        "  Replayed: 38 (73%)\n"
        "  Spent: $0.004200\n"
        "  Saved: $0.018900 (2 unpriced)\n"
        "\n"
        f"Workflow {other} (count words)\n"
        "  Runs: 3 configured, 0 production\n"
        "  Steps that asked a model: 0\n"
        "  Asked: 0\n"
        "  Replayed: 0\n"
        "  Spent: $0.000000\n"
        "  Saved: $0.000000"
    )


def test_a_summary_of_no_workflow_says_none_has_runs() -> None:
    assert render_replay_summary(summary()) == (
        "Workflows: 0\n"
        "Spent: $0.000000\n"
        "Saved: $0.000000\n"
        "\n"
        "No workflow has a configured or production run."
    )


def test_an_asked_answer_of_unknown_cost_is_counted_apart() -> None:
    rendered = render_replay_summary(summary(workflow(unpriced_asked=3)))

    assert "  Spent: $0.004200 (3 unpriced)\n" in rendered
