"""What a provider said when it refused a model request.

A refused request, or a refused listing of a provider's models, says its
status, and the provider's own message beside it,
so a person learns why: OpenAI, for one, answers a chat completion that names
a model it serves only through its Responses API with a 404 that says so. The
message is put on one line and cut short. A message that quotes what was sent
is withheld, so a prompt never reaches an error, a run's evidence or a log
through it.
"""

from collections.abc import Iterator
from typing import Any, Final

import httpx

MESSAGE_LIMIT: Final = 300
"""How many characters of a provider's message are repeated, at most."""

QUOTED_WINDOW: Final = 32
"""How many characters in a row a message may share with what was sent before it is withheld."""

WITHHELD: Final = " The provider's message is withheld: it quotes the request."
"""What an error says in place of a message that quotes the request."""


def refusal_message(
    response: httpx.Response,
    *,
    sent: object,
) -> str:
    """Return what the provider said, to follow a refused request's error, or nothing.

    `sent` is the request's JSON body. The message is read from where
    OpenAI-shaped, Anthropic and Google APIs put it, and nothing is returned
    when the body names none.
    """

    message = _message(response)

    if message is None:
        return ""

    if _quotes(message, sent):
        return WITHHELD

    if len(message) > MESSAGE_LIMIT:
        message = message[: MESSAGE_LIMIT - 1].rstrip() + "…"

    return f' The provider said: "{message}"'


def discovery_failure(
    provider: str,
    exc: httpx.HTTPError,
) -> str:
    """Return why listing a provider's models failed, for its `ModelDiscoveryError`.

    A refused listing names its status and what the provider said; one that
    never reached the provider names how it failed, by the error's type, which
    holds nothing the request carried. A message that repeats the request's
    address or any of its headers, its key among them, is withheld.
    """

    if isinstance(exc, httpx.HTTPStatusError):
        request = exc.request
        sent = [str(request.url), *request.headers.values()]

        return (
            f"{provider} model discovery request failed with status "
            f"{exc.response.status_code}.{refusal_message(exc.response, sent=sent)}"
        )

    return f"{provider} model discovery request failed: {type(exc).__name__}."


def _message(
    response: httpx.Response,
) -> str | None:
    """Return a refusal's message on one line, or None when it names none."""

    try:
        body: Any = response.json()
    except ValueError:
        return None

    if isinstance(body, list) and body:
        body = body[0]

    if not isinstance(body, dict):
        return None

    error = body.get("error")
    candidate = (
        error.get("message")
        if isinstance(error, dict)
        else error
        if isinstance(error, str)
        else body.get("message")
    )

    if not isinstance(candidate, str):
        return None

    message = " ".join(candidate.split())

    return message or None


def _quotes(
    message: str,
    sent: object,
) -> bool:
    """Return whether a message repeats any run of `QUOTED_WINDOW` characters of what was sent."""

    texts = [text for text in _texts(sent) if len(text) >= QUOTED_WINDOW]

    if not texts:
        return False

    flattened = [" ".join(text.split()) for text in texts]

    return any(
        message[start : start + QUOTED_WINDOW] in text
        for start in range(max(len(message) - QUOTED_WINDOW + 1, 0))
        for text in flattened
    )


def _texts(
    value: object,
) -> Iterator[str]:
    """Yield every string in a JSON value."""

    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _texts(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _texts(item)


__all__ = [
    "MESSAGE_LIMIT",
    "QUOTED_WINDOW",
    "WITHHELD",
    "discovery_failure",
    "refusal_message",
]
