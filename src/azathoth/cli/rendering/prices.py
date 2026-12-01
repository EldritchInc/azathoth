"""How the command line shows a model's price (ADR 0145)."""

from typing import Final

FREE_AT_THE_MARGIN_TEXT: Final = "free at the margin"
"""How a declared price of zero is shown: a price, not an unknown one."""


def price_text(
    usd_per_million_tokens: float,
) -> str:
    """Return one price per million tokens as the command line shows it.

    A price of zero is free at the margin: the model's hardware is paid for,
    and a call costs nothing more.
    """

    if usd_per_million_tokens == 0:
        return FREE_AT_THE_MARGIN_TEXT

    return f"${usd_per_million_tokens:.6f} per million tokens"


__all__ = [
    "FREE_AT_THE_MARGIN_TEXT",
    "price_text",
]
