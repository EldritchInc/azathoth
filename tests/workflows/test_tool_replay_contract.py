"""Contract tests pinning what replay is before tool steps replay (ADR 0153).

Tool replay (ADR 0177) lets a tool step replay a replayable tool's recorded
outputs. These tests pinned that a tool step naming a replay setting was
refused, which ADR 0177 changed on purpose, and pin what a tool
implementation and a replay setting hold, what a
model's replay key is made of and the digests it gives, how answers are
indexed, which strategies name a key, and what a replay report says, so
that every change to them is a deliberate one. A tool's strategy names a
key since ADR 0177, on purpose: none unless its implementation is
replayable.
"""

import re
from collections.abc import Sequence

from azathoth.api.models import ReplayedStep, ReplayReport, WorkflowReplaySummary
from azathoth.persistence import Table
from azathoth.prompting import (
    REPLAY_KEY_VERSION,
    ContextDecisionStrategy,
    ContextPromptStrategy,
    PromptOutputFormat,
    PromptStrategy,
    ReplayScope,
    ReplaySettings,
    decision_replay_key,
    prompt_replay_key,
)
from azathoth.providers import DecisionRequest, PredicateQuestion, Prompt
from azathoth.strategies import ReplayOrigin
from azathoth.tools import ToolImplementation
from azathoth.tools.strategy import ToolStrategy
from azathoth.workflows import WorkflowSpecification
from azathoth.workflows.sql_replay_answer_repository import REPLAY_ANSWER_TABLES
from tests.api.test_runs import COUNT_STEP_ID, COUNT_WORKFLOW_ID, tool_step, workflow

IMPLEMENTATION_FIELDS = (
    "id",
    "tool_id",
    "tool_version",
    "version",
    "runtime",
    "entrypoint",
    "source",
    "command",
    "timeout_seconds",
    "environment",
    "content_inputs",
    "extraction_output",
    "extraction_source",
    "mcp",
    "side_effects",
    "data_labels",
    "replayable",
)
"""What a tool implementation holds: whether it is replayable since ADR 0177, on purpose."""

SETTINGS_FIELDS = ("slots", "scope")
"""What a step's replay setting holds."""

SCOPES = ("model", "step")
"""Whose answers a step replays."""

REPLAY_COLUMNS = {
    "replay_answers": (
        "sequence",
        "replay_key",
        "step_digest",
        "run_id",
        "step_id",
        "source",
        "sensitivity_rank",
        "payload",
    ),
    "replay_evicted_runs": ("run_id",),
}
"""The columns replayed answers are indexed in."""

PROMPT_KEY = "918209cfb85c0276ec878f7f658f4bdc04e2082c8ba118abc3863bd120ff147f"
"""The replay key of `PROMPT` asked of `MODEL` as text."""

DECISION_KEY = "c0d11b80b8769732bdeeca7d8fd98955f80dc5af000fa32e7d14f264080b338b"
"""The replay key of `DECISION` asked of `MODEL`."""

MODEL = "provider-a/example/alpha"

PROMPT = Prompt(text="Is the sky blue?")

DECISION = DecisionRequest(
    text="The sky is blue.",
    questions=(PredicateQuestion(name="blue", instructions="Whether the sky is blue."),),
)

STEP_FIELDS = (
    "step_id",
    "kind",
    "replay_slots",
    "replay_scope",
    "asked",
    "replayed",
    "spent_usd",
    "unpriced_asked",
    "saved_usd",
    "unpriced_replayed",
    "compared",
    "agreeing",
    "saved_seconds",
)
"""What a replay report says of each step: its kind and the time saved since ADR 0177."""


def columns(
    tables: Sequence[Table],
) -> dict[str, tuple[str, ...]]:
    """Return each table's columns, in the order its statement declares them."""

    declared: dict[str, tuple[str, ...]] = {}

    for table in tables:
        statement = next(statement for statement in table.statements if "CREATE TABLE" in statement)
        body = statement.split("(", 1)[1].rsplit(")", 1)[0]
        declared[table.name] = tuple(
            match.group(1)
            for line in body.splitlines()
            if (match := re.match(r"\s*([a-z_]+)\s+(\{|[A-Z])", line)) is not None
            and match.group(1) != "UNIQUE"
        )

    return declared


def test_a_tool_step_names_a_replay_setting_since_tool_replay() -> None:
    step = tool_step(COUNT_STEP_ID, "word_count")
    step["replay"] = {"slots": 3}

    (declared,) = WorkflowSpecification.model_validate(workflow(COUNT_WORKFLOW_ID, step)).steps

    assert declared.replay == ReplaySettings(slots=3)


def test_an_implementation_and_a_replay_setting_hold_what_they_hold_today() -> None:
    assert tuple(ToolImplementation.model_fields) == IMPLEMENTATION_FIELDS
    assert tuple(ReplaySettings.model_fields) == SETTINGS_FIELDS
    assert tuple(scope.value for scope in ReplayScope) == SCOPES
    assert tuple(ReplayOrigin.model_fields) == ("run_id", "step_id")


def test_a_models_key_is_made_as_it_is_today() -> None:
    assert REPLAY_KEY_VERSION == 1
    assert (
        prompt_replay_key(model=MODEL, prompt=PROMPT, output_format=PromptOutputFormat.TEXT)
        == PROMPT_KEY
    )
    assert decision_replay_key(model=MODEL, request=DECISION) == DECISION_KEY


def test_answers_are_indexed_where_they_are_today() -> None:
    assert columns(REPLAY_ANSWER_TABLES) == REPLAY_COLUMNS


def test_a_strategy_that_asks_a_model_or_runs_a_tool_names_a_key() -> None:
    for names in (PromptStrategy, ContextPromptStrategy, ContextDecisionStrategy, ToolStrategy):
        assert hasattr(names, "replay_key"), names


def test_a_replay_report_says_what_it_says_today() -> None:
    assert tuple(ReplayedStep.model_fields) == STEP_FIELDS
    assert "steps" in ReplayReport.model_fields
    assert {"asked", "replayed", "steps"} <= set(WorkflowReplaySummary.model_fields)
