"""Rendering which model providers an instance reaches (ADR 0154)."""

from azathoth import api


def render_provider_statuses(
    providers: tuple[api.ProviderStatus, ...],
) -> str:
    """Render each provider: whether it is on, the variables it reads, and its guide.

    Names are aligned, so whether each is on reads down one column. No
    variable's value is ever shown, since none is given.
    """

    width = max((len(provider.name) for provider in providers), default=0)
    blocks = []

    for provider in providers:
        lines = [
            f"{provider.name.ljust(width)}  {'on' if provider.enabled else 'off'}",
            f"  Variables: {', '.join(provider.variables)}",
        ]

        if provider.guide is not None:
            lines.append(f"  Guide: {provider.guide}")

        blocks.append("\n".join(lines))

    return "\n\n".join(blocks)


__all__ = ["render_provider_statuses"]
