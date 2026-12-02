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
class ReplayableStrategy(Strategy, Protocol):
    """A strategy that asks a model, and can name its call's replay key before asking (ADR 0153)."""

    def replay_key(self, context: Context) -> str | None:
        """Return the key the model's answer would be kept under, without asking it.

        It is the key the answer's metrics would name, or None when no model
        is bound. Rendering what would be asked may raise as running would.
        """

        ...
