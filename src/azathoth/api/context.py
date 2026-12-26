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
matters (ADR 0176). Reading what is named is `read_context`; naming it or
clearing it is `compact_context`, an action of high privilege.
"""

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
from azathoth.api.models import ContextCompactor, ContextHistory, ContextValues
from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    ContextCompactionConflictError,
    ContextCompactorSetting,
    ContextValue,
    ContextWrite,
    ContextWriter,
    agent_of,
    check_key,
    check_slice,
    is_run_slice,
)
from azathoth.mutable_context.contracts import contract_violations
from azathoth.persistence.repositories import Repositories
from azathoth.sensitivity import Sensitivity, most_sensitive, stored_sensitivity
from azathoth.wiki import EVERYONE_COMPARTMENT

T = TypeVar("T")


class MutableContext:
    """Read and write an instance's mutable context (ADR 0172)."""

    def __init__(
        self,
        repositories: RepositoriesAccess,
        author: AuthorAccess,
    ) -> None:
        """Keep the context in the database `repositories` opens, written by `author`."""

        self._repositories = repositories
        self._author = author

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
