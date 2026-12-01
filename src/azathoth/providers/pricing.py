"""Pricing a model call from its catalog price."""

from typing import Final

from azathoth.providers.models import ModelPricing

TOKENS_PER_MILLION: Final = 1_000_000
"""Catalog prices are per million tokens."""


def estimated_cost(
    pricing: ModelPricing | None,
    *,
    prompt_tokens: int,
    completion_tokens: int,
    cached_prompt_tokens: int = 0,
) -> float | None:
    """Return a call's cost at its model's catalog price, or None when it is not priced.

    `prompt_tokens` counts every prompt token, `cached_prompt_tokens` those
    of them the provider read from its prompt cache. Cached tokens cost the
    cached rate when the price has one, and the full input rate otherwise.
    An unpriced call's cost is unknown, never free.

    Raises:
        ValueError: More tokens are cached than the prompt has.
    """

    if cached_prompt_tokens > prompt_tokens:
        raise ValueError("A call cannot have more cached prompt tokens than prompt tokens.")

    if pricing is None:
        return None

    cached_rate = pricing.cached_input_usd_per_million_tokens

    if cached_rate is None:
        cached_rate = pricing.input_usd_per_million_tokens

    return (
        (prompt_tokens - cached_prompt_tokens) * pricing.input_usd_per_million_tokens
        + cached_prompt_tokens * cached_rate
        + completion_tokens * pricing.output_usd_per_million_tokens
    ) / TOKENS_PER_MILLION


__all__ = [
    "TOKENS_PER_MILLION",
    "estimated_cost",
]
