"""Tests for the wiki tools a step reaches the wiki through (ADR 0165).

The end-to-end cases run a real one-step workflow whose step is the standard
`wiki_submit` tool, as `workflow run` and as `workflow invoke`, against a real
database: a run not started for production keeps what it submitted to its own
tree, and an invocation submits to the wiki.
"""

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.context import running_step
from azathoth.persistence.repositories import open_repositories
from azathoth.revisions import json_digest
from azathoth.standard import standard_tool_documents
from azathoth.tools import (
    WIKI_OPERATIONS,
    WIKI_TOOL_RUNTIME,
    ToolExecutionError,
    ToolImplementation,
    UnsupportedToolRuntimeError,
    WikiToolExecutor,
    providing_wiki,
)
from azathoth.tools.dispatch import supported_tool_runtimes
from azathoth.wiki import (
    InMemoryRunMemory,
    InMemoryWikiRepository,
    WikiAccess,
    WikiJudging,
    evidence_digest,
)
from tests.cli.test_children_in_process import tool_step, workflow, write
from tests.examples.test_word_count_benchmark_examples import configure_walkthrough, run_cli
from tests.wiki.test_wiki_access import ROOT_RUN, step
from tests.wiki.test_wiki_judging import WEIGHER
from tests.wiki.test_wiki_shapes import JUDGE, SUBJECT, claim, evidence, verdict
from tests.wiki.test_wiki_storage import ROUTE

SUBMITTING = UUID("c1650000-0000-4000-8000-000000000501")


def implementation(
    operation: str,
) -> ToolImplementation:
    """Return the standard implementation of one wiki operation."""

    (found,) = (
        candidate
        for document in standard_tool_documents()
        for candidate in document.implementations
        if candidate.runtime == WIKI_TOOL_RUNTIME and candidate.entrypoint == operation
    )

    return found


def submission() -> dict[str, JsonValue]:
    """Return a submission of the route, introducing it, as JSON."""

    return {
        "subjects": [ROUTE.model_dump(mode="json")],
        "claims": [claim().model_dump(mode="json")],
        "evidence": [evidence(compartments=("everyone",)).model_dump(mode="json")],
    }


def execute(
    access: WikiAccess,
    operation: str,
    inputs: dict[str, JsonValue],
    *,
    production: bool = True,
) -> dict[str, JsonValue]:
    """Run one wiki operation as a step of a tree, production or not."""

    async def run() -> dict[str, JsonValue]:
        with running_step(step(production=production)), providing_wiki(access):
            return await WikiToolExecutor().execute(implementation(operation), inputs)

    return asyncio.run(run())


def ids(
    records: JsonValue,
) -> list[JsonValue]:
    """Return the id of each record in a list of them."""

    assert isinstance(records, list)

    found: list[JsonValue] = []

    for record in records:
        assert isinstance(record, dict)
        found.append(record["id"])

    return found


@pytest.fixture
def access() -> WikiAccess:
    """Return a wiki in memory."""

    return WikiAccess(InMemoryWikiRepository(), InMemoryRunMemory())


# The tools


def test_the_standard_library_has_a_wiki_tool_per_operation_declaring_what_it_does() -> None:
    declared = {
        (found.entrypoint, tuple(found.side_effects or ()))
        for operation in WIKI_OPERATIONS
        for found in (implementation(operation),)
    }

    assert declared == {
        ("submit", ("write",)),
        ("receipt", ("read",)),
        ("read", ("read",)),
        ("page", ("read",)),
        ("recall", ("read",)),
    }
    assert WIKI_TOOL_RUNTIME in supported_tool_runtimes()


@pytest.mark.parametrize(
    "fields",
    [
        {"entrypoint": "forget"},
        {"entrypoint": "submit", "source": "print('{}')"},
    ],
)
def test_a_wiki_implementation_names_an_operation_and_carries_no_source(
    fields: dict[str, Any],
) -> None:
    with pytest.raises(ValueError):
        ToolImplementation.model_validate(
            {
                **implementation("submit").model_dump(mode="json"),
                **fields,
            }
        )


