# ADR 0148: Providers Reached Directly

- Status: Accepted; amended by ADR 0157
- Date: 2026-12-01

## Context

Azathoth reaches models through gateways, OpenRouter and the AI Gateway,
and Anthropic directly (ADR 0147). Teams with accounts at OpenAI, Google,
Mistral, xAI or NanoGPT want their own keys, limits and terms there too.

Each serves OpenAI-shaped chat completions, which the shared client already
speaks (ADR 0144): Google's at its OpenAI-compatible endpoint. What differs
is what each one's model listing says:

- OpenAI's names every model the account can use, and nothing about them.
- Google's own listing gives each model's input and output limits and the
  methods it supports.
- Mistral's says which models chat, see and call functions, and their
  context length.
- xAI's says, in its OpenAI-shaped form, only which models it has.
- NanoGPT's gives its own prices, with cached rates.

## Decision

### Each is a provider, on its own key

| Provider | Turned on by | Models named |
| --- | --- | --- |
| OpenAI | `OPENAI_API_KEY` | `openai/<id>` |
| Google | `GEMINI_API_KEY` | `google/<id>` |
| Mistral | `MISTRAL_API_KEY` | `mistral/<id>` |
| xAI | `XAI_API_KEY` | `xai/<id>` |
| NanoGPT | `NANOGPT_API_KEY` | `nanogpt/<id>` |

Each comes after Anthropic in `provider_integrations()` (ADR 0143), in
that order, and keeps its key as a secret (ADR 0144). Each runs through the
shared client, priced by its own catalog where it has one and by the prices
document (ADR 0146) where it does not.

### OpenAI: every model of a family that chats

OpenAI's listing says nothing of what a model does. Every model is listed
as a text model of unknown limits, except those of the families that do
not chat in text: names beginning `text-embedding`, `tts`, `whisper`,
`dall-e`, `gpt-image`, `omni-moderation`, `text-moderation`, `babbage` or
`davinci`, and names holding `-realtime`, `-transcribe`, `-audio` or
`-tts`. A model the rule misses is listed unpriced, so the optimizer never
chooses it; a new chat model is listed without any change to Azathoth.

### The others: what their listings say

Google's, Mistral's and NanoGPT's listings are read for what each says:
which models chat, their limits and modalities, and, for NanoGPT, their
prices. xAI's OpenAI-shaped listing names its models, as OpenAI's does:
every one is listed as a text model of unknown limits, except those whose
names hold `-image`, `-imagine` or `-video`, which draw or film.

xAI also has a listing of its own that gives prices. Its units could not be
confirmed from xAI's documentation, and a price read in the wrong unit
would mislead the optimizer by a factor of a hundred or more, so xAI's
models are priced by the prices document until those units are confirmed
against a real reply. ADR 0157 reads that listing, now that its units are
known.

## Consequences

- A team can run any of the five on its own account, discovered,
  authorized, benchmarked and optimized as any provider's models are.
- OpenAI's models are text models to Azathoth: a step that requires images
  or files is never filled by one, since the listing cannot say they take
  them.
- OpenAI's, Google's, Mistral's and xAI's models are unpriced until a
  prices document prices them.
- Each is tested against a stand-in built from its documented API, and has
  not been called with a real key in Azathoth's tests.

## Alternatives Considered

### OpenAI: only the models a prices document prices

Exact, since a team prices only the models it uses. A team would see no
OpenAI models until it wrote the document, unlike every other provider.

### OpenAI: a list of the models that chat

Exact today, and wrong by OpenAI's next release, until Azathoth's.
