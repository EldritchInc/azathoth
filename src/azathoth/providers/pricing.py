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
) -> float | None:
    """Return a call's cost at its model's catalog price, or None when it is not priced.

    An unpriced call's cost is unknown, never free.
    """

    if pricing is None:
        return None

    return (
        prompt_tokens * pricing.input_usd_per_million_tokens
        + completion_tokens * pricing.output_usd_per_million_tokens
    ) / TOKENS_PER_MILLION


__all__ = [
    "TOKENS_PER_MILLION",
    "estimated_cost",
]
