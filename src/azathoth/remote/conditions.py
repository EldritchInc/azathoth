"""When a call asks its policy for more than its own actions (ADRs 0127 and 0134).

`azathoth.api.calls` names, for each call, the actions it asks only when
something holds: a process tool asks `import_process_tool` as well as
`import_tool`, a restricted benchmark `read_restricted` as well as
`read_catalog`, and a judging or weighing pass over restricted evidence
`read_restricted` as well as `judge_wiki`. Each such condition is checked
here, once, by a `ConditionCheck`, and a test holds every condition the
catalog names to exactly one check.

A check is told either from the call's arguments, before it runs, or from
its result, before that is sent. What changes something is always told
before, so nothing is changed for a caller the policy would refuse. What
only reads is told from what it read where that is the only way to know,
and a refusal then sends nothing of it. A check told before may read
through the caller's own instance, as reading the run a case is made from
does.

This module needs no web framework.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from azathoth.api.calls import SERVICE_CALLS, Condition
from azathoth.api.instance import Azathoth
from azathoth.sensitivity import Sensitivity
from azathoth.tools import PROCESS_TOOL_RUNTIME, ToolDocumentError, decode_tool_document
from azathoth.wiki import WikiRole

Arguments = Mapping[str, Any]
"""A call's arguments, by name, as the remote read them."""

Before = Callable[[Azathoth, Arguments], bool]
"""Whether a condition holds, told from a call's arguments before it runs."""

After = Callable[[Arguments, Any], bool]
"""Whether a condition holds, told from what a call returned before it is sent."""


@dataclass(frozen=True)
class ConditionCheck:
    """How a remote tells whether one call's condition holds: before it runs, or after."""

    call: str
    condition: Condition
    before: Before | None = None
    after: After | None = None


def _restricted(
    value: Any,
) -> bool:
    """Return whether a result is labelled restricted."""

    return getattr(value, "sensitivity", None) is Sensitivity.RESTRICTED


def _process_tool(
    instance: Azathoth,
    arguments: Arguments,
) -> bool:
    """Return whether a tool document to import has a process implementation.

    A document that is not a tool document is none: the call itself refuses it.
    """

    document = arguments["document"]
    text = document if isinstance(document, str) else json.dumps(dict(document))

    try:
        decoded = decode_tool_document(text)
    except ToolDocumentError:
        return False

    return any(
        implementation.runtime == PROCESS_TOOL_RUNTIME for implementation in decoded.implementations
    )


def _from_a_run(
    instance: Azathoth,
    arguments: Arguments,
) -> bool:
    """Return whether a case is made from a run."""

    return arguments.get("run_id") is not None


def _from_a_restricted_run(
    instance: Azathoth,
    arguments: Arguments,
) -> bool:
    """Return whether a case is made from a run of restricted input, reading the run.

    It is checked after reading runs is allowed, since it reads one.
    """

    run_id = arguments.get("run_id")

    return run_id is not None and _restricted(instance.runs.get(run_id))


def _compares_a_restricted_case(
    instance: Azathoth,
    arguments: Arguments,
) -> bool:
    """Return whether a comparison asked to tell restricted values would tell any.

    The comparison is made first without them: a change it withholds is a
    restricted case's.
    """

    if not arguments.get("include_restricted", True):
        return False

    withheld = instance.benchmarks.compare_revisions(
        arguments["benchmark_id"],
        arguments["before"],
        arguments["after"],
        include_restricted=False,
    )

    return any(change.withheld for change in withheld.changes)


def _from_an_experiment(
    instance: Azathoth,
    arguments: Arguments,
) -> bool:
    """Return whether a workflow is promoted from an experiment's winner."""

    return arguments.get("experiment_id") is not None


def _judges_restricted_evidence(
    instance: Azathoth,
    arguments: Arguments,
) -> bool:
    """Return whether a judging pass would judge restricted evidence, reading what waits.

    What waits is read as the pass would read it, given the same limit and
    retry, before anything is judged.
    """

    waiting = instance.wiki.waiting(
        limit=arguments.get("limit"), retry=bool(arguments.get("retry", False))
    )

    return waiting.sensitivity is Sensitivity.RESTRICTED


def _compacts_restricted_values(
    instance: Azathoth,
    arguments: Arguments,
) -> bool:
    """Return whether a compacting pass would give a workflow restricted values, reading them.

    Every write to the slice is read, since a pass is given those written
    since the slice was last compacted, before anything is compacted.
    """

    history = instance.context.history(slice=arguments.get("slice", "instance"))

    return history.sensitivity is Sensitivity.RESTRICTED


