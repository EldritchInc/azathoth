"""Tests for the key a replayable tool's outputs are kept under (ADR 0177).

A tool call is known by the implementation's digest, the inputs it is
given and, for the wiki's tools, what it reads at: the wiki's revision,
the reader its run reads as, its caller and, for a trial tree, the tree. A
replayable tool's output names its key; any other tool names none.
"""

import asyncio
from typing import Any
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.context import Caller, Context, ContextEvent, running_step
from azathoth.prompting import PromptOutputFormat, prompt_replay_key
from azathoth.providers import Prompt
from azathoth.revisions import content_digest
from azathoth.strategies import ReplayableStrategy, StrategyMetadata
from azathoth.tools import (
    PythonToolExecutor,
    ToolImplementation,
    ToolStrategy,
    WikiToolExecutor,
    providing_wiki,
)
from azathoth.tools.dispatch import RuntimeToolExecutor
from azathoth.tools.replay import TOOL_REPLAY_KEY_VERSION, replay_reads, tool_replay_key
from azathoth.wiki import (
    InMemoryRunMemory,
    InMemoryWikiRepository,
    Submission,
    WikiAccess,
    WikiJudging,
)
from tests.wiki.test_wiki_access import ROOT_RUN, step
from tests.wiki.test_wiki_shapes import JUDGE, verdict
from tests.wiki.test_wiki_tools import implementation as wiki_implementation
from tests.wiki.test_wiki_tools import submission

TOOL = UUID("c1770000-0000-4000-8000-000000000101")

DIGEST = "a" * 64

OTHER_ROOT = UUID("c1770000-0000-4000-8000-000000000102")


def counting(
    **fields: Any,
) -> ToolImplementation:
    """Return a python implementation counting words, with the fields given."""

    return ToolImplementation.model_validate(
        {
            "id": "c1770000-0000-4000-8000-000000000103",
            "tool_id": str(TOOL),
            "tool_version": "1.0.0",
            "runtime": "python",
            "source": "def run(text):\n    return {'word_count': len(text.split())}\n",
            **fields,
        }
    )


def strategy(
    implementation: ToolImplementation,
) -> ToolStrategy:
    """Return a strategy running the implementation in process."""

    return ToolStrategy(
        metadata=StrategyMetadata(
            id=TOOL, name="word_count", description="Count words.", version="1.0.0"
        ),
        implementation=implementation,
        executor=RuntimeToolExecutor({"python": PythonToolExecutor()}),
    )


def bound(
    **inputs: JsonValue,
) -> Context:
    """Return a context binding each input to the step, as the runner binds them."""

    context = Context()

    for name, value in inputs.items():
        context = context.append(
            ContextEvent(
                event_type="workflow.input.bound",
                producer="workflow-runner",
                payload={"name": name, "value": value},
            )
        )

    return context


# The key


def test_a_tool_key_names_the_implementation_its_inputs_and_what_it_reads_at() -> None:
    key = tool_replay_key(implementation=DIGEST, inputs={"text": "one two"})

    assert key == tool_replay_key(implementation=DIGEST, inputs={"text": "one two"})
    assert key != tool_replay_key(implementation="b" * 64, inputs={"text": "one two"})
    assert key != tool_replay_key(implementation=DIGEST, inputs={"text": "one"})
    assert key != tool_replay_key(
        implementation=DIGEST, inputs={"text": "one two"}, reads={"wiki_revision": 1}
    )
    assert TOOL_REPLAY_KEY_VERSION == 1


def test_a_tool_key_never_matches_a_models() -> None:
    assert tool_replay_key(implementation=DIGEST, inputs={}) != prompt_replay_key(
        model=DIGEST, prompt=Prompt(text=""), output_format=PromptOutputFormat.TEXT
    )


# A tool's strategy


def test_a_replayable_tool_names_its_key_and_its_output_names_it_too() -> None:
    replayable = counting(side_effects=[], replayable=True)
    running = strategy(replayable)
    context = bound(text="one two three")

    key = running.replay_key(context)
    outcome = asyncio.run(running.run(context))

    assert isinstance(running, ReplayableStrategy)
    assert key == tool_replay_key(
        implementation=content_digest(replayable), inputs={"text": "one two three"}
    )
    assert outcome.output == {"word_count": 3}
    assert outcome.metrics is not None
    assert outcome.metrics.replay_key == key
    assert running.replay_key(bound(text="one two")) != key


def test_a_tool_that_is_not_replayable_names_no_key() -> None:
    running = strategy(counting(side_effects=[]))
    outcome = asyncio.run(running.run(bound(text="one two")))

    assert running.replay_key(bound(text="one two")) is None
    assert outcome.metrics is not None
    assert outcome.metrics.replay_key is None
    assert "replay_key" not in outcome.metrics.model_dump(mode="json")


def test_an_executor_whose_tools_read_nothing_kept_says_they_read_at_nothing() -> None:
    assert replay_reads(PythonToolExecutor(), counting()) is None
    assert RuntimeToolExecutor({"python": PythonToolExecutor()}).replay_reads(counting()) is None


# What a wiki tool reads at


@pytest.fixture
def wiki() -> InMemoryWikiRepository:
    """Return an empty wiki's store, in memory."""

    return InMemoryWikiRepository()


@pytest.fixture
def access(
    wiki: InMemoryWikiRepository,
) -> WikiAccess:
    """Return the wiki in memory."""

    return WikiAccess(wiki, InMemoryRunMemory())


def reads_at(
    access: WikiAccess,
    *,
    production: bool = True,
    caller: Caller | None = None,
    root: UUID = ROOT_RUN,
) -> JsonValue:
    """Return what a wiki recall reads at, run by a step of a tree."""

    lineage = (
        step(production=production, root=root)
        if caller is None
        else step(production=production, root=root, caller=caller)
    )

    with running_step(lineage), providing_wiki(access):
        return WikiToolExecutor().replay_reads(wiki_implementation("recall"))


def test_a_wiki_read_reads_at_the_wikis_revision_and_its_reader(
    access: WikiAccess,
) -> None:
    read = reads_at(access)

    assert isinstance(read, dict)
    assert read["wiki_revision"] == 0
    assert read["caller"] == "Eris Discordia"
    assert read["tree"] is None
    assert read["reader"] == access.reader(step(production=True)).model_dump(mode="json")


def test_a_changed_wiki_another_caller_or_another_tree_reads_at_another_place(
    access: WikiAccess,
    wiki: InMemoryWikiRepository,
) -> None:
    before = reads_at(access)
    trial = reads_at(access, production=False)

    assert trial != before
    assert isinstance(trial, dict)
    assert trial["tree"] == str(ROOT_RUN)
    assert reads_at(access, production=False, root=OTHER_ROOT) != trial
    assert reads_at(access, caller=Caller(principal="Mallory")) != before

    receipt = access.submit(Submission.model_validate(submission()), step=step(production=True))
    WikiJudging(wiki).record_verdict(receipt.submission_id, verdict(), judge=JUDGE)

    assert reads_at(access) != before


def test_a_wiki_read_outside_any_step_reads_at_nothing(
    access: WikiAccess,
) -> None:
    with providing_wiki(access):
        assert WikiToolExecutor().replay_reads(wiki_implementation("recall")) is None
