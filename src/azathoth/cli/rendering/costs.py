"""A step's cost as a run report says it: billed or estimated, never one for the other (ADR 0132).

`workflow run` renders a kept run and `run show` the service API's view of
one, and both name a step's cost by how it is known, the way `azathoth
spend` totals it: billed when the provider reported what it charged,
estimated when Azathoth priced it.

A step that called no model, such as a tool's, costs nothing Azathoth
knows of, and its report names no cost: a tool's own charges, such as an
MCP server's, are its server's to report. Only when it started child runs
that cost something, as `run_workflow` does, does its report name what they
cost, together.
"""

from azathoth.costs import CostBasis

UNKNOWN_BASIS_NOTE = "(how it is known was not recorded)"
"""What follows a model call's cost nothing says the basis of."""

CHILD_RUNS_NOTE = "(billed and estimated together; `azathoth spend` keeps them apart)"
"""What follows the cost of the child runs a step started, whose costs are summed."""


def render_cost_line(
    cost_usd: float,
    basis: CostBasis | None,
) -> str:
    """Return the line naming a model call's cost by how it is known.

    A cost with no basis is said as a cost, without calling it billed or
    estimated.
    """

    dollars = f"${cost_usd:.6f}"

    if basis == "billed":
        return f"Billed Cost: {dollars}"

    if basis == "estimated":
        return f"Estimated Cost: {dollars}"

    return f"Cost: {dollars} {UNKNOWN_BASIS_NOTE}"


def render_step_cost_lines(
    provider: str | None,
    model: str | None,
    cost_usd: float | None,
    basis: CostBasis | None,
) -> list[str]:
    """Return the lines naming what a step cost, if it cost anything Azathoth knows of.

    A step that named a provider or a model called one, and is the kind
    `azathoth spend` counts: its cost is named by how it is known. A step
    that called no model names a cost only for the child runs it started.
    """

    if cost_usd is None:
        return []

    if provider is not None or model is not None:
        return [render_cost_line(cost_usd, basis)]

    if cost_usd == 0:
        return []

    return [f"Child Runs Cost: ${cost_usd:.6f} {CHILD_RUNS_NOTE}"]


__all__ = [
    "CHILD_RUNS_NOTE",
    "UNKNOWN_BASIS_NOTE",
    "render_cost_line",
    "render_step_cost_lines",
]
