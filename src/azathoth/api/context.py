"""Reading and writing the mutable context, through the service API (ADR 0172).

The context is kept in slices: the instance's own, `instance`, read and
written unless another is named, and one for each agent, `agent:` and its
ID. A tree of runs not started for production writes a slice of its own,
`run:` and its root run's ID, which is read here and never written. Read
here, a slice is read whole: every compartment, of any label. Each
reading names the most sensitive label of what it shows, so a remote asks
`read_restricted` too when that is restricted. Reading is `read_context`,
and setting or unsetting a key is `write_context`; each write is kept with
the author the instance records and when. An agent's slice is written only
while the agent exists and was not ended (ADR 0174). `azathoth context`
asks these, here or on a remote.

The instance names a compactor, a workflow given one compartment group of
a slice at a time that returns the keys to set and unset to keep what
matters (ADR 0176). Reading what is named is `read_context`; naming it,
clearing it and compacting a slice is `compact_context`, an action of high
privilege, with `read_restricted` too for a slice holding restricted values.
"""

import hashlib
import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import TypeVar
from uuid import UUID

from pydantic import JsonValue, ValidationError

from azathoth.agents import AgentStatus
from azathoth.api.authorship import AuthorAccess
from azathoth.api.browsing import RepositoriesAccess
from azathoth.api.errors import (
    ConflictError,
    InvalidArgumentError,
    InvalidAuthorError,
    NotFoundError,
)
from azathoth.api.models import (
    ContextCompactionPass,
    ContextCompactor,
    ContextHistory,
    ContextValues,
)
from azathoth.api.running import Runs
from azathoth.budgets import BudgetExceededError
from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    CompactedGroup,
    CompactionAttemptOutcome,
    CompactorRevision,
    ContextCompaction,
    ContextCompactionAttempt,
    ContextCompactionConflictError,
    ContextCompactorSetting,
    ContextRepository,
    ContextValue,
    ContextWrite,
    ContextWriter,
    agent_of,
    check_key,
    check_slice,
    is_run_slice,
)
from azathoth.mutable_context.contracts import (
    CompactGroup,
    CompactOutput,
    compact_input,
    compaction_groups,
    contract_violations,
    values_at,
)
from azathoth.persistence.repositories import Repositories
from azathoth.sensitivity import Sensitivity, most_sensitive, stored_sensitivity
from azathoth.wiki import EVERYONE_COMPARTMENT
from azathoth.workflows import PRODUCTION_RESULT_EMISSION

T = TypeVar("T")


