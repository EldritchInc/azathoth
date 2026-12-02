"""Rendering how a workflow's steps were answered, asked or replayed (ADR 0153)."""

from azathoth import api


def _dollars(amount: float) -> str:
    return f"${amount:.6f}"


def _share(part: int, whole: int) -> str:
    return f"{round(100 * part / whole)}%"


def _priced(amount: float, unpriced: int) -> str:
    """Return an amount, saying how many answers it leaves out for want of a cost."""

    return _dollars(amount) if unpriced == 0 else f"{_dollars(amount)} ({unpriced} unpriced)"


def _step(step: api.ReplayedStep) -> str:
    answered = step.asked + step.replayed
    replay = (
        "none"
        if step.replay_slots is None
        else f"{step.replay_slots} slots, scope {step.replay_scope}"
    )
    stability = (
        "no question asked twice"
        if step.compared == 0
        else f"{step.agreeing} of {step.compared} agree ({_share(step.agreeing, step.compared)})"
    )

    return "\n".join(
        (
            f"Step {step.step_id}",
            f"  Replay: {replay}",
            f"  Asked: {step.asked}",
            f"  Replayed: {step.replayed} ({_share(step.replayed, answered)})",
            f"  Spent: {_priced(step.spent_usd, step.unpriced_asked)}",
            f"  Saved: {_priced(step.saved_usd, step.unpriced_replayed)}",
            f"  Stability: {stability}",
        )
    )


def render_replay_report(
    report: api.ReplayReport,
) -> str:
    """Render how each step that asks a model was answered, after the workflow's totals."""

    header = "\n".join(
        (
            f"Workflow: {report.workflow_id}",
            f"Runs: {report.configured_runs} configured, {report.production_runs} production",
            f"Spent: {_dollars(report.spent_usd)}",
            f"Saved: {_dollars(report.saved_usd)}",
        )
    )

    if not report.steps:
        return f"{header}\n\nNo step asked a model."

    return "\n\n".join((header, *(_step(step) for step in report.steps)))


__all__ = ["render_replay_report"]
