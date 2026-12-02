"""Protocols implemented by language model providers."""

from typing import Protocol, runtime_checkable

from azathoth.providers.models import ModelEffort, ModelResponse, Prompt


class LanguageModel(Protocol):
    """A service capable of completing language model prompts."""

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Complete a rendered prompt."""

        ...


@runtime_checkable
class EffortLanguageModel(Protocol):
    """A language model that can be asked for an effort (ADR 0152)."""

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Complete a rendered prompt."""

        ...

    def at_effort(
        self,
        effort: ModelEffort,
    ) -> LanguageModel:
        """Return the model asked for an effort on every prompt it completes."""

        ...