def test_a_step_submits_then_asks_after_and_reads_what_it_submitted(
    access: WikiAccess,
) -> None:
    submitted = execute(access, "submit", {"submission": submission()})
    receipt = submitted["receipt"]

    assert isinstance(receipt, dict)
    assert receipt["state"] == "waiting"

    asked = execute(access, "receipt", {"submission_id": receipt["submission_id"]})
    read = execute(access, "read", {"subject_id": str(SUBJECT)})

    assert asked == {"receipt": receipt}
    reading = read["reading"]
    assert isinstance(reading, dict)
    assert "subject" not in reading
    assert ids(reading["submissions"]) == [receipt["submission_id"]]


def test_a_step_reads_how_often_a_submission_was_made_and_its_evidence_seen(
    access: WikiAccess,
) -> None:
    first = execute(access, "submit", {"submission": submission()})
    again = execute(access, "submit", {"submission": submission(), "position": 1})
    reading = execute(access, "read", {"subject_id": str(SUBJECT)})["reading"]

    assert first == again
    assert isinstance(reading, dict)

    made = reading["submissions"]

    assert isinstance(made, list) and len(made) == 1 and isinstance(made[0], dict)

    resubmitted = made[0]["resubmitted"]
    items = made[0]["evidence"]

    assert isinstance(resubmitted, dict)
    assert (resubmitted["times"], resubmitted["last_run_id"]) == (2, str(ROOT_RUN))
    assert isinstance(items, list) and isinstance(items[0], dict)

    seen = items[0]["seen"]

    assert isinstance(seen, dict) and seen["times"] == 2


def test_a_step_reads_a_subjects_page_and_its_summary_as_its_run() -> None:
    wiki = InMemoryWikiRepository()
    access = WikiAccess(wiki, InMemoryRunMemory())
    shared: dict[str, JsonValue] = {**submission(), "subjects": [ROUTE.model_dump(mode="json")]}
    hidden: dict[str, JsonValue] = {
        "claims": [claim(scope="hours").model_dump(mode="json")],
        "evidence": [evidence().model_dump(mode="json")],
    }

    for position, made in enumerate((shared, hidden)):
        receipt = execute(access, "submit", {"submission": made, "position": position})["receipt"]

        assert isinstance(receipt, dict)

        WikiJudging(wiki).record_verdict(
            UUID(str(receipt["submission_id"])), verdict(), judge=JUDGE
        )

    shown = execute(access, "page", {"subject_id": str(SUBJECT)})
    page = shown["page"]

    assert shown["summary"] == 'The way home from NetCost\n  {"route": "Neptune Ave"}'
    assert isinstance(page, dict) and isinstance(page["subject"], dict)
    assert page["subject"]["name"] == "The way home from NetCost"
    assert isinstance(page["claims"], list) and len(page["claims"]) == 1
    assert (page["links"], page["backlinks"], page["topics"], page["members"]) == ([], [], [], [])
    assert shown["read"] == {
        "kind": "page",
        "target": str(SUBJECT),
        "revision": wiki.revision(),
        "digest": json_digest(shown["summary"]),
        "cut": 0,
    }


def test_a_step_is_shown_by_id_a_subject_it_may_see_nothing_of() -> None:
    wiki = InMemoryWikiRepository()
    access = WikiAccess(wiki, InMemoryRunMemory())
    kept: dict[str, JsonValue] = {
        "subjects": [ROUTE.model_dump(mode="json")],
        "claims": [claim().model_dump(mode="json")],
        "evidence": [evidence().model_dump(mode="json")],
    }
    receipt = execute(access, "submit", {"submission": kept})["receipt"]

    assert isinstance(receipt, dict)

    WikiJudging(wiki).record_verdict(UUID(str(receipt["submission_id"])), verdict(), judge=JUDGE)

    shown = execute(access, "page", {"subject_id": str(SUBJECT)})

    assert shown["summary"] == f"Subject {SUBJECT}"


