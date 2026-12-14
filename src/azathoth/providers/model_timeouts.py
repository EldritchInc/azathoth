"""How long Azathoth waits for a hosted provider: for a model's answer, and for its model list.

A model that thinks before it answers can take minutes, so every hosted
provider waits `HOSTED_MODEL_TIMEOUT_SECONDS` for one call, unless
`AZATHOTH_MODEL_TIMEOUT_SECONDS` says otherwise. Listing a provider's
models never waits longer than `DISCOVERY_TIMEOUT_SECONDS`, however long a
call may take, so `azathoth model list` stays quick. A server on your own
hardware keeps the timeout its local models document gives it.
"""

import math
from collections.abc import Mapping
from typing import Final

from azathoth.providers.exceptions import ProviderSetupError

MODEL_TIMEOUT_VARIABLE: Final = "AZATHOTH_MODEL_TIMEOUT_SECONDS"
"""The variable that sets how many seconds a hosted provider's model call may take."""

HOSTED_MODEL_TIMEOUT_SECONDS: Final = 600.0
"""How long a hosted provider's model call may take when the variable is not set."""

DISCOVERY_TIMEOUT_SECONDS: Final = 30.0
"""The longest a hosted provider's model listing may take."""


class ModelTimeoutError(ProviderSetupError, ValueError):
    """Raised when `AZATHOTH_MODEL_TIMEOUT_SECONDS` is not a number of seconds above zero."""


def model_timeout_seconds(
    environment: Mapping[str, str],
) -> float:
    """Return how many seconds a hosted provider's model call may take.

    It is `AZATHOTH_MODEL_TIMEOUT_SECONDS` when that is set, and
    `HOSTED_MODEL_TIMEOUT_SECONDS` when it is not, or is blank.

    Raises:
        ModelTimeoutError: The variable is set to anything but a finite
            number of seconds above zero.
    """

    given = environment.get(MODEL_TIMEOUT_VARIABLE, "").strip()

    if not given:
        return HOSTED_MODEL_TIMEOUT_SECONDS

    try:
        seconds = float(given)
    except ValueError:
        seconds = math.nan

    if not math.isfinite(seconds) or seconds <= 0:
        raise ModelTimeoutError(
            f"{MODEL_TIMEOUT_VARIABLE} must be a number of seconds above 0, not {given!r}."
        )

    return seconds


def discovery_timeout_seconds(
    timeout_seconds: float,
) -> float:
    """Return how long listing a provider's models may take, given how long a call may."""

    return min(timeout_seconds, DISCOVERY_TIMEOUT_SECONDS)


__all__ = [
    "DISCOVERY_TIMEOUT_SECONDS",
    "HOSTED_MODEL_TIMEOUT_SECONDS",
    "MODEL_TIMEOUT_VARIABLE",
    "ModelTimeoutError",
    "discovery_timeout_seconds",
    "model_timeout_seconds",
]
