# ADR 0145: Models on Your Own Hardware

- Status: Accepted
- Date: 2026-11-30

## Context

Many teams run models on their own hardware: with vLLM or llama.cpp's
server on a GPU machine, with LM Studio on a laptop, or with Ollama. Most of
these serve an OpenAI-shaped API, which Azathoth already speaks (ADR 0144).

What they lack is what Azathoth's choices rest on. A provider's catalog
says which models it serves, what each can take and what each costs. A
local server lists the models it has loaded, and nothing more: no price, no
context window, no modalities. An unpriced model is never substituted as a
cheaper one, so without a price the optimizer would never choose a local
model, however good it is.

A local model's cost is also of a different kind. The hardware is paid
for, and a call costs nothing more: it is free at the margin. Some teams
still want to count electricity, or a share of a rented machine, per token.

And a local server is often off. LM Studio runs while someone has it open;
a GPU box is shut down at night. Today any provider that is on and cannot
be discovered stops every command, which is right for a cloud provider and
wrong for a laptop.

## Decision

### A document declares local servers and their models

`AZATHOTH_LOCAL_MODELS` names a JSON document, version 1:

```json
{
  "version": 1,
  "servers": {
    "studio": {
      "base_url": "http://localhost:1234/v1",
      "models": {
        "qwen3-32b": {
          "pricing": {"input_usd_per_million_tokens": 0, "output_usd_per_million_tokens": 0},
          "context_window_tokens": 32768,
          "input_modalities": ["text", "image"]
        }
      }
    }
  },
  "ollama": {
    "llama3.3:70b": {"input_usd_per_million_tokens": 0.02, "output_usd_per_million_tokens": 0.02}
  }
}
```

- A server has a name, one lowercase segment, its `base_url`, an optional
  `api_key_variable`, and an optional `timeout_seconds`, 300 unless given,
  since local models are often slow.
- Each model may declare a display name, a price per million tokens, its
  context window and maximum output, its input and output modalities, and
  its capabilities. A model declared without a price is unpriced. A model
  whose input modalities include `file` is sent PDFs.
- A key is never written in the document; a server that takes one names
  the variable that holds it, and the document is refused if it holds a
  key, without repeating it.
- A server or a model named twice is refused, rather than one of them
  silently kept. A document that cannot be used raises
  `LocalModelsConfigurationError`, a `ProviderSetupError` (ADR 0143), so
  the command line and the service API stop on it as on any other.

### Local models are named by their server

A local server's models are named `local/<server>/<model>`. Every local
server is one provider, `local`, with one integration, so a server's name
never collides with a provider's, and a model's own name may hold slashes,
as vLLM's often do.

### What a server lists, the document prices

A server is asked which models it has loaded, with `GET /models`. A model
it lists and the document declares is listed with what the document says.
One it lists and the document does not declare is listed unpriced, so it
can be seen and run, and is never substituted as a cheaper model. One the
document declares that the server does not list is not available.

### Ollama is free at the margin unless priced

Ollama runs on hardware its operator controls. With `AZATHOTH_OLLAMA` on,
its models are listed as `ollama/<model:tag>` at a price of zero, unless the
document's `ollama` section prices them.

### Zero is free at the margin

A declared price of zero is a price, not an unknown one. A free model is
strictly cheaper than any paid model, so the optimizer substitutes it when
it passes; two free models are not cheaper than each other. A call to one
costs an estimated zero, recorded as such.

### A local server that cannot be reached lists nothing

A local server, or Ollama, that cannot be reached lists no models, and the
command that asked says on its error output which one it could not reach.
It does not stop the command. A local server's being off is ordinary; a
cloud provider's failing is not, and still stops every command.

## Consequences

- Local models are discovered, priced, authorized, benchmarked and
  optimized as any provider's are.
- What a local model costs is the operator's statement, as a Bedrock
  model's is (ADR 0103); Azathoth never infers it.
- A step bound to a local model fails when its server is off, as a step
  bound to any model fails when its provider does not serve it.
- A document a team shares names no secret, so it may be committed.

## Alternatives Considered

### A provider per local server

Each server could be a provider of its own, `<server>/<model>`. A server's
name would then share a namespace with every provider Azathoth adds, and
the seam (ADR 0143) would need one integration per server, decided at
runtime.

### Listing only what the document declares

The document would be the whole truth, and an undeclared model invisible.
Listing it unpriced lets someone see what a server has loaded before
deciding what to declare, while the optimizer still never picks it.

### Ollama unpriced until declared

Stricter, and the optimizer would ignore Ollama until a document priced
its models. Free at the margin is what running Ollama means for almost
everyone, and the document can say otherwise.

### Failing a command when a local server is off

It would treat every provider the same. It would also stop every command
on a laptop whenever LM Studio was closed, until someone unset a variable.