def test_a_step_recalls_by_name_or_description_as_its_run_with_the_weighers_weights() -> None:
    wiki = InMemoryWikiRepository()
    access = WikiAccess(wiki, InMemoryRunMemory(), weigher=lambda: WEIGHER)
    receipt = execute(access, "submit", {"submission": submission()})["receipt"]

    assert isinstance(receipt, dict)

    judging = WikiJudging(wiki)
    judging.record_verdict(UUID(str(receipt["submission_id"])), verdict(), judge=JUDGE)
    unweighed = access.recall("The way home from NetCost", step=step(production=True))
    (veracity,) = unweighed.matches[0].veracity
    reader = access.reader(step(production=True))

    assert (veracity.confidence, veracity.weighed_by) == (None, None)

    judging.record_weight(
        veracity.claim_id,
        {"trust": 0.8},
        weigher=WEIGHER,
        evidence=evidence_digest(judging.claim_evidence(veracity.claim_id, reader)),
        reader=reader,
    )

    named = execute(access, "recall", {"asked": "the way home from netcost"})["answer"]
    described = execute(access, "recall", {"asked": "which avenue, Neptune?", "limit": 1})

    assert isinstance(named, dict) and isinstance(named["matches"], list)
    assert (named["method"], named["revision"], named["complete"]) == (
        "name",
        wiki.revision(),
        True,
    )
    (match,) = named["matches"]
    assert isinstance(match, dict) and isinstance(match["veracity"], list)
    assert match["matched"] == "name"
    (weighed,) = match["veracity"]
    assert isinstance(weighed, dict)
    assert (weighed["confidence"], weighed["standing"]) == ({"trust": 0.8}, "accepted")
    answer = described["answer"]
    assert isinstance(answer, dict) and isinstance(answer["matches"], list)
    assert answer["method"] == "text"
    assert [each["matched"] for each in answer["matches"] if isinstance(each, dict)] == [
        "description"
    ]


def test_a_recall_says_what_it_read(
    access: WikiAccess,
) -> None:
    shown = execute(access, "recall", {"asked": "The way home from NetCost"})
    answer = shown["answer"]

    assert isinstance(answer, dict)
    assert shown["read"] == {
        "kind": "recall",
        "target": "The way home from NetCost",
        "revision": answer["revision"],
        "digest": json_digest(answer),
        "cut": 0,
    }


def test_a_step_recalls_nothing_it_may_see_nothing_of() -> None:
    wiki = InMemoryWikiRepository()
    access = WikiAccess(wiki, InMemoryRunMemory())
    kept: dict[str, JsonValue] = {
        "subjects": [ROUTE.model_dump(mode="json")],
        "claims": [claim().model_dump(mode="json")],
        "evidence": [evidence().model_dump(mode="json")],
    }
    receipt = execute(access, "submit", {"submission": kept})["receipt"]

    assert isinstance(receipt, dict)

    WikiJudging(wiki).record_verdict(UUID(str(receipt["submission_id"])), verdict(), judge=JUDGE)

    answer = execute(access, "recall", {"asked": "The way home from NetCost"})["answer"]

    assert isinstance(answer, dict)
    assert answer["matches"] == []


def test_a_step_of_a_trial_tree_keeps_its_submission_to_its_tree(
    access: WikiAccess,
) -> None:
    submitted = execute(access, "submit", {"submission": submission()}, production=False)
    receipt = submitted["receipt"]

    assert isinstance(receipt, dict)

    read = execute(access, "read", {"subject_id": str(SUBJECT)}, production=False)
    reading = read["reading"]

    assert isinstance(reading, dict)
    assert reading["submissions"] == []
    assert ids(reading["own"]) == [receipt["submission_id"]]
    assert execute(access, "receipt", {"submission_id": receipt["submission_id"]}) == {
        "receipt": None
    }


