"""Contract tests pinning what a run that acts for no agent reads, writes and records today.

Agents (ADR 0174) add an agent a run may act for, carried in its lineage,
and an agent's slice of the mutable context beside the instance's. These
tests pin what a run that acts for none carries, how a step that reads the
context is kept, what the context tools take and which slice they read
and write, and what the service API says of a run, so that every change
to them is a deliberate one.
"""

from typing import Any
from uuid import UUID

from azathoth.api.models import RunLineage as ApiRunLineage
from azathoth.api.models import RunStarted, RunSummary
from azathoth.context import Caller, LineageRun, LineageStep, StepLineage, WorkflowLineage
from azathoth.mutable_context import CONTEXT_INSTANCE_SLICE, run_slice
from azathoth.mutable_context.memory import MemoryAccess
from azathoth.prompting import (
    ContextPromptStrategySpec,
    FixedModelSelection,
    PromptTemplate,
)
from azathoth.revisions.digest import json_digest
from azathoth.standard import standard_tool_documents
from azathoth.strategies import StrategyMetadata
from azathoth.workflows import ContextRead, WorkflowStepSpecification
from tests.tools.test_context_tools import execute, memory
from tests.wiki.test_wiki_access import ROOT_RUN

__all__ = ["memory"]

WORKFLOW = UUID("8b000000-0000-4000-8000-000000000001")

RUN = UUID("8b000000-0000-4000-8000-000000000002")

STEP = UUID("8b000000-0000-4000-8000-000000000003")

STRATEGY = UUID("8b000000-0000-4000-8000-000000000004")

CALLER = Caller(principal="Eris Discordia", authenticated=True)

CHILD_LINEAGE = {
    "depth": 1,
    "parent": {
        "workflow_id": str(WORKFLOW),
        "run_id": str(RUN),
        "step_id": str(STEP),
        "attempt": 1,
    },
    "root": {"workflow_id": str(WORKFLOW), "run_id": str(RUN)},
    "production": True,
    "caller": {"principal": "Eris Discordia", "authenticated": True},
}
"""What a child of a production tree records of its lineage, acting for no agent."""

READ_DOCUMENT = {"kind": "context", "variable": "held", "key": "tone", "max_tokens": 200}
"""How a step keeps a read of one key of the context."""

STEP_DIGEST = "037460921fb5424003199202bba632dfc36b1885a82ab8f30c9d115e0abb6a13"
"""The digest of a prompt step that reads one key of the context."""

SLICE_INPUT = {"type": "string", "enum": ["instance", "agent"]}
"""Whose slice a context tool reaches; a run that acts for no agent reaches the instance's."""

GRANTED_SLICE_INPUT = {
    "type": "string",
    "pattern": (
        "^(instance|agent|agent:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$"
    ),
}
"""Whose slice `context_get` reads, which may be another agent's it is granted (ADR 0175)."""

GET_SCHEMA = {
    "type": "object",
    "properties": {
        "key": {"type": "string", "minLength": 1, "maxLength": 255},
        "slice": GRANTED_SLICE_INPUT,
    },
    "additionalProperties": False,
}
"""What `context_get` takes: a run that names no slice reads what it read before agents."""

SET_SCHEMA = {
    "type": "object",
    "properties": {
        "key": {"type": "string", "minLength": 1, "maxLength": 255},
        "slice": SLICE_INPUT,
        "value": {},
        "compartments": {
            "type": "array",
            "items": {"type": "string", "minLength": 1},
            "minItems": 1,
        },
        "sensitivity": {"type": "string", "enum": ["public", "internal", "restricted"]},
    },
    "required": ["key", "value"],
    "additionalProperties": False,
}
"""What `context_set` takes: a run that names no slice writes what it wrote before agents."""

RUN_STARTED_FIELDS = ("type", "workflow_id", "run_id")
"""What the service API says of a run it started."""

RUN_SUMMARY_FIELDS = (
    "run_id",
    "workflow_id",
    "workflow_name",
    "workflow_revision",
    "invocation_id",
    "succeeded",
    "error",
    "sensitivity",
    "started_at",
    "completed_at",
    "command",
    "feedback",
    "source",
    "agent_id",
)
"""What the service API says of a kept run in a list of runs; None for an agent (ADR 0178)."""

