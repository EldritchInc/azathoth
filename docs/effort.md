# Asking a Model for an Effort

Many models can be asked how hard to think before they answer. The same
model at low effort and at high effort answers at different speeds, for
different costs, and sometimes differently well, so Azathoth treats each
effort as a variant of the model: `openrouter/example/thinker@low` is a
model of its own, chosen, tried, priced and benchmarked apart from
`openrouter/example/thinker@high` (ADR 0152).

Each command is shown for the macOS Terminal and for Windows PowerShell.
Start with Azathoth installed and its venv active.

## The Efforts

An effort is one of `minimal`, `low`, `medium` and `high`. Each provider
maps them onto its own setting, and a model takes only those its provider
says it does:

| Provider | Which models take efforts | Sent as |
| --- | --- | --- |
| OpenRouter | Models whose parameters include `reasoning`: every effort | `reasoning.effort` |
| AI Gateway | The values of the catalog's `effort` reasoning option | `reasoning_effort` |
| Anthropic | The efforts its effort capability supports | `output_config.effort` |
| Ollama | Models with the `thinking` capability: `low`, `medium` and `high` | `reasoning_effort` |
| Local servers | The `efforts` the local models document declares | `reasoning_effort` |

OpenAI, xAI, Google, Mistral, NanoGPT and Bedrock name no efforts in their
listings, so their models take none when reached directly. The same
models reached through OpenRouter or the AI Gateway take theirs.

## 1. Find Them

`azathoth model list` marks a model that takes efforts, and `azathoth model
show` names them, from least to most:

```bash
azathoth model list | grep efforts
azathoth model show openrouter/example/thinker
```

```powershell
azathoth model list | Select-String -Pattern 'efforts'
azathoth model show openrouter/example/thinker
```

```text
openrouter/example/thinker  Thinker  [efforts: minimal, low, medium, high]
```

Authorizing a model authorizes every effort it takes.

## 2. Fix a Step on One

A step fixed on a model asks for an effort with `effort`:

```json
"model_selection": {"provider": "openrouter", "model": "example/thinker", "effort": "low"}
```

A step that names no effort asks for none, and runs as it always did. An
effort its model does not take is refused when the workflow is checked:
the step has no candidate. Promotion pins the variant a candidate ran, and
an approved production substitute may be a variant.

## 3. Try Several

A step that lets Azathoth choose among the portfolio asks for efforts in its
requirements:

```json
"model_selection": {"requirements": {"efforts": ["low", "high"]}}
```

Each authorized model that takes one of them is then tried as its variants
at those it takes, `thinker@low` and `thinker@high`, as models of their own,
so an experiment weighs one effort against another and against other
models. A model that takes none of them is not tried.

`models.matching` names the same: given requirements that ask for
efforts, it returns each matching model's variants at those it takes, in
effort order, each naming its `effort`, so what a client is told a step
would run on is what a run tries
([ADR 0155](adrs/0155-matching-variants-summing-replay-and-resuming-its-mode.md)).

## What a Run Says

A step's details name the effort its model was asked for, after the model:

```text
Model: example/thinker
Effort: low
```

Spend is entered against the variant, `openrouter/example/thinker@low`, as
are an experiment's steps. In the library, `models.list()` gives each
model's `efforts`, and a step's metrics carry `effort`.
