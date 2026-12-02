"""Tests that `workflow run --replay` says how a configured run replays (ADR 0153).

`slots` replays as each step says, `latest` gives every step that asks a
model the latest answer found, whatever its slots, and `off` asks every
model and still records what it answers. `workflow invoke` takes none.
"""

from pathlib import Path
from uuid import UUID

import pytest

import azathoth.cli.application as cli_application
from azathoth.cli import main, run_workflow
from azathoth.cli.output_format import WorkflowOutputFormat
from azathoth.prompting import ReplaySettings
from azathoth.runtime import AzathothRuntime
from azathoth.sensitivity import Sensitivity
from azathoth.strategies import ReplayOrigin
from azathoth.workflows import SQLiteWorkflowRunRepository, WorkflowCatalog, WorkflowRun
from azathoth.workflows.replaying import ReplayMode
from tests.cli import test_workflow_run as cli_run


def replaying_runtime(slots: int) -> AzathothRuntime:
    """Return the CLI test runtime, its one prompt step replaying with the slots given."""

    runtime = cli_run.create_runtime()
    workflow = cli_run.create_workflow()
    (step,) = workflow.steps
    replaying = workflow.model_copy(
        update={"steps": (step.model_copy(update={"replay": ReplaySettings(slots=slots)}),)}
    )

    return AzathothRuntime(
        workflows=WorkflowCatalog(specifications=(replaying,)),
        models=runtime.models,
        portfolio=runtime.portfolio,
        language_models=runtime.language_models,
    )


def kept(database: Path) -> list[WorkflowRun]:
    """Return the runs kept, oldest first."""

    return sorted(
        SQLiteWorkflowRunRepository(database).runs_for_workflow(cli_run.WORKFLOW_ID),
        key=lambda run: run.started_at,
    )


def origin(run: WorkflowRun) -> ReplayOrigin | None:
    """Return where the run's one step's answer was replayed from, if it was."""

    execution = run.steps[0].execution

    assert execution is not None
    assert execution.metrics is not None

    return execution.metrics.replayed_from


def test_a_run_replays_the_latest_answer_or_none_as_it_is_told(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    database = cli_run.configure_runtime(monkeypatch, tmp_path, replaying_runtime(0))

    for replay in (ReplayMode.SLOTS, ReplayMode.LATEST, ReplayMode.OFF, ReplayMode.LATEST):
        assert (
            run_workflow(cli_run.WORKFLOW_ID, output=WorkflowOutputFormat.RESULT, replay=replay)
            == 0
        )

    asked, latest, fresh, again = kept(database)

    assert origin(asked) is None
    assert origin(latest) == ReplayOrigin(run_id=asked.id, step_id=cli_run.STEP_ID)
    assert origin(fresh) is None
    assert origin(again) == ReplayOrigin(run_id=fresh.id, step_id=cli_run.STEP_ID)


def test_a_run_with_nothing_recorded_asks_even_for_the_latest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    database = cli_run.configure_runtime(monkeypatch, tmp_path, replaying_runtime(9))

    assert (
        run_workflow(
            cli_run.WORKFLOW_ID, output=WorkflowOutputFormat.RESULT, replay=ReplayMode.LATEST
        )
        == 0
    )

    (run,) = kept(database)

    assert origin(run) is None


def test_a_run_given_no_replay_replays_as_its_steps_say(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    database = cli_run.configure_runtime(monkeypatch, tmp_path, replaying_runtime(0))

    assert run_workflow(cli_run.WORKFLOW_ID, output=WorkflowOutputFormat.RESULT) == 0
    assert run_workflow(cli_run.WORKFLOW_ID, output=WorkflowOutputFormat.RESULT) == 0

    assert [origin(run) for run in kept(database)] == [None, None]


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ((), ReplayMode.SLOTS),
        (("--replay", "latest"), ReplayMode.LATEST),
        (("--replay", "off"), ReplayMode.OFF),
    ],
)
def test_the_command_passes_how_the_run_replays(
    monkeypatch: pytest.MonkeyPatch,
    given: tuple[str, ...],
    expected: ReplayMode,
) -> None:
    told: list[ReplayMode] = []

    def fake_run_workflow(
        workflow_id: UUID,
        *,
        workflow_input: object,
        output: WorkflowOutputFormat,
        sensitivity: Sensitivity | None = None,
        replay: ReplayMode = ReplayMode.SLOTS,
    ) -> int:
        del workflow_id, workflow_input, output, sensitivity
        told.append(replay)

        return 0

    monkeypatch.setattr(cli_application, "run_workflow", fake_run_workflow)

    assert main(("workflow", "run", str(cli_run.WORKFLOW_ID), *given)) == 0
    assert told == [expected]


