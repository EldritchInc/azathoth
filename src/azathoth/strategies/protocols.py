"""Protocols implemented by executable Azathoth strategies."""

from typing import Protocol, runtime_checkable

from azathoth.context import Context
from azathoth.strategies.models import StrategyMetadata, StrategyOutcome


class Strategy(Protocol):
    """An executable operation that can act on structured context."""

    @property
    def metadata(self) -> StrategyMetadata:
        """Return stable identifying metadata for this strategy."""

        ...

    async def run(self, context: Context) -> StrategyOutcome:
        """Execute the strategy against the supplied context."""

        ...


@runtime_checkable
class ReadsContext(Protocol):
    """A strategy that declares what it reads from the run's context by name (ADR 0162).

    A step reads from named steps through its bound inputs, and from the
    run's context by an event's name. `context_reads` names the event types
    the strategy reads that way: it is given the latest event of each, beside
    the run's initial context and its bound inputs.
    """

    @property
    def context_reads(self) -> frozenset[str]:
        """Return the event types this strategy reads from the run's context by name."""

        ...


def context_reads(
    strategy: object,
) -> frozenset[str]:
    """Return the event types a strategy reads from the run's context by name.

    A strategy that declares nothing reads nothing by name.
    """

    if isinstance(strategy, ReadsContext):
        return frozenset(strategy.context_reads)

    return frozenset()


@runtime_checkable
class ReplayableStrategy(Strategy, Protocol):
    """A strategy that asks a model, and can name its call's replay key before asking (ADR 0153)."""

    def replay_key(self, context: Context) -> str | None:
        """Return the key the model's answer would be kept under, without asking it.

        It is the key the answer's metrics would name, or None when no model
        is bound. Rendering what would be asked may raise as running would.
        """

        ...
