"""Extraction outputs: what a tool extracted, checked and kept (ADRs 0114, 0168).

An implementation with content inputs may name one of its outputs its
extraction output. The engine requires that output to be a segmented text
(ADR 0113) of one of the contents the tool was given, under the media type
it was given and the tool's own name. It keeps the text in the content store,
records it as a resource of the step, and replaces the output with a handle
naming it. A tool never writes the content store itself.

An implementation may instead, or as well, name one of its inputs its
extraction source (ADR 0168). Its extraction may then be of the value it was
given there: the engine works out the value's bytes itself, a string's UTF-8
bytes or any other value's canonical JSON, requires the extraction's source
digest to be theirs, and keeps those bytes beside the extraction.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from pydantic import JsonValue, ValidationError

from azathoth.citations import SegmentedText
from azathoth.inputs import ContentStore, content_bytes_digest
from azathoth.strategies import StrategyResourceBinding
from azathoth.tools.exceptions import ToolExecutionError
from azathoth.tools.implementation import ToolImplementation

EXTRACTION_RESOURCE_KIND: Final = "extraction"
"""The kind of resource a step records each kept extraction as."""

JSON_MEDIA_TYPE: Final = "application/json"
"""The media type a value's canonical JSON, or a string holding JSON, is extracted as."""

TEXT_MEDIA_TYPE_PREFIX: Final = "text/"
"""The prefix of the media types a string may be extracted as, besides JSON."""


class ExtractionOutputError(ToolExecutionError):
    """Raised when a tool's extraction output cannot be kept."""


@dataclass(frozen=True)
class ValueSource:
    """The value a tool was given under its extraction source, as the engine keeps it."""

    name: str
    data: bytes
    digest: str
    text: bool

    def accepts(
        self,
        media_type: str,
    ) -> bool:
        """Return whether an extraction of this value may be under one media type."""

        if media_type == JSON_MEDIA_TYPE:
            return True

        return self.text and media_type.startswith(TEXT_MEDIA_TYPE_PREFIX)


def value_source(
    implementation: ToolImplementation,
    given: Mapping[str, JsonValue],
    *,
    tool: str,
) -> ValueSource | None:
    """Return the value a tool extracts from, as bytes and their digest, if it names one.

    A string is its UTF-8 bytes; any other value is its canonical JSON: keys
    sorted, no insignificant whitespace, nothing escaped, in UTF-8.

    Raises:
        ExtractionOutputError: The tool was given no value under its
            extraction source.
    """

    name = implementation.extraction_source

    if name is None:
        return None

    if name not in given:
        raise ExtractionOutputError(
            f"Tool {tool} extracts from its {name!r} input, but was given no such input."
        )

    value = given[name]
    text = isinstance(value, str)
    data = (
        value.encode("utf-8")
        if isinstance(value, str)
        else json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("utf-8")
    )

    return ValueSource(name=name, data=data, digest=content_bytes_digest(data), text=text)


def keep_extraction(
    implementation: ToolImplementation,
    output: JsonValue,
    *,
    tool: str,
    given: Mapping[str, JsonValue],
    store: ContentStore,
) -> tuple[JsonValue, StrategyResourceBinding]:
    """Check, keep and record a tool's extraction; return its output and the record.

    `given` holds the inputs the tool was given, each content input as the
    file it was written to. The extraction output is replaced by the handle
    of the kept extraction; the rest of the output is unchanged. An
    extraction of the value given under the extraction source keeps that
    value's bytes too, and its record names the input (ADR 0168).

    Raises:
        ValueError: The implementation names no extraction output.
        ExtractionOutputError: The output holds no extraction, or one that is
            not a segmented text, names another tool, or is of content the
            tool was not given, or not under the media type it was given; or
            the tool was given no value under its extraction source.
    """

    name = implementation.extraction_output

    if name is None:
        raise ValueError(f"Tool {tool} names no extraction output.")

    value = value_source(implementation, given, tool=tool)

    if not isinstance(output, dict) or name not in output:
        raise ExtractionOutputError(f"Tool {tool} returned no extraction output {name!r}.")

    try:
        segmented = SegmentedText.model_validate(output[name])
    except ValidationError as exc:
        raise ExtractionOutputError(
            f"Tool {tool} returned an extraction that is not a segmented text: {exc}"
        ) from exc

    if segmented.tool != tool:
        raise ExtractionOutputError(
            f"Tool {tool} returned an extraction that names the tool {segmented.tool}."
        )

    media_types = _given_content(implementation, given)
    source = segmented.source_digest
    attributes: dict[str, JsonValue] = {}

    if value is not None and value.digest == source:
        if not value.accepts(segmented.media_type):
            kind = (
                "text is extracted as application/json or a text/* type"
                if value.text
                else "a JSON value is extracted as application/json"
            )

            raise ExtractionOutputError(
                f"Tool {tool} returned an extraction of its {value.name!r} input as "
                f"{segmented.media_type}; {kind}."
            )

        store.put(value.data)
        attributes["source_input"] = value.name
    elif source not in media_types:
        raise ExtractionOutputError(
            f"Tool {tool} returned an extraction of content {source}, which it was not given."
        )
    elif segmented.media_type not in media_types[source]:
        raise ExtractionOutputError(
            f"Tool {tool} returned an extraction of content {source} as "
            f"{segmented.media_type}, but was given it as "
            f"{', '.join(sorted(media_types[source]))}."
        )

    digest = segmented.store(store)
    handle = segmented.handle()

    return (
        {**output, name: handle.to_value()},
        StrategyResourceBinding(
            kind=EXTRACTION_RESOURCE_KIND,
            identifier=digest,
            attributes={
                "tool": segmented.tool,
                "version": segmented.version,
                "source_digest": source,
                "media_type": segmented.media_type,
                "segments": len(segmented.segments),
                **attributes,
            },
        ),
    )


def _given_content(
    implementation: ToolImplementation,
    given: Mapping[str, JsonValue],
) -> dict[str, set[str]]:
    """Return the digests of the content a tool was given, with their media types."""

    media_types: dict[str, set[str]] = {}

    for name in implementation.content_inputs:
        document = given.get(name)

        if not isinstance(document, dict):
            continue

        digest = document.get("digest")
        media_type = document.get("media_type")

        if isinstance(digest, str) and isinstance(media_type, str):
            media_types.setdefault(digest, set()).add(media_type)

    return media_types


__all__ = [
    "EXTRACTION_RESOURCE_KIND",
    "ExtractionOutputError",
    "ValueSource",
    "keep_extraction",
    "value_source",
]
