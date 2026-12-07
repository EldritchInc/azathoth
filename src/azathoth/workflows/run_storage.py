"""How a run is stored: its context once, as the log every other context points into (ADR 0160).

A run's final context is its log: its initial context, then the events of
every step it committed. Every other context a run records is mostly a
prefix of that log. The run's initial context is one, and so is the context
a step is given, which is the log as its layer began followed by the events
binding its inputs. Stored as written, each of them repeats the log up to
its layer, so a run's record grew with the square of its steps.

Stored, each such context names how many of the log's leading events it
begins with, and keeps only the events that follow them. Read back, it is
the same context. A context that shares nothing with the log keeps all its
events, and a stored context that names no prefix is read as written, as
every run recorded before 1.8 was.

A run's journal is stored the same way. Its log is the run's initial
context, from `run.started`, followed by the events each `layer.committed`
added, so every context an `attempt.finished` or a `layer.committed` entry
records is stored as its prefix of the log as the journal stood when the
entry was written.
"""

import json
from collections.abc import Iterator
from typing import Final

from pydantic import JsonValue

from azathoth.workflows.execution import WorkflowRun
from azathoth.workflows.run_journal import RunJournalEntry

LOG_PREFIX_KEY: Final = "log_prefix"
"""The key a stored context names the length of the log prefix it begins with under."""

CONTEXT_KEYS: Final = ("initial_context", "final_context")
"""The keys an execution's contexts are recorded under."""

JsonObject = dict[str, JsonValue]


def _events(
    context: JsonValue,
) -> list[JsonValue]:
    """Return the events a context, as JSON, holds."""

    if not isinstance(context, dict):
        raise ValueError("A stored context was not an object.")

    events = context.get("events", [])

    if not isinstance(events, list):
        raise ValueError("A stored context's events were not a list.")

    return events


def _shared_prefix(
    events: list[JsonValue],
    log: list[JsonValue],
) -> int:
    """Return how many leading events a context shares with the log."""

    shared = 0

    for event, logged in zip(events, log, strict=False):
        if event != logged:
            break

        shared += 1

    return shared


def stored_context(
    context: JsonValue,
    log: list[JsonValue],
) -> JsonObject:
    """Return a context as it is stored: its prefix of the log, and the events after it."""

    events = _events(context)
    shared = _shared_prefix(events, log)

    return {LOG_PREFIX_KEY: shared, "events": events[shared:]}


def read_context(
    context: JsonValue,
    log: list[JsonValue],
) -> JsonObject:
    """Return a stored context as it was recorded.

    Raises:
        ValueError: The context names a prefix longer than the log.
    """

    events = _events(context)

    if not isinstance(context, dict) or LOG_PREFIX_KEY not in context:
        return {"events": events}

    shared = context[LOG_PREFIX_KEY]

    if not isinstance(shared, int) or isinstance(shared, bool) or not 0 <= shared <= len(log):
        raise ValueError(f"A stored context names a log prefix of {shared!r} events.")

    return {"events": [*log[:shared], *events]}


def _executions(
    run: JsonObject,
) -> Iterator[JsonObject]:
    """Yield every execution a run records, as JSON: each step's, and each attempt's."""

    yield from _step_executions(run.get("steps", []))


def _step_executions(
    steps: JsonValue,
) -> Iterator[JsonObject]:
    """Yield every execution step runs record, as JSON: each step's, and each attempt's."""

    if not isinstance(steps, list):
        return

    for step in steps:
        if not isinstance(step, dict):
            continue

        execution = step.get("execution")

        if isinstance(execution, dict):
            yield execution

        attempts = step.get("attempts", [])

        if not isinstance(attempts, list):
            continue

        for attempt in attempts:
            if isinstance(attempt, dict) and isinstance(attempt.get("execution"), dict):
                attempt_execution = attempt["execution"]

                assert isinstance(attempt_execution, dict)

                yield attempt_execution


def _log(
    run: JsonObject,
) -> list[JsonValue]:
    """Return a run's log: the events of its final context."""

    return _events(run.get("final_context", {}))


def store_run(
    run: WorkflowRun,
) -> str:
    """Return a run as it is stored, each context but its log a prefix of the log."""

    stored: JsonObject = run.model_dump(mode="json")
    log = _log(stored)

    stored["initial_context"] = stored_context(stored["initial_context"], log)

    for execution in _executions(stored):
        for key in CONTEXT_KEYS:
            execution[key] = stored_context(execution[key], log)

    return json.dumps(stored, ensure_ascii=False, separators=(",", ":"))