def test_a_replay_mode_the_command_does_not_know_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exited:
        main(("workflow", "run", str(cli_run.WORKFLOW_ID), "--replay", "always"))

    assert exited.value.code == 2
    assert "invalid choice: 'always'" in capsys.readouterr().err


def test_an_invocation_takes_no_replay(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exited:
        main(("workflow", "invoke", str(cli_run.WORKFLOW_ID), "--input", "1", "--replay", "off"))

    assert exited.value.code == 2
    assert "unrecognized arguments: --replay off" in capsys.readouterr().err


# The report of how a workflow's steps were answered


def test_the_report_says_how_each_step_was_answered(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    #
    # The runtime here is given its workflow rather than importing it, so no
    # revision says how its step replays.
    #
    cli_run.configure_runtime(monkeypatch, tmp_path, replaying_runtime(0))

    for replay in (ReplayMode.SLOTS, ReplayMode.LATEST, ReplayMode.LATEST, ReplayMode.OFF):
        run_workflow(cli_run.WORKFLOW_ID, output=WorkflowOutputFormat.RESULT, replay=replay)

    capsys.readouterr()

    assert main(("workflow", "replays", str(cli_run.WORKFLOW_ID))) == 0

    captured = capsys.readouterr()

    assert captured.err == ""
    assert captured.out == (
        f"Workflow: {cli_run.WORKFLOW_ID}\n"
        "Runs: 4 configured, 0 production\n"
        "Spent: $0.000000\n"
        "Saved: $0.000000\n"
        "\n"
        f"Step {cli_run.STEP_ID}\n"
        "  Replay: none\n"
        "  Asked: 2\n"
        "  Replayed: 2 (50%)\n"
        "  Spent: $0.000000\n"
        "  Saved: $0.000000\n"
        "  Stability: 2 of 2 agree (100%)\n"
    )


def test_without_a_workflow_it_says_what_replay_did_in_each(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cli_run.configure_runtime(monkeypatch, tmp_path, replaying_runtime(0))

    for replay in (ReplayMode.SLOTS, ReplayMode.LATEST, ReplayMode.LATEST, ReplayMode.OFF):
        run_workflow(cli_run.WORKFLOW_ID, output=WorkflowOutputFormat.RESULT, replay=replay)

    capsys.readouterr()

    assert main(("workflow", "replays")) == 0

    captured = capsys.readouterr()
    header, workflow = captured.out.rstrip("\n").split("\n\n")

    assert captured.err == ""
    assert header == "Workflows: 1\nSpent: $0.000000\nSaved: $0.000000"
    assert workflow.startswith(f"Workflow {cli_run.WORKFLOW_ID} (")
    assert workflow.split("\n")[1:] == [
        "  Runs: 4 configured, 0 production",
        "  Steps that asked a model: 1",
        "  Asked: 2",
        "  Replayed: 2 (50%)",
        "  Spent: $0.000000",
        "  Saved: $0.000000",
    ]


def test_the_report_of_an_unknown_workflow_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cli_run.configure_runtime(monkeypatch, tmp_path, replaying_runtime(0))

    assert main(("workflow", "replays", str(cli_run.UNKNOWN_WORKFLOW_ID))) == 1
    assert capsys.readouterr().err == f"Workflow {cli_run.UNKNOWN_WORKFLOW_ID} is not configured.\n"
