"""What an instance spent, through the service API (ADR 0132).

Spend is a ledger of model calls, each counted once: every kept run's,
production's, and its judges'. A report groups it into periods in a time
zone, billed and estimated apart, and is the `read_spend` action (ADR
0127). `azathoth spend` prints it, and `spend_csv` writes it for a
spreadsheet.

Each call not billed is also priced again at the price in effect when it
ran: its provider's own as last observed by then, else the prices
document's. A report says what that comes to wherever it differs from
what the calls recorded.
"""

import csv
import io
from datetime import datetime
from pathlib import Path
from typing import Final
from uuid import UUID

from azathoth.api.browsing import RepositoriesAccess
from azathoth.api.errors import (
    InvalidArgumentError,
    NotFoundError,
    ProviderConfigurationError,
)
from azathoth.api.models import SpendGroup, SpendPeriod, SpendReport
from azathoth.api.providers import ProviderSettings
from azathoth.persistence.repositories import Repositories
from azathoth.providers import (
    MODEL_PRICES_VARIABLE,
    ModelPrices,
    PriceHistory,
    ProviderSetupError,
    load_model_prices,
)
from azathoth.workflows import (
    SpendEntry,
    SpendReportError,
    spend_ledger,
    spend_report,
)


def instance_prices(
    providers: ProviderSettings,
) -> ModelPrices | None:
    """Return the prices document the settings name, or None when they name none.

    Raises:
        ProviderConfigurationError: The document cannot be used.
    """

    named = providers.provider_environment().get(MODEL_PRICES_VARIABLE, "").strip()

    if not named:
        return None

    try:
        return load_model_prices(Path(named).expanduser())
    except ProviderSetupError as exc:
        raise ProviderConfigurationError(str(exc)) from exc


def instance_ledger(
    repositories: Repositories,
    prices: ModelPrices | None = None,
) -> tuple[SpendEntry, ...]:
    """Return every model call an instance's kept runs and judges made, in the order they ended.

    Each call not billed is priced again at the price in effect when it ran,
    from the instance's provider observations and `prices`.
    """

    history = PriceHistory(observations=repositories.provider_observations, prices=prices)

    return spend_ledger(
        runs=repositories.runs.runs(),
        children_of=repositories.run_children.children_of,
        production_run_ids=frozenset(
            association.run_id for association in repositories.invocation_runs.associations()
        ),
        evaluations=repositories.run_evaluations.evaluations(),
        price_at=history.price_at,
    )


SPEND_CSV_COLUMNS: Final = (
    "period_start",
    "period_end",
    "group",
    "label",
    "billed_usd",
    "estimated_usd",
    "calls",
    "unpriced_calls",
    "estimated_then_usd",
    "unpriced_then_calls",
)
"""The header of a spend report written as CSV, in order.

The last two are empty where the price then is what the calls recorded.
"""


def spend_csv(report: SpendReport) -> str:
    """Return a spend report as CSV: a header, then a row for each group in each period.

    It is RFC 4180, each line ending in CRLF and any field holding a comma,
    a quote or a line break quoted. Times are ISO 8601 with their offsets,
    and amounts unrounded, so a spreadsheet adds them exactly. A period
    nothing was spent in is one row with no group, so it is never left out.
    """

    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\r\n")
    writer.writerow(SPEND_CSV_COLUMNS)

    for period in report.periods:
        start, end = period.start.isoformat(), period.end.isoformat()

        if not period.groups:
            writer.writerow((start, end, "", "", 0.0, 0.0, 0, 0, "", ""))

        for group in period.groups:
            writer.writerow(
                (
                    start,
                    end,
                    group.key,
                    group.label,
                    repr(group.billed_usd),
                    repr(group.estimated_usd),
                    group.calls,
                    group.unpriced_calls,
                    "" if group.estimated_then_usd is None else repr(group.estimated_then_usd),
                    "" if group.unpriced_then_calls is None else group.unpriced_then_calls,
                )
            )

    return text.getvalue()


def spend_command(
    *,
    since: datetime,
    until: datetime,
    period: SpendPeriod,
    group: SpendGroup,
    time_zone: str,
    workflow_id: UUID | None,
    agent_id: UUID | None = None,
) -> str:
    """Return the `azathoth spend` command that prints a report."""

    command = (
        f"azathoth spend --since {since.isoformat()} --until {until.isoformat()}"
        f" --by {period} --group {group} --time-zone {time_zone}"
    )

    if workflow_id is not None:
        command = f"{command} --workflow {workflow_id}"

    return command if agent_id is None else f"{command} --agent {agent_id}"


class Spend:
    """What an instance spent, and when."""

    def __init__(
        self,
        repositories: RepositoriesAccess,
        providers: ProviderSettings | None = None,
    ) -> None:
        """Read spend from the runs and evaluations `repositories` keep.

        The prices document `providers` names, when it names one, prices
        the calls their providers did not.
        """

        self._repositories = repositories
        self._providers = providers if providers is not None else ProviderSettings()

    def report(
        self,
        *,
        since: datetime,
        until: datetime,
        period: SpendPeriod = "day",
        group: SpendGroup = "workflow",
        time_zone: str = "UTC",
        workflow_id: UUID | None = None,
        agent_id: UUID | None = None,
    ) -> SpendReport:
        """Return what was spent from `since` up to `until`, by period, in `time_zone`.

        Each period holds its spend by `group`: each workflow, model,
        provider or source. Only `workflow_id`'s calls are counted when it
        is named, and only those of trees acting for `agent_id` when it is
        named (ADR 0175). It is the `read_spend` action (ADR 0132).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: A time says no offset, `since` is after
                `until`, the period or grouping is not one listed, or the
                time zone is not one.
            NotFoundError: `workflow_id` is neither configured nor made any
                call, or no agent has the ID `agent_id`.
            ProviderConfigurationError: The prices document named cannot be
                used.
        """

        repositories = self._repositories()
        entries = instance_ledger(repositories, instance_prices(self._providers))

        if (
            workflow_id is not None
            and repositories.workflows.get(workflow_id) is None
            and not any(entry.workflow_id == workflow_id for entry in entries)
        ):
            raise NotFoundError(f"Workflow {workflow_id} is not configured.")

        if agent_id is not None and repositories.agents.agent(agent_id) is None:
            raise NotFoundError(f"No agent has ID {agent_id}.")

        try:
            report = spend_report(
                entries,
                since=since,
                until=until,
                period=period,
                group=group,
                time_zone=time_zone,
                workflow_id=workflow_id,
                agent_id=agent_id,
            )
        except SpendReportError as exc:
            raise InvalidArgumentError(str(exc)) from exc

        return SpendReport.model_validate(
            {
                **report.model_dump(),
                "command": spend_command(
                    since=report.since,
                    until=report.until,
                    period=report.period,
                    group=report.group,
                    time_zone=report.time_zone,
                    workflow_id=workflow_id,
                    agent_id=agent_id,
                ),
            }
        )


__all__ = [
    "SPEND_CSV_COLUMNS",
    "Spend",
    "instance_ledger",
    "instance_prices",
    "spend_command",
    "spend_csv",
]