class MutableContext:
    """Read and write an instance's mutable context (ADR 0172)."""

    def __init__(
        self,
        repositories: RepositoriesAccess,
        author: AuthorAccess,
        runs: Runs,
    ) -> None:
        """Keep the context in the database `repositories` opens, written by `author`.

        A compaction invokes the compactor through `runs`.
        """

        self._repositories = repositories
        self._author = author
        self._runs = runs

    def list(
        self,
        slice: str = CONTEXT_INSTANCE_SLICE,
    ) -> ContextValues:
        """Return every value of a slice, by key, as `azathoth context list` prints them.

        It is the `read_context` action, and for restricted values the
        `read_restricted` action too (ADR 0172).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The slice is not the instance's, an agent's or a tree's.
        """

        _checked(slice)
        context = self._repositories().context
        values = context.values(slice)

        return ContextValues(
            slice=slice,
            revision=context.revision(slice),
            values=values,
            sensitivity=_label(value.sensitivity for value in values),
        )

    def get(
        self,
        key: str,
        slice: str = CONTEXT_INSTANCE_SLICE,
    ) -> ContextValue:
        """Return a key's value, as `azathoth context show` prints it.

        It is the `read_context` action, and for restricted values the
        `read_restricted` action too (ADR 0172).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The slice or the key is refused.
            NotFoundError: The key has no value in the slice.
        """

        _checked(slice, key)
        value = self._repositories().context.value(slice, key)

        if value is None:
            raise NotFoundError(_no_value(slice, key))

        return value

    def set(
        self,
        key: str,
        value: JsonValue,
        *,
        slice: str = CONTEXT_INSTANCE_SLICE,
        compartments: tuple[str, ...] = (EVERYONE_COMPARTMENT,),
        sensitivity: Sensitivity | None = None,
    ) -> ContextValue:
        """Set a key's value, as `azathoth context set` does, and return the value kept.

        The last writer wins. The value is filed in `compartments`,
        `everyone` unless others are named, and labelled `sensitivity`,
        internal unless another is named, as wiki evidence is. Who set it, as
        the author the instance records, and when, are kept with every write.

        It is the `write_context` action (ADR 0172).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The slice, key, value or compartments are
                refused, or the slice is a tree's; nothing is written.
            InvalidAuthorError: Who is setting it could not be told.
            NotFoundError: The slice is an agent's that no agent is.
            ConflictError: The slice is an ended agent's.
        """

        _checked(slice)
        _writable(slice)
        self._agent_writable(slice)
        writer = ContextWriter.of_author(self._author())
        label = None if sensitivity is None else stored_sensitivity(sensitivity)

        return _refusing(
            lambda: self._repositories().context.set_value(
                slice,
                key,
                value,
                written_by=writer,
                written_at=datetime.now(UTC),
                compartments=tuple(compartments),
                sensitivity=label,
            )
        )

    def unset(
        self,
        key: str,
        *,
        slice: str = CONTEXT_INSTANCE_SLICE,
    ) -> ContextWrite:
        """Remove a key's value, as `azathoth context unset` does, and return the unset kept.

        The unset is filed in the compartments, and labelled, as the value
        it removed was, and kept with who made it and when.

        It is the `write_context` action (ADR 0172).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The slice or the key is refused, or the
                slice is a tree's.
            InvalidAuthorError: Who is unsetting it could not be told.
            NotFoundError: The key has no value in the slice; nothing is written.
        """

        _checked(slice, key)
        _writable(slice)
        self._agent_writable(slice)
        writer = ContextWriter.of_author(self._author())
        unset = self._repositories().context.unset_value(
            slice, key, written_by=writer, written_at=datetime.now(UTC)
        )

        if unset is None:
            raise NotFoundError(_no_value(slice, key))

        return unset

    def _agent_writable(
        self,
        slice_id: str,
    ) -> None:
        """Refuse to write the slice of an agent no agent is, or of one that was ended (ADR 0174).

        Raises:
            NotFoundError: No agent has the slice's ID.
            ConflictError: The agent was ended; its slice is never written again.
        """

        agent_id = agent_of(slice_id)

        if agent_id is None:
            return

        agent = self._repositories().agents.agent(agent_id)

        if agent is None:
            raise NotFoundError(f"No agent has ID {agent_id}.")

        if agent.status is AgentStatus.ENDED:
            raise ConflictError(
                f"Agent {agent_id} was ended, and its slice is never written again."
            )

    def history(
        self,
        *,
        slice: str = CONTEXT_INSTANCE_SLICE,
        key: str | None = None,
    ) -> ContextHistory:
        """Return every write to a slice, or to one key of it, as `azathoth context history` does.

        It is the `read_context` action, and for restricted values the
        `read_restricted` action too (ADR 0172).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The slice or the key is refused.
        """

        _checked(slice, key)
        context = self._repositories().context
        writes = context.history(slice, key=key)

        return ContextHistory(
            slice=slice,
            key=key,
            revision=context.revision(slice),
            writes=writes,
            sensitivity=_label(write.sensitivity for write in writes),
        )

    def compactor(
        self,
    ) -> ContextCompactor:
        """Return the workflow named to compact the context, as `context compactor show` does.

        It says which revision of the named workflow is in production now,
        the one a compaction would run, and every naming and clearing
        before. It is the `read_context` action (ADR 0176).

        Raises:
            InstanceClosedError: The instance was closed.
        """

        return _compactor(self._repositories())

    def set_compactor(
        self,
        workflow_id: UUID,
    ) -> ContextCompactor:
        """Name the workflow that compacts the context, as `context compactor set` does.

        The workflow's latest revision must fit: declare an input and an
        output schema that take what a compactor is given and allow every
        answer it may give, as `contract_violations` checks. Who names it,
        as the author the instance records, and when, are recorded; every
        earlier naming is kept. It is the `compact_context` action (ADR
        0176).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: The instance holds no such workflow.
            InvalidArgumentError: The workflow does not fit a compactor.
            ConflictError: Another naming was made at the same moment.
        """

        repositories = self._repositories()
        specification = repositories.workflows.get(workflow_id)

        if specification is None:
            raise NotFoundError(f"Workflow {workflow_id} is not configured.")

        unfit = contract_violations(specification)

        if unfit:
            raise InvalidArgumentError(
                f"Workflow {workflow_id} does not fit a compactor: {'; '.join(unfit)}."
            )

        return self._named(repositories, workflow_id)

    def clear_compactor(
        self,
    ) -> ContextCompactor:
        """Name no workflow to compact the context; every naming before is kept.

        It is the `compact_context` action (ADR 0176).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: The context names no compactor.
            ConflictError: Another naming was made at the same moment.
        """

        repositories = self._repositories()

        if repositories.context_workflows.current() is None:
            raise NotFoundError("The context names no compactor.")

        return self._named(repositories, None)

    def compact(
        self,
        *,
        slice: str = CONTEXT_INSTANCE_SLICE,
    ) -> ContextCompactionPass:
        """Compact a slice with the compactor named, as `azathoth context compact` does.

        A compaction compacts the slice as it stood when it started, and is
        given only what was written since the slice was last compacted.
        Each compartment group written since is given to one production run
        of the compactor's production revision as a `CompactInput`,
        labelled as the group is, and its `CompactOutput` is applied as
        writes by that run: each key set is filed in the group's
        compartments and labelled as it is, and a key written since the
        compaction started keeps that later write. A run that fails, or
        answers what no compaction could make, such as a key of another
        group, is kept as an attempt and leaves the compaction to be carried
        on; a budget's refusal is kept too, and ends the pass. The
        compaction is finished once every group was compacted. Nothing is
        compacted when nothing was written since.

        Each run is invoked under a key naming the slice, the compaction,
        the compactor revision, the group and the attempt, so a pass stopped
        part way through resumes when it is run again, and a group already
        applied is not applied twice.

        It is the `compact_context` action, and for a slice holding
        restricted values the `read_restricted` action too (ADR 0176).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The slice is refused, or is a tree's.
            NotFoundError: The context names no compactor, or the slice is
                an agent's that no agent is.
            ConflictError: The slice is an ended agent's, or the compactor's
                workflow is not in production or its production revision
                does not fit a compactor.
            ProviderConfigurationError: A provider is configured in a way
                that cannot be used.
            ProviderUnavailableError: A provider could not be asked.
        """

        _checked(slice)

        if is_run_slice(slice):
            raise InvalidArgumentError(
                f"Slice {slice} is a run tree's; a tree's slice is never compacted."
            )

        self._agent_writable(slice)
        repositories = self._repositories()
        compactor = _compactor_in_production(repositories)
        compaction = self._compaction(repositories, slice)

        if compaction is None:
            return ContextCompactionPass(
                slice=slice, compaction=None, compacted=(), failed=(), stopped=None
            )

        context = repositories.context
        done = {group.group for group in compaction.groups}
        compacted: list[CompactedGroup] = []
        failed: list[ContextCompactionAttempt] = []
        stopped: str | None = None
        groups = compaction_groups(
            context.history(slice), since=compaction.since, through=compaction.through
        )

        for group in groups:
            if group in done:
                continue

            outcome = self._compacted(repositories, compaction, group, compactor)

            if isinstance(outcome, ContextCompactionAttempt):
                failed.append(repositories.context_compactions.record_attempt(outcome))

                if outcome.outcome is CompactionAttemptOutcome.REFUSED:
                    stopped = outcome.message

                    break

                continue

            compacted.append(outcome)
            compaction = repositories.context_compactions.record(
                compaction.model_copy(update={"groups": (*compaction.groups, outcome)})
            )

        if not failed and stopped is None:
            compaction = repositories.context_compactions.record(
                compaction.model_copy(
                    update={"finished_at": datetime.now(UTC), "revision": context.revision(slice)}
                )
            )

        return ContextCompactionPass(
            slice=slice,
            compaction=compaction,
            compacted=tuple(compacted),
            failed=tuple(failed),
            stopped=stopped,
        )

    def _compaction(
        self,
        repositories: Repositories,
        slice_id: str,
    ) -> ContextCompaction | None:
        """Return the compaction to carry on, a new one, or None when nothing was written since."""

        kept = repositories.context_compactions.compactions(slice_id)

        if kept and not kept[-1].finished:
            return kept[-1]

        since = (kept[-1].revision or kept[-1].through) if kept else 0
        through = repositories.context.revision(slice_id)

        if through <= since:
            return None

        try:
            started_by: str | None = str(self._author())
        except InvalidAuthorError:
            started_by = None

        return repositories.context_compactions.record(
            ContextCompaction(
                slice=slice_id,
                position=kept[-1].position + 1 if kept else 1,
                since=since,
                through=through,
                started_by=started_by,
                started_at=datetime.now(UTC),
            )
        )

    def _compacted(
        self,
        repositories: Repositories,
        compaction: ContextCompaction,
        group: CompactGroup,
        compactor: CompactorRevision,
    ) -> CompactedGroup | ContextCompactionAttempt:
        """Run the compactor on one group and apply its answer; return what it did, or why not."""

        now = datetime.now(UTC)
        context = repositories.context
        slice_id = compaction.slice
        attempt = 1 + sum(
            1
            for each in repositories.context_compactions.attempts(slice_id, compaction.position)
            if each.group == group
        )
        given = compact_input(
            context, slice_id, group, since=compaction.since, through=compaction.through
        )
        outcome = self._runs._invoke(
            compactor.workflow_id,
            input=given.model_dump(mode="json"),
            sensitivity=group.sensitivity,
            idempotency_key=(
                f"context-compact:{slice_id}:{compaction.position}:{compactor.workflow_id}:"
                f"{compactor.revision}:{_group_key(group)}:{attempt}"
            ),
        )
        association = (
            repositories.invocation_runs.get(outcome.invocation_id)
            if outcome.invocation_id is not None
            else None
        )
        run_id = association.run_id if association is not None else None

        def kept(kind: CompactionAttemptOutcome, message: str) -> ContextCompactionAttempt:
            return ContextCompactionAttempt(
                slice=slice_id,
                position=compaction.position,
                group=group,
                compactor=compactor,
                attempt=attempt,
                outcome=kind,
                message=message,
                invocation_id=outcome.invocation_id,
                run_id=run_id,
                at=now,
            )

        if outcome.status != "succeeded" or run_id is None:
            message = (
                outcome.error.message
                if outcome.error is not None
                else f"The compactor's invocation was {outcome.status}."
            )
            refused = run_id is not None and _refused_by_budget(repositories, run_id)

            return kept(
                CompactionAttemptOutcome.REFUSED if refused else CompactionAttemptOutcome.FAILED,
                message,
            )

        emitted = outcome.result if isinstance(outcome.result, dict) else {}

        try:
            answer = CompactOutput.model_validate(emitted.get(PRODUCTION_RESULT_EMISSION))
        except ValidationError as exc:
            return kept(CompactionAttemptOutcome.UNFIT, _first_error(exc))

        foreign = _foreign_keys(context, compaction, group, answer)

        if foreign is not None:
            return kept(CompactionAttemptOutcome.UNFIT, foreign)

        kept_keys = _apply(context, compaction, group, answer, run_id)

        return CompactedGroup(
            group=group,
            compactor=compactor,
            run_id=run_id,
            invocation_id=outcome.invocation_id,
            sets=tuple(change.key for change in answer.sets if change.key not in kept_keys),
            unsets=tuple(key for key in answer.unsets if key not in kept_keys),
            kept=kept_keys,
            reason=answer.reason,
            at=now,
        )

    def _named(
        self,
        repositories: Repositories,
        workflow_id: UUID | None,
    ) -> ContextCompactor:
        """Keep a naming or clearing by the author the instance records; say what is named."""

        try:
            set_by: str | None = str(self._author())
        except InvalidAuthorError:
            set_by = None

        try:
            repositories.context_workflows.record(
                ContextCompactorSetting(
                    workflow_id=workflow_id, set_by=set_by, set_at=datetime.now(UTC)
                )
            )
        except ContextCompactionConflictError as exc:
            raise ConflictError(str(exc)) from exc

        return _compactor(repositories)