def _weighs_restricted_evidence(
    instance: Azathoth,
    arguments: Arguments,
) -> bool:
    """Return whether a weighing pass would weigh restricted evidence, reading what is due.

    What is due is read as the pass would read it, given the same limit and
    retry, before anything is weighed.
    """

    due = instance.wiki.waiting(
        role=WikiRole.WEIGHER,
        limit=arguments.get("limit"),
        retry=bool(arguments.get("retry", False)),
    )

    return due.sensitivity is Sensitivity.RESTRICTED


def _recall_embeds(
    instance: Azathoth,
    arguments: Arguments,
) -> bool:
    """Return whether a recall would spend on embeddings, embedding nothing to tell.

    A recall of what is named or aliased, or of texts whose vectors are all
    kept, spends nothing.
    """

    asked = arguments.get("asked")
    at = arguments.get("at")

    return isinstance(asked, str) and instance.wiki._would_embed(
        asked, at=datetime.fromisoformat(at) if isinstance(at, str) else None
    )


def _restricted_result(
    arguments: Arguments,
    result: Any,
) -> bool:
    """Return whether what a call read is labelled restricted."""

    return _restricted(result)


def _also(
    call: str,
    when: str,
) -> Condition:
    """Return the condition of a call that holds when the catalog says it does."""

    (condition,) = [
        condition
        for each in SERVICE_CALLS
        if each.name == call
        for condition in each.also
        if condition.when == when
    ]

    return condition


CONDITION_CHECKS: Final[tuple[ConditionCheck, ...]] = (
    ConditionCheck(
        "tools.import_document",
        _also("tools.import_document", "for a process tool"),
        before=_process_tool,
    ),
    ConditionCheck(
        "benchmarks.get",
        _also("benchmarks.get", "for a restricted benchmark"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "benchmarks.export",
        _also("benchmarks.export", "for a restricted benchmark"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "benchmarks.compare_revisions",
        _also("benchmarks.compare_revisions", "for a restricted case"),
        before=_compares_a_restricted_case,
    ),
    ConditionCheck(
        "benchmarks.case",
        _also("benchmarks.case", "for a restricted case"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "benchmarks.add_case",
        _also("benchmarks.add_case", "when the case is made from a run"),
        before=_from_a_run,
    ),
    ConditionCheck(
        "benchmarks.add_case",
        _also("benchmarks.add_case", "when the case is made from a run of restricted input"),
        before=_from_a_restricted_run,
    ),
    ConditionCheck(
        "runs.get",
        _also("runs.get", "for a run of restricted input"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "invocations.get",
        _also("invocations.get", "for a run of restricted input"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "production.promote",
        _also("production.promote", "when promoted from an experiment"),
        before=_from_an_experiment,
    ),
    ConditionCheck(
        "wiki.read",
        _also("wiki.read", "for a reading of restricted evidence"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "wiki.receipt",
        _also("wiki.receipt", "for a receipt of restricted evidence"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "wiki.page",
        _also("wiki.page", "for a page of restricted evidence"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "wiki.topic",
        _also("wiki.topic", "for a topic of restricted evidence"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "wiki.recall",
        _also("wiki.recall", "for a recall of restricted evidence"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "wiki.recall",
        _also("wiki.recall", "when the recall would embed with the wiki's embedding model"),
        before=_recall_embeds,
    ),
    ConditionCheck(
        "wiki.judge",
        _also("wiki.judge", "for a pass over restricted evidence"),
        before=_judges_restricted_evidence,
    ),
    ConditionCheck(
        "wiki.weigh",
        _also("wiki.weigh", "for a weighing pass over restricted evidence"),
        before=_weighs_restricted_evidence,
    ),
    ConditionCheck(
        "wiki.waiting",
        _also("wiki.waiting", "for what waits of restricted evidence"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "context.list",
        _also("context.list", "for restricted values"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "context.get",
        _also("context.get", "for restricted values"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "context.history",
        _also("context.history", "for restricted values"),
        after=_restricted_result,
    ),
    ConditionCheck(
        "context.compact",
        _also("context.compact", "for a slice holding restricted values"),
        before=_compacts_restricted_values,
    ),
)
"""How a remote tells, for each call, each condition the catalog names; in the catalog's order."""


def condition_checks(
    call: str,
) -> tuple[ConditionCheck, ...]:
    """Return the checks of one call's conditions, in the order the catalog names them."""

    return tuple(check for check in CONDITION_CHECKS if check.call == call)


__all__ = [
    "CONDITION_CHECKS",
    "After",
    "Arguments",
    "Before",
    "ConditionCheck",
    "condition_checks",
]
