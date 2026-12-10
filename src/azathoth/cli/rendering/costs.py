"""A step's cost as a run report says it: billed or estimated, never one for the other (ADR 0132).

`workflow run` renders a kept run and `run show` the service API's view of
one, and both name a step's cost by how it is known, the way `azathoth
spend` totals it: billed when the provider reported what it charged,
estimated when Azathoth priced it.
"""

from azathoth.costs import CostBasis

UNKNOWN_BASIS_NOTE = "(how it is known was not recorded)"
"""What follows a cost nothing says the basis of: no basis, and no provider to read one from."""


def render_cost_line(
    cost_usd: float,
    basis: CostBasis | None,
) -> str:
    """Return the line naming a step's cost by how it is known.

    A cost with no basis is said as a cost, without calling it billed or
    estimated.
    """

    dollars = f"${cost_usd:.6f}"

    if basis == "billed":
        return f"Billed Cost: {dollars}"

    if basis == "estimated":
        return f"Estimated Cost: {dollars}"

    return f"Cost: {dollars} {UNKNOWN_BASIS_NOTE}"


__all__ = [
    "UNKNOWN_BASIS_NOTE",
    "render_cost_line",
]