def _compactor(
    repositories: Repositories,
) -> ContextCompactor:
    """Return what is named to compact the context, its revision in production, and its history."""

    workflows = repositories.context_workflows
    setting = workflows.current()
    state = (
        repositories.production_states.get(setting.workflow_id)
        if setting is not None and setting.workflow_id is not None
        else None
    )

    return ContextCompactor(
        setting=setting,
        production_revision=state.specification_revision if state is not None else None,
        history=workflows.history(),
    )


def _compactor_in_production(
    repositories: Repositories,
) -> CompactorRevision:
    """Return the compactor's revision in production, once it fits.

    Raises:
        NotFoundError: The context names no compactor.
        ConflictError: Its workflow is not in production, or its production
            revision does not fit a compactor.
    """

    setting = repositories.context_workflows.current()

    if setting is None or setting.workflow_id is None:
        raise NotFoundError("The context names no compactor.")

    workflow_id = setting.workflow_id
    state = repositories.production_states.get(workflow_id)

    if state is None or state.specification_revision is None:
        raise ConflictError(f"Compactor workflow {workflow_id} is not in production.")

    revision = state.specification_revision
    unfit = contract_violations(state.specification)

    if unfit:
        raise ConflictError(
            f"Compactor revision {revision} of workflow {workflow_id} does not fit a "
            f"compactor: {'; '.join(unfit)}."
        )

    return CompactorRevision(workflow_id=workflow_id, revision=revision)


