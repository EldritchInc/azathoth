"""Tests that the command line shows the memory each step reads, and keeps it (ADR 0172).

`workflow show` lists, under a step that reads, each variable it fills and
what fills it, up to how many tokens, and `workflow export` keeps the reads
as they were imported, with each default a read took written out, so a
default changed later never changes what a document means. A step that
reads nothing shows and exports nothing of them. `run show` names, after
a step run's model, what each of its reads read.
"""

import json
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth import api
from azathoth.cli import main, render_workflow_run
from azathoth.revisions import json_digest
from azathoth.workflows import (
    ContextRead,
    LinksRead,
    MemoryReadKind,
    PageRead,
    RecallRead,
    RecordedRead,
    TopicRead,
    WorkflowRun,
    WorkflowStepRun,
    describe_read,
)
from tests.api.test_check import ANSWER_STEP_ID, STRATEGY_ID, WORKFLOW_ID, document
from tests.cli.test_rendering import successful_run
from tests.cli.test_workflow_run import configure_database

SUBJECT = UUID("8a000000-0000-4000-8000-000000000701")

READS: list[JsonValue] = [
    {"kind": "page", "variable": "about", "subject": str(SUBJECT), "max_tokens": 800},
    {"kind": "context", "variable": "held", "key": "tone", "max_tokens": 200},
    {"kind": "recall", "variable": "known", "asked_input": "question", "max_tokens": 400},
]


def reading() -> dict[str, JsonValue]:
    """Return a workflow whose one step reads a page, the context and a recall."""

    return document(
        {
            "id": str(ANSWER_STEP_ID),
            "specification": {
                "metadata": {
                    "id": str(STRATEGY_ID),
                    "name": "answer",
                    "description": "Answer the question.",
                    "version": "1.0.0",
                },
                "template": {
                    "text": "{about}\n{held}\n{known}\nQuestion: {question}",
                    "bindings": [{"variable_name": "question", "input_name": "question"}],
                },
                "model_selection": {"requirements": {}},
            },
            "inputs": [{"name": "question", "source": {"value": "Who is Eris?"}}],
            "outputs": [{"name": "answer", "path": []}],
            "reads": READS,
        }
    )


@pytest.fixture
def database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Path:
    """Point the command line at a database holding a workflow whose step reads memory."""

    configured = configure_database(monkeypatch, tmp_path)
    configured.touch()

    with api.open(configured) as instance:
        instance.workflows.import_document(reading())

    return configured


@pytest.mark.usefixtures("database")
def test_workflow_show_lists_what_each_variable_is_read_from(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(("workflow", "show", str(WORKFLOW_ID))) == 0

    assert (
        "Strategy: answer\n"
        "Reads: 3\n"
        f"  about: the page of subject {SUBJECT}, up to 800 tokens\n"
        "  held: the context's value of tone, up to 200 tokens\n"
        "  known: what the wiki recalls of input question, at most 10 subjects, "
        "up to 400 tokens\n"
    ) in capsys.readouterr().out


@pytest.mark.usefixtures("database")
def test_workflow_export_keeps_the_reads_with_the_defaults_they_took(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(("workflow", "export", str(WORKFLOW_ID))) == 0

    page, context, recall = READS

    assert isinstance(recall, dict)
    assert json.loads(capsys.readouterr().out)["steps"][0]["reads"] == [
        page,
        context,
        {**recall, "limit": 10},
    ]


def test_each_kind_of_read_is_described_in_a_line() -> None:
    assert describe_read(LinksRead(variable="near", subject=SUBJECT, hops=2, max_tokens=9)) == (
        f"near: the pages up to 2 links from subject {SUBJECT}, up to 9 tokens"
    )
    assert describe_read(LinksRead(variable="near", subject_input="customer", max_tokens=9)) == (
        "near: the pages up to 1 link from the subject of input customer, up to 9 tokens"
    )
    assert describe_read(TopicRead(variable="kin", subject=SUBJECT, depth=2, max_tokens=9)) == (
        f"kin: topic {SUBJECT}, 2 levels deep, up to 9 tokens"
    )
    assert describe_read(TopicRead(variable="kin", subject_input="topic", max_tokens=9)) == (
        "kin: the topic of input topic, 1 level deep, up to 9 tokens"
    )
    assert describe_read(RecallRead(variable="known", asked="Eris", limit=1, max_tokens=9)) == (
        "known: what the wiki recalls of 'Eris', at most 1 subject, up to 9 tokens"
    )
    assert describe_read(PageRead(variable="about", subject_input="customer", max_tokens=1)) == (
        "about: the page of the subject of input customer, up to 1 token"
    )
    assert describe_read(ContextRead(variable="held", max_tokens=9)) == (
        "held: every value of the context, up to 9 tokens"
    )


HELD = RecordedRead(
    variable="held",
    kind=MemoryReadKind.CONTEXT,
    target={"slice": "instance", "key": "tone"},
    revision=4,
    digest=json_digest('tone = "formal"'),
)


def reading_run() -> WorkflowRun:
    """Return a run whose one step read the context's tone."""

    run = successful_run()

    return run.model_copy(update={"steps": (run.steps[0].model_copy(update={"reads": (HELD,)}),)})


def test_run_show_names_what_each_read_read_after_the_model() -> None:
    assert (
        "Model: example/model\n"
        f"Read: held: the context's value of tone at revision 4, digest {HELD.digest[:12]}\n"
        "Prompt Tokens:"
    ) in render_workflow_run(reading_run())


def test_a_step_run_keeps_what_it_read() -> None:
    step = reading_run().steps[0]

    assert WorkflowStepRun.model_validate(step.model_dump(mode="json")) == step
    assert "Read:" not in render_workflow_run(successful_run())
