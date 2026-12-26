"""The caps an operator sets on what an instance spends, through the service API (ADR 0164).

A budget caps one run's tree, by default or for one workflow's runs, or
everything the instance spends in a UTC day, week or month. Each is kept
with who set it and when. Reading them is the `read_spend` action, and
setting or clearing one, or the output allowance, is `set_budget` (ADR
0127). `azathoth budget` shows and sets them.
"""

import math
from uuid import UUID

from azathoth.api.authorship import AuthorAccess, author_view
from azathoth.api.browsing import RepositoriesAccess
from azathoth.api.errors import InvalidArgumentError, NotFoundError
from azathoth.api.models import Budget, Budgets, BudgetScope
from azathoth.budgets import BUDGET_SCOPES
from azathoth.budgets import Budget as KeptBudget
from azathoth.persistence.repositories import Repositories


class Budgeting:
    """Read and set the caps on what an instance spends (ADR 0164)."""

    def __init__(
        self,
        repositories: RepositoriesAccess,
        author: AuthorAccess,
    ) -> None:
        """Keep the caps in the database `repositories` opens, set by `author`."""

        self._repositories = repositories
        self._author = author

    def list(
        self,
    ) -> Budgets:
        """Return every budget, and the output allowance, as `azathoth budget show` prints them.

        It is the `read_spend` action (ADR 0164).

        Raises:
            InstanceClosedError: The instance was closed.
        """

        return _budgets(self._repositories())

    def set(
        self,
        scope: BudgetScope,
        limit_usd: float,
        *,
        workflow_id: UUID | None = None,
        agent_id: UUID | None = None,
    ) -> Budgets:
        """Set one budget, as `azathoth budget set` does, replacing any of its scope and workflow.

        `scope` is `run`, which caps a run's tree, or `day`, `week` or
        `month`, which cap everything the instance spends in that UTC
        calendar period. A budget per run that names `workflow_id` caps that
        workflow's runs in place of the one that names none. A budget per
        day, week or month that names `agent_id` caps what the runs acting
        for that agent spend in the period, beside the instance's, and
        stands after the agent is ended (ADR 0175). Who sets it, as the
        author the instance records, and when, are recorded.

        It is the `set_budget` action (ADR 0164).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The scope is not one listed, the amount is
                negative or not finite, a budget per day, week or month
                names a workflow, or a budget per run an agent.
            InvalidAuthorError: Who is setting it could not be told.
            NotFoundError: `workflow_id` is not configured, or no agent has
                the ID `agent_id`.
        """

        _require_scope(scope, workflow_id, agent_id)

        if isinstance(limit_usd, bool) or not math.isfinite(limit_usd) or limit_usd < 0:
            raise InvalidArgumentError(
                f"A budget is an amount of US dollars of 0 or more, not {limit_usd!r}."
            )

        repositories = self._repositories()

        if workflow_id is not None and repositories.workflows.get(workflow_id) is None:
            raise NotFoundError(f"Workflow {workflow_id} is not configured.")

        if agent_id is not None and repositories.agents.agent(agent_id) is None:
            raise NotFoundError(f"No agent has ID {agent_id}.")

        repositories.budgets.set_budget(
            scope,
            float(limit_usd),
            workflow_id=workflow_id,
            agent_id=agent_id,
            author=self._author(),
        )

        return _budgets(repositories)

    def clear(
        self,
        scope: BudgetScope,
        *,
        workflow_id: UUID | None = None,
        agent_id: UUID | None = None,
    ) -> Budgets:
        """Clear one budget, as `azathoth budget clear` does; return every budget that stands.

        It is the `set_budget` action (ADR 0164).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The scope is not one listed, a budget per
                day, week or month names a workflow, or a budget per run an
                agent.
            NotFoundError: No such budget is set.
        """

        _require_scope(scope, workflow_id, agent_id)

        repositories = self._repositories()

        if not repositories.budgets.clear_budget(scope, workflow_id=workflow_id, agent_id=agent_id):
            raise NotFoundError(f"No budget {budget_named(scope, workflow_id, agent_id)} is set.")

        return _budgets(repositories)

    def set_output_allowance(
        self,
        tokens: int | None,
    ) -> Budgets:
        """Set the output tokens a call is taken to be able to cost before it is asked.

        None returns it to the default, 4,096 tokens. A reply's length cannot
        yet be capped, so a reply longer than the allowance may cost more
        than a budget was told it would. Who sets it, and when, are recorded.

        It is the `set_budget` action (ADR 0164).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The tokens are not a positive whole number.
            InvalidAuthorError: Who is setting it could not be told.
        """

        if tokens is not None and (isinstance(tokens, bool) or not isinstance(tokens, int)):
            raise InvalidArgumentError(
                f"An output allowance is a number of tokens, not {tokens!r}."
            )

        if tokens is not None and tokens < 1:
            raise InvalidArgumentError(f"An output allowance is at least 1 token, not {tokens}.")

        repositories = self._repositories()
        repositories.budgets.set_output_allowance(
            tokens, author=None if tokens is None else self._author()
        )

        return _budgets(repositories)


def budget_named(
    scope: str,
    workflow_id: UUID | None = None,
    agent_id: UUID | None = None,
) -> str:
    """Return how a budget is named: `per day`, `per run of workflow <ID>`, or an agent's.

    An agent's budget is named `per day of agent <ID>` (ADR 0175).
    """

    if agent_id is not None:
        return f"per {scope} of agent {agent_id}"

    return f"per {scope}" if workflow_id is None else f"per {scope} of workflow {workflow_id}"


def _require_scope(
    scope: str,
    workflow_id: UUID | None,
    agent_id: UUID | None = None,
) -> None:
    """Refuse a scope not listed, a workflow named not per run, and an agent named per run.

    Raises:
        InvalidArgumentError: The scope is not listed, or names a workflow or
            an agent it cannot.
    """

    if scope not in BUDGET_SCOPES:
        raise InvalidArgumentError(f"A budget is per run, day, week or month, not {scope!r}.")

    if workflow_id is not None and scope != "run":
        raise InvalidArgumentError("Only a budget per run names a workflow.")

    if agent_id is not None and scope == "run":
        raise InvalidArgumentError("Only a budget per day, week or month names an agent.")


def _budget(
    budget: KeptBudget,
) -> Budget:
    """Return the API's view of one budget."""

    return Budget(
        scope=budget.scope,
        workflow_id=budget.workflow_id,
        agent_id=budget.agent_id,
        limit_usd=budget.limit_usd,
        set_by=author_view(budget.author),
        set_at=budget.set_at,
    )


def _budgets(
    repositories: Repositories,
) -> Budgets:
    """Return the API's view of every budget and the output allowance."""

    allowance = repositories.budgets.output_allowance()

    return Budgets(
        budgets=tuple(_budget(budget) for budget in repositories.budgets.budgets()),
        output_allowance_tokens=allowance.tokens,
        output_allowance_set_by=author_view(allowance.author),
        output_allowance_set_at=allowance.set_at,
    )


__all__ = [
    "Budgeting",
]
