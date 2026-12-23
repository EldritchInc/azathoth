"""Tests that a run the service API starts reads the instance's own memory (ADR 0172).

A step that reads the mutable context is shown what the instance holds,
wherever Azathoth's environment points, and only what its run may see. The
run's step detail records what each read read, by its text's digest.
"""

from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import LanguageModelRegistry, ModelResponse, Prompt
from azathoth.revisions import json_digest
from tests.api.test_check import ALPHA, STRATEGY_ID, StaticDirectory, identifier
from tests.cli.test_workflow_run import configure_database

WORKFLOW_ID = UUID("8a000000-0000-4000-8000-000000000901")

STEP_ID = UUID("8a000000-0000-4000-8000-000000000902")


class EchoingAlpha:
    """Answer as Alpha with the prompt's first words, and keep every prompt."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Return the prompt's first four words."""

        self.prompts.append(prompt.text)

        return ModelResponse(
            text=" ".join(prompt.text.split()[:4]),
            provider=ALPHA.provider,
            model=ALPHA.model,
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            latency_ms=0,
            estimated_cost_usd=0.0,
        )


@pytest.fixture
def echo() -> EchoingAlpha:
    return EchoingAlpha()


@pytest.fixture
def instance(
    location: str,
    echo: EchoingAlpha,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[api.Azathoth]:
    """Return an instance serving an echoing Alpha, its environment pointing elsewhere."""

    configure_database(monkeypatch, tmp_path / "elsewhere")

    with api.Azathoth(
        open_repositories(location),
        directories=(StaticDirectory((ALPHA,)),),
        language_models=LanguageModelRegistry({identifier(ALPHA): echo}),
        author="Eris Discordia <eris@example.com>",
    ) as opened:
        opened.portfolio.add(identifier(ALPHA))
        yield opened


def reading() -> dict[str, JsonValue]:
    """Return a workflow whose one step reads the context's tone before the request."""

    return {
        "metadata": {
            "id": str(WORKFLOW_ID),
            "name": "reading",
            "description": "Answer in the tone the context holds.",
            "version": "1.0.0",
        },
        "steps": [
            {
                "id": str(STEP_ID),
                "specification": {
                    "metadata": {
                        "id": str(STRATEGY_ID),
                        "name": "answer",
                        "description": "Answer the request.",
                        "version": "1.0.0",
                    },
                    "template": {
                        "text": "{held} | {request}",
                        "bindings": [
                            {
                                "variable_name": "request",
                                "event_type": "workflow.input.received",
                                "field_name": "input",
                            }
                        ],
                    },
                    "model_selection": {"requirements": {}},
                },
                "outputs": [{"name": "answer", "path": []}],
                "reads": [
                    {"kind": "context", "variable": "held", "key": "tone", "max_tokens": 100}
                ],
            }
        ],
        "result": {"name": "answer"},
    }


def test_a_run_reads_the_instances_own_context(
    instance: api.Azathoth,
    echo: EchoingAlpha,
) -> None:
    instance.context.set("tone", "formal")
    instance.workflows.import_document(reading())

    result = instance.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"))

    assert echo.prompts == ['tone = "formal" | claim 412']
    assert result.result == 'tone = "formal" |'


def test_a_run_is_not_shown_a_value_filed_where_it_may_not_read(
    instance: api.Azathoth,
    echo: EchoingAlpha,
) -> None:
    instance.context.set("tone", "formal", compartments=("team:a",))
    instance.workflows.import_document(reading())

    instance.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"))

    assert echo.prompts == ["tone: no value | claim 412"]


def test_a_runs_step_detail_records_what_each_read_read(
    instance: api.Azathoth,
) -> None:
    instance.context.set("tone", "formal")
    instance.workflows.import_document(reading())

    result = instance.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"))
    (step,) = instance.runs.get(result.run_id).steps
    (read,) = step.reads

    assert (read.variable, read.kind.value, read.target) == (
        "held",
        "context",
        {"slice": "instance", "key": "tone", "over": f"run:{result.run_id}"},
    )
    assert read.digest == json_digest('tone = "formal"')
    assert read.revision == 1
