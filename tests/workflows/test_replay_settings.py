"""Tests for a step's replay setting, and the key its model's answers are kept under (ADR 0153).

A step replays with probability n/(slots+1) from n recorded answers, never
always. Only a step that asks a model replays, and a step that does not
replay serializes as steps always did. The key names the model at its
effort, what it was asked, content by its digest, and how its answer is
read; scope `step` adds the step's definition, but not how it replays.
"""

import re

import pytest
from pydantic import ValidationError

from azathoth.inputs import ContentRef, content_bytes_digest
from azathoth.prompting import (
    MAXIMUM_REPLAY_SLOTS,
    REPLAY_KEY_VERSION,
    PromptOutputFormat,
    PromptSpecification,
    ReplayScope,
    ReplaySettings,
    decision_replay_key,
    prompt_replay_key,
    replay_key,
)
from azathoth.providers import (
    ContentPart,
    DecisionRequest,
    PredicateQuestion,
    Prompt,
    TextPart,
)
from azathoth.revisions.digest import CONTENT_DIGEST_PATTERN, json_digest
from azathoth.workflows import WorkflowSpecification, WorkflowStepSpecification
from tests.workflows.test_promotion import TOOL_STEP_ID, create_workflow

PDF = b"%PDF-1.7\n%%EOF\n"

CLAIM = ContentRef(digest=content_bytes_digest(PDF), media_type="application/pdf", size_bytes=15)

MODEL = "openrouter/example/thinker"


def prompt_step(workflow: WorkflowSpecification) -> WorkflowStepSpecification:
    (step,) = (each for each in workflow.steps if each.id != TOOL_STEP_ID)

    return step


# The setting


def test_a_setting_keeps_slots_of_its_models_answers_by_default() -> None:
    settings = ReplaySettings(slots=9)

    assert settings.scope is ReplayScope.MODEL
    assert settings.model_dump(mode="json") == {"slots": 9, "scope": "model"}


@pytest.mark.parametrize("slots", [-1, MAXIMUM_REPLAY_SLOTS + 1])
def test_a_setting_keeps_no_fewer_than_none_and_no_more_than_the_most(
    slots: int,
) -> None:
    with pytest.raises(ValidationError):
        ReplaySettings(slots=slots)


def test_a_setting_names_nothing_else() -> None:
    with pytest.raises(ValidationError):
        ReplaySettings.model_validate({"slots": 3, "probability": 0.5})


@pytest.mark.parametrize(
    ("slots", "kept", "chance"),
    [
        (9, 0, 0.0),
        (9, 1, 0.1),
        (9, 5, 0.5),
        (9, 9, 0.9),
        (9, 40, 0.9),
        (1, 1, 0.5),
        (0, 12, 0.0),
        (999, 999, 0.999),
    ],
)
def test_a_step_replays_with_probability_n_over_slots_plus_one(
    slots: int,
    kept: int,
    chance: float,
) -> None:
    assert ReplaySettings(slots=slots).chance(kept) == pytest.approx(chance)
    assert ReplaySettings(slots=slots).chance(kept) < 1.0


# A step's setting


def test_a_step_that_asks_a_model_replays_and_says_so() -> None:
    workflow = create_workflow()
    step = prompt_step(workflow).model_copy(
        update={"replay": ReplaySettings(slots=5, scope=ReplayScope.STEP)}
    )

    assert step.model_dump(mode="json")["replay"] == {"slots": 5, "scope": "step"}
    assert WorkflowStepSpecification.model_validate(step.model_dump(mode="json")) == step


def test_a_step_that_does_not_replay_serializes_as_steps_always_did() -> None:
    for step in create_workflow().steps:
        assert "replay" not in step.model_dump(mode="json")


def test_a_tool_step_never_replays() -> None:
    (tool,) = (step for step in create_workflow().steps if step.id == TOOL_STEP_ID)

    with pytest.raises(ValidationError, match="only a step that asks a model replays"):
        WorkflowStepSpecification.model_validate(
            {**tool.model_dump(mode="json"), "replay": {"slots": 3}}
        )


def test_a_steps_definition_leaves_out_how_it_replays() -> None:
    step = prompt_step(create_workflow())
    replaying = step.model_copy(update={"replay": ReplaySettings(slots=3)})
    more = step.model_copy(update={"replay": ReplaySettings(slots=30)})
    specification = step.specification

    assert isinstance(specification, PromptSpecification)

    changed = step.model_copy(
        update={
            "specification": specification.model_copy(
                update={"output_format": PromptOutputFormat.JSON}
            )
        }
    )

    assert step.definition_digest == replaying.definition_digest == more.definition_digest
    assert changed.definition_digest != step.definition_digest


# The key


def key(
    prompt: Prompt,
    *,
    model: str = MODEL,
    output_format: PromptOutputFormat = PromptOutputFormat.TEXT,
    step: str | None = None,
) -> str:
    return prompt_replay_key(model=model, prompt=prompt, output_format=output_format, step=step)


def test_one_call_has_one_key() -> None:
    first = key(Prompt(text="Is Earth round? Answer yes or no."))
    again = key(Prompt(text="Is Earth round? Answer yes or no."))

    assert first == again
    assert re.fullmatch(CONTENT_DIGEST_PATTERN, first)


def test_what_is_asked_who_answers_and_how_it_is_read_each_make_a_call_another() -> None:
    asked = Prompt(text="Is Earth round? Answer yes or no.")
    keys = {
        key(asked),
        key(Prompt(text="Is Mars round? Answer yes or no.")),
        key(asked, model=f"{MODEL}@low"),
        key(asked, model=f"{MODEL}@high"),
        key(asked, model="openrouter/example/plain"),
        key(asked, output_format=PromptOutputFormat.JSON),
        key(asked, step="a" * 64),
        key(asked, step="b" * 64),
    }

    assert len(keys) == 8


def test_content_is_keyed_by_its_digest() -> None:
    showing = Prompt(parts=(TextPart(text="Is this a claim form?\n"), ContentPart(content=CLAIM)))
    again = Prompt(
        parts=(
            TextPart(text="Is this a claim form?\n"),
            ContentPart(content=CLAIM.model_copy()),
        )
    )
    other = Prompt(
        parts=(
            TextPart(text="Is this a claim form?\n"),
            ContentPart(content=CLAIM.model_copy(update={"digest": "0" * 64})),
        )
    )

    assert key(showing) == key(again)
    assert key(showing) != key(other)


def test_a_decision_is_keyed_apart_from_a_prompt_of_the_same_words() -> None:
    request = DecisionRequest(
        text="Earth is round.",
        questions=(PredicateQuestion(name="true", instructions="Is it true?"),),
    )

    assert decision_replay_key(model=MODEL, request=request) == decision_replay_key(
        model=MODEL, request=request
    )
    assert decision_replay_key(model=MODEL, request=request) != key(Prompt(text="Earth is round."))
    assert decision_replay_key(model=MODEL, request=request, step="a" * 64) != (
        decision_replay_key(model=MODEL, request=request)
    )


def test_a_key_is_the_digest_of_its_version_model_request_reading_and_step() -> None:
    assert replay_key(model=MODEL, request="x", reading="y") == json_digest(
        {
            "version": REPLAY_KEY_VERSION,
            "model": MODEL,
            "request": "x",
            "reading": "y",
            "step": None,
        }
    )
    assert REPLAY_KEY_VERSION == 1
