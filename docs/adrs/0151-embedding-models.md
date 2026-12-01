# ADR 0151: Embedding Models

- Status: Accepted
- Date: 2026-12-01

## Context

An embedding model turns a text into a vector, so texts can be compared by
what they say: two texts about the same thing lie close together. 1.8's
wiki will need that to tell whether a new claim is about something it
already knows.

The AI Gateway and OpenRouter serve embedding models, and so do OpenAI,
Mistral, Google, Ollama and the servers people run themselves, nearly all
in OpenAI's shape: `POST <base URL>/embeddings`, texts in, one vector per
text out, with the tokens read. An embedding is priced by its input; it
writes no tokens.

Decision models are a kind of model of their own, kept apart from language
models by their output modality (ADR 0150).

## Decision

### Embedding models are a kind of model

A model's kind is what its outputs make it: `decision` makes it a decision
model, `embeddings` an embedding model, and anything else a language model.
`model_kind` says which. A model query finds models of one kind: a query
that does not ask for embeddings never finds an embedding model, and one
that does finds nothing else. The rule that kept decision models apart
(ADR 0150) is this one.

### Requests and responses

`EmbeddingRequest` embeds at least one text, none of them empty, and may
ask for a dimension, for a model that can shorten its vectors.
`EmbeddingResponse` holds one vector per text, in the order the texts were
given, all of one dimension, with the tokens read, the latency and the
cost, billed or estimated as any model call's (ADR 0132). An
`EmbeddingModel` turns a request into a response.

`cosine_similarity` says how alike two vectors point, from -1 to 1. It
refuses vectors of two dimensions, and a vector of zeros.

### The registry

A registry holds embedding models beside language and decision models,
`embedding_models`, read with `get_embedding`. An identifier names one
model of one kind.

### Where they come from

The AI Gateway lists its catalog's `embedding` models, and OpenRouter those
of its embeddings listing; OpenAI's `text-embedding-` models, Google's that
support `embedContent` and do not chat, Mistral's named for embedding,
Ollama's with the `embedding` capability, and a local server's declared to
give embeddings are listed too. Each embeds at its provider's OpenAI-shaped
`/embeddings` through one shared client.

### Using them

`models.embed(identifier, texts, dimensions=None)` returns `Embeddings`: the
vectors, their dimension, the tokens and the cost. The model need not be in
the portfolio: it is named exactly, as a step's fixed model is.
`azathoth model embed` prints a summary, or the vectors as JSON. An
embedding spends what a run of a model spends, so on a remote it asks the
`run_workflow` action, and `model embed --remote` embeds with the remote's
providers.

### No step yet

Azathoth 1.7 runs embedding models through the library and the command
line. 1.8's wiki is their first user inside a workflow, and its needs, not
a guess at them, will decide what a step that embeds looks like.

## Consequences

### Positive

- Every provider's embedding models can be listed, priced and run as its
  other models are, ready for the wiki.
- A step asking for a language model, or for decisions, is never given an
  embedding model.

### Negative

- Until 1.8, nothing in a workflow embeds.
- A query that does not ask for embeddings no longer finds embedding
  models, as it no longer finds decision models.

## Alternatives Considered

### A capability, not a modality

Rejected, as for decision models: an embedding model cannot complete a
prompt, so a step that did not require the capability would be given one.

### An embedding step in 1.7

Rejected for now. A step designed before the wiki would be designed for
uses nobody has, and changing a step's document after release costs every
workflow that uses it.