def read_run(
    payload: str,
) -> WorkflowRun:
    """Return a stored run as it was recorded, however it was stored.

    Raises:
        ValueError: The payload is not a stored run.
    """

    stored = json.loads(payload)

    if not isinstance(stored, dict):
        raise ValueError("A stored run was not an object.")

    log = _log(stored)

    stored["initial_context"] = read_context(stored.get("initial_context", {}), log)

    for execution in _executions(stored):
        for key in CONTEXT_KEYS:
            if key in execution:
                execution[key] = read_context(execution[key], log)

    return WorkflowRun.model_validate(stored)


def _entry_executions(
    event: JsonObject,
) -> Iterator[JsonObject]:
    """Yield every execution a journal event records, as JSON."""

    if event.get("type") == "attempt.finished":
        attempt = event.get("attempt")

        if isinstance(attempt, dict) and isinstance(attempt.get("execution"), dict):
            execution = attempt["execution"]

            assert isinstance(execution, dict)

            yield execution

    if event.get("type") == "layer.committed":
        yield from _step_executions(event.get("steps", []))


def journal_log_after(
    event: JsonObject,
    log: list[JsonValue],
) -> list[JsonValue]:
    """Return a journal's log once this event, as JSON, is recorded.

    `run.started` begins it with the run's initial context, and each
    `layer.committed` adds the events its layer added. No other event
    changes it.
    """

    if event.get("type") == "run.started":
        return list(_events(event.get("initial_context", {})))

    if event.get("type") == "layer.committed":
        events = event.get("events", [])

        if not isinstance(events, list):
            raise ValueError("A journal layer's events were not a list.")

        return [*log, *events]

    return log


def store_journal_entry(
    entry: RunJournalEntry,
    log: list[JsonValue],
) -> tuple[str, list[JsonValue]]:
    """Return a journal entry as it is stored, and the journal's log once it is.

    `log` is the journal's log as it stood before the entry.
    """

    stored: JsonObject = entry.model_dump(mode="json")
    event = stored["event"]

    assert isinstance(event, dict)

    for execution in _entry_executions(event):
        for key in CONTEXT_KEYS:
            execution[key] = stored_context(execution[key], log)

    #
    # The log grows only from a run's initial context and a layer's events,
    # which are never stored by prefix.
    #
    return json.dumps(stored, ensure_ascii=False, separators=(",", ":")), journal_log_after(
        event, log
    )


def read_journal_entry(
    payload: str,
    log: list[JsonValue],
) -> tuple[RunJournalEntry, list[JsonValue]]:
    """Return a stored journal entry as it was written, and the journal's log once it is.

    `log` is the journal's log as it stood before the entry. An entry stored
    whole, as every entry written before 1.8 was, is read as written.

    Raises:
        ValueError: The payload is not a stored journal entry.
    """

    stored = json.loads(payload)

    if not isinstance(stored, dict) or not isinstance(stored.get("event"), dict):
        raise ValueError("A stored journal entry was not an object with an event.")

    event = stored["event"]

    for execution in _entry_executions(event):
        for key in CONTEXT_KEYS:
            if key in execution:
                execution[key] = read_context(execution[key], log)

    return RunJournalEntry.model_validate(stored), journal_log_after(event, log)


def run_stored_whole(
    payload: str,
) -> bool:
    """Return whether a stored run holds its contexts whole, as every run before 1.8 did."""

    stored = json.loads(payload)
    context = stored.get("initial_context") if isinstance(stored, dict) else None

    return isinstance(context, dict) and LOG_PREFIX_KEY not in context


def journal_entry_stored_whole(
    payload: str,
) -> bool:
    """Return whether a stored journal entry holds a context whole, as entries before 1.8 did.

    Only an `attempt.finished` or a `layer.committed` entry records contexts
    stored by prefix; no other entry is ever stored whole.
    """

    stored = json.loads(payload)
    event = stored.get("event") if isinstance(stored, dict) else None

    if not isinstance(event, dict):
        return False

    for execution in _entry_executions(event):
        for key in CONTEXT_KEYS:
            context = execution.get(key)

            if isinstance(context, dict) and LOG_PREFIX_KEY not in context:
                return True

    return False


__all__ = [
    "CONTEXT_KEYS",
    "LOG_PREFIX_KEY",
    "journal_entry_stored_whole",
    "journal_log_after",
    "read_context",
    "read_journal_entry",
    "read_run",
    "run_stored_whole",
    "store_journal_entry",
    "store_run",
    "stored_context",
]