@pytest.mark.parametrize(
    ("operation", "inputs", "message"),
    [
        ("submit", {}, "no submission"),
        ("submit", {"submission": {"claims": []}}, "no submission"),
        ("submit", {"submission": submission(), "position": -1}, "position -1"),
        ("submit", {"submission": submission(), "position": True}, "position True"),
        ("receipt", {"submission_id": "twelve"}, "not an ID"),
        ("read", {"subject_id": str(SUBJECT), "scope": 3}, "a scope is text"),
        ("page", {"subject_id": "twelve"}, "not an ID"),
        ("page", {}, "not an ID"),
        ("recall", {}, "is text"),
        ("recall", {"asked": 3}, "is text"),
        ("recall", {"asked": "home", "limit": True}, "whole number"),
        ("recall", {"asked": "home", "limit": "ten"}, "whole number"),
        ("recall", {"asked": ""}, "1 to 1000 characters"),
        ("recall", {"asked": "home", "limit": 51}, "1 to 50 subjects"),
    ],
)
def test_what_an_operation_cannot_use_fails_the_step(
    access: WikiAccess,
    operation: str,
    inputs: dict[str, JsonValue],
    message: str,
) -> None:
    with pytest.raises(ToolExecutionError, match=message):
        execute(access, operation, inputs)


def test_what_the_wiki_refuses_fails_the_step_saying_why(
    access: WikiAccess,
) -> None:
    unknown: dict[str, JsonValue] = {
        "claims": [claim().model_dump(mode="json")],
        "evidence": [evidence().model_dump(mode="json")],
    }

    with pytest.raises(ToolExecutionError, match="is not kept"):
        execute(access, "submit", {"submission": unknown})


def test_the_wiki_is_reached_only_from_a_step(
    access: WikiAccess,
) -> None:
    async def outside() -> dict[str, JsonValue]:
        with providing_wiki(access):
            return await WikiToolExecutor().execute(
                implementation("submit"), {"submission": submission()}
            )

    with pytest.raises(ToolExecutionError, match="only from a step"):
        asyncio.run(outside())


def test_a_wiki_executor_runs_only_wiki_implementations() -> None:
    other = implementation("submit").model_copy(update={"runtime": "workflow"})

    with pytest.raises(UnsupportedToolRuntimeError):
        asyncio.run(WikiToolExecutor().execute(other, {}))


# A real run


@pytest.fixture
def database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> Path:
    """Import a workflow whose one step submits its input to the wiki."""

    found = configure_walkthrough(monkeypatch, tmp_path)
    run_cli(capsys, "tool", "install-standard")
    document = workflow(
        SUBMITTING,
        tool_step(
            "c1650000-0000-4000-8000-000000000511",
            "wiki_submit",
            WIKI_TOOL_RUNTIME,
            input_name="submission",
            output="receipt",
            path="receipt",
        ),
        "receipt",
    )
    run_cli(capsys, "workflow", "import", write(tmp_path, "submitting.json", document))

    return found


def test_a_workflow_run_keeps_its_submission_to_its_own_tree(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "run", str(SUBMITTING), "--input", json.dumps(submission()))

    stores = open_repositories(database)
    (run,) = stores.runs.runs_for_workflow(SUBMITTING)
    (own,) = stores.run_memory.submissions(run.id)

    assert stores.wiki.submissions(SUBJECT) == ()
    assert own.key is not None and own.key.startswith(f"azathoth:{run.id}:")


def test_an_invocation_submits_to_the_wiki(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_cli(capsys, "workflow", "promote", str(SUBMITTING))
    run_cli(capsys, "workflow", "invoke", str(SUBMITTING), "--input", json.dumps(submission()))

    stores = open_repositories(database)
    (run,) = stores.runs.runs_for_workflow(SUBMITTING)
    (kept,) = stores.wiki.submissions(SUBJECT)

    assert (kept.run_id, stores.run_memory.submissions(run.id)) == (run.id, ())
    assert stores.run_memory.submissions(ROOT_RUN) == ()
