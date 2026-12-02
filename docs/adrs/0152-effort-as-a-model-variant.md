# ADR 0152: Effort as a Model Variant

- Status: Accepted
- Date: 2026-12-01

## Context

Many models can be asked how hard to think before they answer: OpenAI's
reasoning models take a reasoning effort, OpenRouter and the AI Gateway pass
one through, Anthropic's and Google's models take a thinking setting. The
same model at low effort and at high effort answers at different speeds,
for different costs, and sometimes differently well: for a workflow, the
portfolio, a benchmark and the optimizer, they are two models.

Azathoth named a model by `provider/model` alone, and asked for no effort,
so a model ran at whatever its provider chose. One early user forced every
step to low effort by choosing a provider's model whose name carried it,
and found that the only way to try one workflow at two efforts was to copy
it.

## Decision

- **An effort is one of `minimal`, `low`, `medium` and `high`.** Each
  provider maps these onto its own setting. A model says which it takes,
  as `efforts`; most take none.
- **A model at an effort is a variant of it, named `provider/model@low`.**
  Its identifier is its model's and its effort's; its catalog entry is its
  model's, at that effort. The catalog lists models, not their variants,
  and returns a variant asked for by name when its model takes that
  effort. A suffix after the last `@` that is no effort is part of the
  model's own name, as a version such as `model@20240620` is.
- **A fixed selection names a variant by its effort.** `effort` on a fixed
  selection asks its model for that effort, and promotion pins the variant
  a candidate ran. A selection that names no effort asks for none, and
  serializes as selections always did, so no workflow's digest changes,
  and nor does a model's fingerprint that takes no effort.
- **An effort a model does not take is refused when the workflow is
  checked.** A step fixed on it has no candidate, as a step fixed on a
  model the catalog does not hold has none.
- **A language model that can be asked for an effort says so** by
  `at_effort`, which returns it asked for that effort on every prompt. The
  registry runs a variant as its model at its effort, and runs no variant
  of a model that cannot be asked for one. A variant answers as its model:
  the response names the model, and is accepted as the variant's.
- **Authorizing a model authorizes every effort it takes.** The portfolio
  returns a model's entry for any of its variants.
- **A provider lists the efforts its listing says a model takes, and no
  others.** OpenRouter's model that takes `reasoning` takes every effort,
  which OpenRouter maps onto the model's own setting. The AI Gateway's
  takes the efforts among the values of its catalog's `effort` reasoning
  option. Anthropic's takes those its effort capability supports of `low`,
  `medium` and `high`. Ollama's model with the `thinking` capability takes
  `low`, `medium` and `high`. A local server's takes the `efforts` the
  local models document declares for it. Levels Azathoth does not name,
  such as `xhigh` and `max`, are left out.
- **Each provider asks for an effort its own way.** OpenRouter sends
  `reasoning.effort`; Anthropic sends `output_config.effort`; an
  OpenAI-shaped API, the Gateway's, Ollama's and a local server's, sends
  `reasoning_effort`. A request without an effort is as it always was.
- **Requirements can ask for efforts, and then each variant is a
  candidate.** A portfolio selection's requirements may name `efforts`. A
  model that takes none of them is not eligible, and each eligible model
  is tried as its variants at those it takes, in the efforts' order, as
  models of their own, so an experiment weighs one effort of a model
  against another, and against other models. Requirements that name none
  find each model as it is, and serialize as they always did.
- **A variant is measured apart from its model.** A step's metrics say the
  effort its model was asked for, as `effort`, and name the model that ran
  by its variant's identifier. Spend is entered against the variant, an
  experiment's steps name it, and a run that cannot be scored names it.
  Metrics without an effort serialize as they always did.
- **Production falls back to a variant as to any model.** An approved
  substitute names a variant as a fixed selection does, and a variant of a
  model is a substitute apart from the model itself.
- **Every surface names a model's efforts.** The service API's model
  summary lists them, least first; `azathoth model show` prints them as
  `Efforts:`, and `azathoth model list` marks a model that takes any with
  `[efforts: low, high]`, the same here and on a remote. A step's details
  name the effort its model was asked for as `Effort:`, and the API's step
  metrics as `effort`. [Asking a Model for an Effort](../effort.md) is the
  guide.
- **A provider whose listing says nothing of effort lists none.** OpenAI's,
  xAI's, Google's, Mistral's and NanoGPT's listings name no efforts, and
  Bedrock's models are not asked for one, so their models take none here;
  the same models through OpenRouter or the Gateway take theirs.

## Consequences

- A workflow asks for an effort with `"model_selection": {"provider": ...,
  "model": ..., "effort": "low"}`, and nothing else about it changes.
- Every identifier a candidate binds names its variant, so whatever keys
  by a binding keys by the variant.
- An effort is asked of a model only where its provider is made able to
  ask it; until then, a variant of it is listed but does not run.
- A model reached directly through OpenAI, xAI or Google takes no effort,
  though its provider would take one, until its listing says which; a
  document declaring efforts, as the prices document declares prices, is
  the way to give them.

## Alternatives Considered

### Effort as a setting of a step

A step could name its model and, apart, its effort, as it names its
temperature. Then two efforts of one model would be one model to the
portfolio, to spend and to the optimizer, which would never try one effort
against another. Effort changes what is paid and how long it takes, as a
model does, so it is named as a model is.

### A variant authorized on its own

Authorizing each effort apart would let an organization allow a model at
low effort and not at high. Effort does not change where data goes or who
may see it, which is what authorizing a model decides; a variant's cost is
for the optimizer and budgets to weigh.

### Guessing a model's efforts from its name

OpenAI's reasoning models, xAI's and Google's thinking models could be
picked out by the families their names begin with. A family's name says
nothing of the next model in it, and a model given an effort it does not
take is refused by its provider at run time, which checking a workflow is
meant to prevent. Only what a provider lists is taken as so.

### A model's own name for its effort

Some providers list a model once for each effort, with the effort in its
name. Those stay models of their own; they cannot be told apart from any
other model, so the optimizer cannot try their efforts against each other.
