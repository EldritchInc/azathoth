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
    cache_write_prompt_tokens: int = 0,
) -> float | None:
    """Return a call's cost at its model's catalog price, or None when it is not priced.

    `prompt_tokens` counts every prompt token; `cached_prompt_tokens` those
    of them the provider read from its prompt cache, and
    `cache_write_prompt_tokens` those it wrote there. Each costs its own rate
    when the price has one, and the full input rate otherwise (ADR 0146). An
    unpriced call's cost is unknown, never free.

    Raises:
        ValueError: More tokens are cached or written than the prompt has.
    """

    if cached_prompt_tokens + cache_write_prompt_tokens > prompt_tokens:
        raise ValueError(
            "A call cannot have more cached or written prompt tokens than prompt tokens."
        )

    if pricing is None:
        return None

    input_rate = pricing.input_usd_per_million_tokens
    cached_rate = pricing.cached_input_usd_per_million_tokens
    write_rate = pricing.cache_write_input_usd_per_million_tokens
    plain = prompt_tokens - cached_prompt_tokens - cache_write_prompt_tokens

    return (
        plain * input_rate
        + cached_prompt_tokens * (input_rate if cached_rate is None else cached_rate)
        + cache_write_prompt_tokens * (input_rate if write_rate is None else write_rate)
        + completion_tokens * pricing.output_usd_per_million_tokens
    ) / TOKENS_PER_MILLION


__all__ = [
    "TOKENS_PER_MILLION",
    "estimated_cost",
]
