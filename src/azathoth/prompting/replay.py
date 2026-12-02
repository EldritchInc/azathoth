"""Replaying a model's recorded answers: a step's setting, and the key its answers share.

A step that replays answers from its own recorded runs, rather than calling
its model again, keeps a number of slots: the last answers recorded under
its key (ADR 0153). With n of them kept, it replays one at random with
probability n/(slots+1), and otherwise asks its model, so it always runs
fresh some of the time and its slots follow the model as it changes.

The key says what makes two calls the same call: the model, at its effort;
what it was asked, a prompt filled with its inputs or a decision's request,
content named by its digest; and how its answer is read. Scope `model`
stops there, so every workflow asking a model the same thing shares its
answers; scope `step` adds the step's definition, so a step keeps answers
of its own until it is changed.
"""

from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from azathoth.prompting.output_format import PromptOutputFormat
from azathoth.providers import DecisionRequest, Prompt
from azathoth.revisions.digest import json_digest

REPLAY_KEY_VERSION: Final = 1
"""The version of what a replay key holds, so a key never matches one made otherwise."""

MAXIMUM_REPLAY_SLOTS: Final = 999
"""The most answers a step keeps to replay."""


class ReplayScope(StrEnum):
    """Whose answers a step replays: its model's, asked the same, or its own."""

    MODEL = "model"
    STEP = "step"


class ReplaySettings(BaseModel):
    """How a step replays recorded answers: how many it keeps, and whose (ADR 0153).

    `slots` of 0 never replays, but still names the step's key, so answers
    it records are kept for when it does.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    slots: int = Field(ge=0, le=MAXIMUM_REPLAY_SLOTS)
    scope: ReplayScope = ReplayScope.MODEL

    def chance(
        self,
        kept: int,
    ) -> float:
        """Return how likely the step is to replay, with `kept` answers recorded under its key.

        With n of them counted, at most `slots`, it is n/(slots+1): never 1,
        so the step always runs fresh some of the time.
        """

        counted = min(max(kept, 0), self.slots)

        return counted / (self.slots + 1)


def replay_key(
    *,
    model: str,
    request: JsonValue,
    reading: JsonValue,
    step: str | None = None,
) -> str:
    """Return the digest that a call's recorded answers are kept and found under.

    `model` is the identifier of the model that answers, naming its effort;
    `request` what it was asked, as JSON; `reading` how its answer is read;
    and `step` the digest of the step's definition, for scope `step`.
    """

    return json_digest(
        {
            "version": REPLAY_KEY_VERSION,
            "model": model,
            "request": request,
            "reading": reading,
            "step": step,
        }
    )


def prompt_replay_key(
    *,
    model: str,
    prompt: Prompt,
    output_format: PromptOutputFormat,
    step: str | None = None,
) -> str:
    """Return the replay key of a filled prompt sent to a model, read in an output format.

    The prompt's content is named by its digest, so two prompts showing the
    same content have one key, and no content's bytes are read.
    """

    return replay_key(
        model=model,
        request={"prompt": prompt.model_dump(mode="json")},
        reading={"output_format": output_format.value},
        step=step,
    )


def decision_replay_key(
    *,
    model: str,
    request: DecisionRequest,
    step: str | None = None,
) -> str:
    """Return the replay key of a decision model's questions about one input."""

    return replay_key(
        model=model,
        request={"decision": request.model_dump(mode="json")},
        reading={"output_format": "decision"},
        step=step,
    )