def _group_key(
    group: CompactGroup,
) -> str:
    """Return a short name for a group, the same for the same group every time."""

    named = json.dumps(group.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    return hashlib.sha256(named.encode("utf-8")).hexdigest()[:16]


def _refused_by_budget(
    repositories: Repositories,
    run_id: UUID,
) -> bool:
    """Return whether a budget refused one of a run's steps."""

    run = repositories.runs.get(run_id)

    return run is not None and any(
        attempt.failure is not None
        and attempt.failure.exception_type == BudgetExceededError.__name__
        for step in run.steps
        for attempt in step.attempts
    )


def _first_error(
    error: ValidationError,
) -> str:
    """Return what a validation error found first, in one line."""

    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    said = str(first["msg"]).splitlines()[0].removeprefix("Value error, ")

    return f"{where}: {said}" if where else said


def _foreign_keys(
    context: ContextRepository,
    compaction: ContextCompaction,
    group: CompactGroup,
    answer: CompactOutput,
) -> str | None:
    """Return why an answer reaches outside its group, or None when it keeps to it.

    A key set must be the group's, or no value's at all, as the slice stood
    when the compaction started; a key unset must be the group's.
    """

    history = context.history(compaction.slice)
    standing = {value.key: value for value in values_at(history, compaction.through)}

    for change in answer.sets:
        found = standing.get(change.key)

        if found is not None and not group.holds(found):
            return f"Key {change.key!r} is filed in another group; a compactor keeps to its own."

    for key in answer.unsets:
        found = standing.get(key)

        if found is None or not group.holds(found):
            return f"Key {key!r} is no value of the group; a compactor unsets only its own."

    return None


def _apply(
    context: ContextRepository,
    compaction: ContextCompaction,
    group: CompactGroup,
    answer: CompactOutput,
    run_id: UUID,
) -> tuple[str, ...]:
    """Apply a compactor's answer as writes by its run; return the keys a later write kept.

    A key written since the compaction started, by anyone but this run, keeps
    that write. An answer whose run already wrote is not applied again.
    """

    later = [
        write for write in context.history(compaction.slice) if write.revision > compaction.through
    ]
    writer = ContextWriter.of_run(run_id)
    newer = {write.key for write in later if write.written_by.run_id != run_id}
    named = [change.key for change in answer.sets] + list(answer.unsets)
    kept = tuple(key for key in named if key in newer)

    if any(write.written_by.run_id == run_id for write in later):
        return kept

    now = datetime.now(UTC)

    for change in answer.sets:
        if change.key not in newer:
            context.set_value(
                compaction.slice,
                change.key,
                change.value,
                written_by=writer,
                written_at=now,
                compartments=group.compartments,
                sensitivity=group.sensitivity,
            )

    for key in answer.unsets:
        if key not in newer:
            context.unset_value(compaction.slice, key, written_by=writer, written_at=now)

    return kept


def _checked(
    slice_id: str,
    key: str | None = None,
) -> None:
    """Refuse a slice the context does not keep, or a key that is no key.

    Raises:
        InvalidArgumentError: Either is refused.
    """

    try:
        check_slice(slice_id)

        if key is not None:
            check_key(key)
    except ValueError as exc:
        raise InvalidArgumentError(str(exc)) from exc


def _writable(
    slice_id: str,
) -> None:
    """Refuse to write a tree's slice, which only its own steps write.

    Raises:
        InvalidArgumentError: The slice is a tree's.
    """

    if is_run_slice(slice_id):
        raise InvalidArgumentError(
            f"Slice {slice_id} is a run tree's, written only by its own steps."
        )


def _refusing(
    write: Callable[[], T],
) -> T:
    """Make a write, refusing what the context refuses as an invalid argument.

    Raises:
        InvalidArgumentError: The context refused the write.
    """

    try:
        return write()
    except ValidationError as exc:
        first = exc.errors()[0]

        raise InvalidArgumentError(
            str(first["msg"]).splitlines()[0].removeprefix("Value error, ")
        ) from exc
    except ValueError as exc:
        raise InvalidArgumentError(str(exc)) from exc


def _label(
    labels: Iterable[Sensitivity | None],
) -> Sensitivity | None:
    """Return the most sensitive of some labels, as data keeps it: None for internal."""

    return stored_sensitivity(most_sensitive(labels))


def _no_value(
    slice_id: str,
    key: str,
) -> str:
    """Return why a key with no value is not found."""

    return f"The context's slice {slice_id} holds no value for {key!r}."


__all__ = [
    "MutableContext",
]
