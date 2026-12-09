# ADR 0168: Extract a Citable Source From a Value a Tool Was Given

- Status: Accepted
- Date: 2026-12-09

## Context

A cited prompt step checks every citation in its reply against the
extraction it names, with no model involved, and records each check
(ADRs 0113, 0116). It renders an extraction only if a step of its run, or of
a run above it, kept it, and a step keeps one only through a tool's
extraction output (ADR 0114). An extraction output must be of one of the
tool's content inputs, and a content input must name content the run
received as its input: a PDF or an image given with `--input-file`, or one a
parent passed down. JSON and text given as input are decoded into values,
never kept as content.

So the only sources a cited step could check were documents someone handed
the run. Whatever a step fetched while the run was under way could not be
cited: not a page `web_fetch` read, not what an MCP tool answered. A
workflow that drafts from live data, such as a briefing from a data
service's answers, could ask its model for citations, but nothing checked
them against what the service said, and nothing kept what it said.

The data such a workflow cites is already in the run. A tool step's inputs
are values bound from earlier steps' outputs, and the engine hands them to
the tool itself. What was missing is a way for a tool to say "my extraction
is of this input", and for the engine to check it, and keep both.

## Decision

### An extraction source

A process implementation may name one of its inputs its extraction source:

```json
"extraction_source": "source",
"extraction_output": "extraction"
```

Its extraction output is then an extraction of the value it was given in
that input. An implementation names an extraction output only beside
content inputs, an extraction source, or both; it names an extraction
source only beside an extraction output, and never one of its content
inputs. Only process implementations take one, as only they take content
inputs. Each of these is refused where the implementation is defined:

```text
An extraction output holds what a tool extracted from its content inputs or its extraction source, so an implementation with one takes at least one of them.
```

```text
An extraction source names the input a tool extracts from, so an implementation with one names its extraction output.
```

```text
Input 'source' cannot be both a content input and the extraction source.
```

```text
Only process tool implementations may take an extraction source.
```

An implementation that names no extraction source serializes exactly as it
did before, so no tool's definition, and no digest, changes.

### The engine works out what the source is

A tool cannot be trusted to say what it was given, so the engine works out
the source's bytes from the value it handed the tool, and the digest from
the bytes:

- a string is its UTF-8 bytes, and may be extracted as `application/json`,
  when it holds JSON, or as any `text/*` type;
- any other value is its canonical JSON, keys sorted, with no insignificant
  whitespace and no escaped characters, as Python's `json.dumps` writes it
  with `sort_keys=True`, `separators=(",", ":")` and `ensure_ascii=False`,
  in UTF-8, and is extracted as `application/json`.

The extraction's `source_digest` must be that digest, under one of those
media types, and must name the tool that made it, as every extraction does
(ADR 0114). A tool that claims to have extracted something else, or calls
its source something it is not, is refused:

```text
Tool segment_json returned an extraction of content <SHA-256>, which it was not given.
```

```text
Tool segment_json returned an extraction of its 'source' input as text/plain; a JSON value is extracted as application/json.
```

```text
Tool segment_json returned an extraction of its 'source' input as application/pdf; text is extracted as application/json or a text/* type.
```

A tool given no value under its extraction source is refused too, rather
than a missing value being taken for null:

```text
Tool segment_json extracts from its 'source' input, but was given no such input.
```

### Both are kept

The engine keeps the source's bytes in the content store, under their
digest, then the extraction, exactly as it keeps a document tool's, and
replaces the output with the extraction's handle (ADR 0114):

```json
{"extraction": {"tool": "segment_json", "version": "1.1.0", "digest": "<SHA-256 of the extraction>", "source_digest": "<SHA-256 of the value>", "media_type": "application/json"}}
```

The extraction is recorded as a resource of the step, as any extraction is,
naming the input it was of:

```json
{"kind": "extraction", "identifier": "<SHA-256 of the extraction>", "attributes": {"tool": "segment_json", "version": "1.1.0", "source_digest": "<SHA-256 of the value>", "media_type": "application/json", "segments": 172, "source_input": "source"}}
```

That record is what a cited step requires before it renders the extraction,
so nothing about reading an extraction changes. What a step fetched, and
the extraction of it a later step cited, are then both in the content
store, each under its digest, and the run's record says which step made
which.

A run with no content store cannot keep either, and its tool is refused
before its output is used, rather than leave a cited step to find the
extraction missing:

```text
Tool segment_json extracts from its 'source' input, which this run cannot keep: it has no content store.
```

### What does not change

Content inputs still name only content the run received, and are given to a
tool as files. A cited step still renders only an extraction its run's
lineage kept, and checks every citation against it with no model involved.
A tool still never writes the content store.

## Consequences

- A workflow can cite what it fetched: a tool step fetches, a tool with an
  extraction source divides the answer into segments, and a cited step
  cites those segments. Every citation is checked by the engine and kept as
  the step's `citations` resource, as a document's are.
- The bytes cited are kept, so the run's record holds what the service said
  when it said it, not only that a step called it.
- A source kept from a value has no origin: no run received it, so a
  citation of it names its digest and the step that made it, and
  `invocation show --links` has no document to link to. A citation of a
  document a run received keeps its origin and its link.
- A tool author who writes JSON in another language extracts from a string
  holding the JSON, whose bytes are its own, rather than reproduce Python's
  canonical form of a value.
- The keys `extraction_source` and the resource attribute `source_input`
  are new. A definition that names an extraction source is refused by an
  Azathoth before 1.7.3, which does not know the key; one that names none
  is read by every release as before.

## Alternatives Considered

### Keep a step's output as content the run received

The engine could record any step's output as content received by the run,
so it could be given to a tool as a content input. That makes every value
look like a document someone handed the run, and changes what "received"
means to every check that relies on it. Naming the one input a tool
extracts from changes nothing else.

### Trust the tool's digest

The tool could say what its source's digest is, and the engine keep the
extraction under it. Then a tool could claim to have extracted anything,
and the record would say a step cited data it was never given. The engine
hands the tool the value, so it can work the digest out itself.

### Canonical JSON by RFC 8785

The JSON Canonicalization Scheme fixes how every number is written, in
every language. Python's standard library does not implement it, and the
tools that need this today are Python tools that are handed the value by
Python. A string source covers any other language exactly.

### Render the fetched data as a PDF

A workflow could write what it fetched into a PDF, give that to a run, and
cite the PDF. That cites a document the workflow made, not what the service
said, and puts a second run between the two.
