# ADR 0147: Anthropic, Reached Directly

- Status: Accepted
- Date: 2026-12-01

## Context

Azathoth reaches Anthropic's models through OpenRouter, Bedrock and the AI
Gateway. A team with an Anthropic account wants to reach them directly:
its own key, its own limits, its own terms, and Anthropic's own features,
such as citations of the documents a prompt shows.

Anthropic's API is not OpenAI-shaped. Its Messages API takes content
blocks, needs every call to name an output limit, and counts tokens its
own way: `input_tokens` counts only the prompt's tokens that were neither
read from nor written to its prompt cache, and those are counted apart.
Its model listing says what each model can take and its limits, and names
no price. It caches a prompt only up to a breakpoint the request marks,
and writing to the cache costs more than reading the prompt plainly.

## Decision

### Anthropic is a provider

`AnthropicIntegration` turns Anthropic on when `ANTHROPIC_API_KEY` holds a
key, after every provider before it in `provider_integrations()` (ADR
0143). Its models are `anthropic/<id>`, apart from the same models reached
through another provider. Every request names the key in `x-api-key` and
the API version in `anthropic-version`.

### Its listing says what each model can do

Every page of `GET /v1/models` is read. A model that is not retired is
listed: `image_input` is vision and image input, `pdf_input` is file
input, and `structured_outputs` is structured output; every model uses
tools. `max_input_tokens` is its context window, and `max_tokens` its
output limit. A model listed with no capabilities is a text model with
tools. Its price comes from the prices document (ADR 0146), or it is
unpriced.

### A prompt is one user message

A prompt is sent to `POST /v1/messages`: text, images as base64 image
blocks, and PDFs as base64 document blocks named `document-<n>`, only to a
model that reads them. A call asks for the model's listed output limit, or
8,192 tokens when none is listed. When the prompt asks for native
citations, its documents are cited, and Anthropic's citations become the
reply's native citations (ADR 0116), a page citation naming the last page
its text lies on.

### A prompt that shows content marks one cache breakpoint

A prompt that shows a document or an image marks one breakpoint after the
last of them, so a document asked many questions, as a map over its
segments asks, is read from Anthropic's cache after the first call. A
prompt of text alone marks none.

### Tokens are counted as Azathoth counts them

A reply's prompt tokens are Anthropic's `input_tokens`,
`cache_read_input_tokens` and `cache_creation_input_tokens` together; those
read and written are counted apart, and priced at their own rates (ADR
0146). A reply Anthropic refused to give is an execution error.

## Consequences

- A team can run Anthropic's models on its own account, with citations of
  the documents it shows them, discovered and authorized as any provider's.
- Until a prices document prices them, Anthropic's models are unpriced,
  and the optimizer never substitutes them as cheaper models.
- The first call that shows a document costs a little more, to write the
  cache; every later call showing the same document before the cache
  expires costs much less. A one-off prompt pays the write and never reads
  it.
- Anthropic has not been called with a real key in Azathoth's tests: they
  run against a stand-in built from its documented API.

## Alternatives Considered

### Never asking Anthropic to cache

Simpler, and a one-off prompt would never pay the write. The calls that
show the same document again and again, which caching makes far cheaper,
are the ones Azathoth makes most.

### A breakpoint on every prompt

Text-only prompts rarely repeat a long prefix, and each would pay the
write for nothing.

### Reaching Anthropic through its OpenAI-compatible endpoint

The shared client could reach it, but would lose citations, PDFs and the
cache counts Anthropic's own API reports.
