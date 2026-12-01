# Deciding With Decision Models

A decision model answers typed questions about one input instead of
writing a reply. Ask whether something holds, which of several values
fits, or where something falls on a scale, and get back probabilities
rather than text to parse. TypeSafe AI's Jev is one, served by the Vercel
AI Gateway: text only, a 32K context, $0.04 per million input tokens and
nothing for output.

In Azathoth a decision model runs in a decision step (ADR 0150). The step
is chosen, benchmarked, optimized and promoted like any prompt step, among
decision models only.

Each command is shown for the macOS Terminal and for Windows PowerShell.
Start with Azathoth installed and its venv active, and the AI Gateway
connected: `AI_GATEWAY_API_KEY` set, as
[Connecting the Vercel AI Gateway](ai-gateway.md) describes.

## 1. Find and Authorize Jev

Decision models are listed with the Gateway's other models, as text in and
`decision` out:

```bash
azathoth model list | grep '^ai-gateway/typesafe-ai/'
azathoth model authorize ai-gateway/typesafe-ai/jev
```

```powershell
azathoth model list | Select-String -Pattern '^ai-gateway/typesafe-ai/'
azathoth model authorize ai-gateway/typesafe-ai/jev
```

A prompt step never gets a decision model, and a decision step never gets
anything else, whatever else either requires.

## 2. Import the Example

`examples/workflows/decision-triage.json` asks three questions about a
support ticket:

| Question | Type | Asks |
| --- | --- | --- |
| `damaged` | predicate | Does the customer report a damaged or broken item? |
| `queue` | choice | Which team handles it: `billing`, `shipping` or `technical`? |
| `urgency` | score | How urgent is it, on the scale `low`, `medium`, `high`? |

```bash
azathoth workflow import examples/workflows/decision-triage.json
```

```powershell
azathoth workflow import examples/workflows/decision-triage.json
```

## 3. Run It

```bash
azathoth workflow run de000000-0000-4000-8000-000000000001 --input '"The package arrived with a broken screen. I want my money back."' --output result
```

```powershell
azathoth workflow run de000000-0000-4000-8000-000000000001 --input '"The package arrived with a broken screen. I want my money back."' --output result
```

The result is every answer, keyed by question name:

```json
{
  "damaged": {"refused": false, "probability": 0.95},
  "queue": {
    "refused": false,
    "choice": "shipping",
    "confidence": 0.81,
    "probabilities": {"billing": 0.17, "shipping": 0.81, "technical": 0.02}
  },
  "urgency": {
    "refused": false,
    "score": 1.3,
    "confidence": 0.62,
    "probabilities": {"low": 0.08, "medium": 0.54, "high": 0.38}
  }
}
```

A score is the probability-weighted average of the level indexes, from 0,
so `1.3` falls between `medium` and `high`. A boolean choice is keyed
`true` or `false`. A confidence the model did not give is `null`.

## 4. Use the Answers

A decision step's outputs bind to the answers by path, as any step's do.
The example binds:

| Output | Path |
| --- | --- |
| `queue` | `["queue", "choice"]` |
| `urgency` | `["urgency", "score"]` |
| `damaged` | `["damaged", "probability"]` |
| `answers` | `[]` |

A later step's condition can route on them: a ticket whose `queue` is
`billing`, or whose `damaged` is above 0.8.

A step's `confidence` may name an output bound to a probability or a
confidence, such as `["queue", "confidence"]`, so a run says how sure the
model was (ADR 0098).

## 5. When the Model Refuses

A model may refuse a question and answer the others. The refused answer is
`"refused": true`, with its question's other fields `null` and no
probabilities:

```json
{"refused": true, "score": null, "confidence": null, "probabilities": {}}
```

The step succeeds, and an output bound to the refused answer is `null`
rather than missing, so a condition can route on it. A step whose
confidence is a refused answer's fails, as any step fails whose confidence
is not a number.

## 6. Writing Your Own

A decision step's specification has a template, questions and a model
selection:

- the template renders the input from the run's context, as a prompt
  step's does. A decision step asks about text alone: an input that shows
  content, such as a PDF or an image, is refused before anything is sent;
- a `predicate` has a name and instructions; a `choice` has 1 to 255
  choices, each a string or boolean `value` with an optional
  `description`; a `score` has 2 to 10 levels, lowest first, each a `label`
  with an optional `description`. Each question needs a name of its own;
- a selection from the portfolio must require `decision` output:
  `"required_output_modalities": ["decision"]`. A fixed selection names
  the decision model, such as `ai-gateway/typesafe-ai/jev`.

## Cost and Data

A decision is billed as the Gateway says it charged, or estimated from the
model's catalog price when the Gateway does not say.

Jev's data retention is not published, so it has no no-retention
declaration in a portfolio. A restricted run's input reaches only a
decision model whose portfolio entry declares it neither retains nor
trains on data. See
[Restricted Data](../src/azathoth/prompting/README.md#restricted-input).

## Next

- [Connecting the Vercel AI Gateway](ai-gateway.md): the key, the catalog
  and its prices.
- [Getting Started](getting-started.md): benchmarking, optimizing and
  promoting a workflow, a decision step's included.