API_LINEAGE_FIELDS = (
    "depth",
    "parent_workflow_id",
    "parent_run_id",
    "parent_step_id",
    "parent_attempt",
    "root_workflow_id",
    "root_run_id",
)
"""What the service API says of where a child run came from."""


def step_lineage() -> StepLineage:
    """Return an attempt of a step of a production tree Eris started."""

    return StepLineage(
        step=LineageStep(workflow_id=WORKFLOW, run_id=RUN, step_id=STEP, attempt=1),
        depth=0,
        root=LineageRun(workflow_id=WORKFLOW, run_id=RUN),
        production=True,
        caller=CALLER,
    )


def reading_step() -> WorkflowStepSpecification:
    """Return a prompt step that reads the context's tone."""

    return WorkflowStepSpecification(
        id=STEP,
        specification=ContextPromptStrategySpec(
            metadata=StrategyMetadata(id=STRATEGY, name="reply", description="Reply in tone."),
            template=PromptTemplate(text="Reply as {held}."),
            model_selection=FixedModelSelection(provider="provider-a", model="thinker"),
        ),
        reads=(ContextRead(variable="held", key="tone", max_tokens=200),),
    )


def schema(
    name: str,
) -> Any:
    """Return the input schema a standard tool declares."""

    (document,) = (
        document for document in standard_tool_documents() if document.definition.name == name
    )

    return document.definition.input_schema.model_dump(mode="json")["json_schema"]


def test_a_child_of_a_tree_acting_for_no_agent_records_its_lineage_as_today() -> None:
    lineage = WorkflowLineage(
        depth=1,
        parent=step_lineage().step,
        root=step_lineage().root,
        production=True,
        caller=CALLER,
    )

    assert lineage.model_dump(mode="json") == CHILD_LINEAGE
    assert WorkflowLineage.model_validate(CHILD_LINEAGE) == lineage


def test_a_step_acting_for_no_agent_dumps_its_lineage_as_today() -> None:
    assert step_lineage().model_dump(mode="json") == {
        "step": CHILD_LINEAGE["parent"],
        "depth": 0,
        "root": CHILD_LINEAGE["root"],
        "production": True,
        "caller": CHILD_LINEAGE["caller"],
    }


def test_a_step_that_reads_the_context_keeps_its_read_and_digests() -> None:
    (read,) = reading_step().model_dump(mode="json")["reads"]

    assert read == READ_DOCUMENT
    assert reading_step().definition_digest == STEP_DIGEST
    assert json_digest(reading_step().model_dump(mode="json")) == STEP_DIGEST


def test_the_context_tools_take_what_they_took_and_whose_slice() -> None:
    assert schema("context_get") == GET_SCHEMA
    assert schema("context_set") == SET_SCHEMA


def test_a_production_step_reads_and_writes_the_instances_slice(
    memory: MemoryAccess,
) -> None:
    written = execute(memory, "set", {"key": "tone", "value": "formal"})
    read = execute(memory, "get", {"key": "tone"})["read"]

    assert isinstance(written["value"], dict)
    assert written["value"]["slice"] == CONTEXT_INSTANCE_SLICE
    assert isinstance(read, dict)
    assert read["target"] == {"slice": CONTEXT_INSTANCE_SLICE, "key": "tone"}


def test_a_trial_step_writes_its_trees_slice_and_reads_it_over_the_instances(
    memory: MemoryAccess,
) -> None:
    written = execute(memory, "set", {"key": "tone", "value": "trial"}, production=False)
    read = execute(memory, "get", {"key": "tone"}, production=False)["read"]

    assert isinstance(written["value"], dict)
    assert written["value"]["slice"] == run_slice(ROOT_RUN)
    assert isinstance(read, dict)
    assert read["target"] == {
        "slice": CONTEXT_INSTANCE_SLICE,
        "key": "tone",
        "over": run_slice(ROOT_RUN),
    }


def test_the_service_api_says_what_it_says_today_of_a_run() -> None:
    assert tuple(RunStarted.model_fields) == RUN_STARTED_FIELDS
    assert tuple(RunSummary.model_fields) == RUN_SUMMARY_FIELDS
    assert tuple(ApiRunLineage.model_fields) == API_LINEAGE_FIELDS
