# Providers

`azathoth.providers` defines Azathoth's provider-neutral model ontology,
discovery infrastructure, organizational model authorization, executable model
registry, and provider integrations.

The package deliberately separates several concepts that are often collapsed
into a single "available models" collection.

```text
provider
   │
   │ discovery
   ▼
ProviderModel
   │
   ├──────────────► ProviderModelObservation
   │                    historical evidence
   │
   │ normalization
   ▼
ModelMetadata
   │
   ▼
ModelCatalog
   │
   │ intersect with
   ▼
ModelPortfolio
   │
   ▼
authorized current models
```

Executable model implementations are represented separately:

```text
LanguageModelRegistry
        │
        ▼
process-local executable models
```

These boundaries distinguish provider truth, historical observation,
organizational authorization, normalized runtime metadata, and executable
process state.

## Provider-Neutral Identity

Models are identified throughout Azathoth using provider-qualified identifiers:

```text
provider/model
```

Both `ModelMetadata` and `ModelPortfolioEntry` expose this identity through
their `identifier` properties.

Provider qualification prevents model-native names from becoming globally
ambiguous and allows model policy to remain independent of any single provider.

## Provider Model State

`ProviderModel` describes facts currently reported by a model provider.

It includes:

- provider identity
- provider-native model identity
- display name
- supported input modalities
- supported output modalities
- capabilities
- context-window limits
- maximum output limits
- pricing

A `ProviderModel` represents current provider truth at discovery time.

It is not organizational authorization.

It is not historical evidence.

It is not an executable language model implementation.

Provider model facts expose a deterministic `fingerprint` derived from their
normalized content.

## Provider Discovery

`ProviderModelDirectory` defines the provider-neutral contract for discovering
current provider model state.

A directory exposes:

```text
provider
models()
model(identifier)
```

The directory answers what the external provider currently exposes.

Provider-specific implementations translate external provider APIs into
`ProviderModel` values.

V1 includes `OpenRouterModelDirectory` for OpenRouter discovery. Azathoth
1.1 adds `BedrockModelDirectory` for Amazon Bedrock (ADR 0103), and 1.7
`AIGatewayModelDirectory` for the Vercel AI Gateway (ADR 0144),
`LocalModelDirectory` for servers on your own hardware,
`OllamaModelDirectory` for Ollama (ADR 0145), and `AnthropicModelDirectory`
for Anthropic (ADR 0147).

Provider discovery can fail explicitly with `ModelDiscoveryError`. A local
server or Ollama that cannot be reached is the exception: it lists no
models, and a warning names it, since its being off is ordinary.

## Provider Observations

External model catalogs change over time.

`ProviderModelObservation` records provider model facts observed by Azathoth at
one moment.

```text
ProviderModel
      │
      ▼
ProviderModelObservation
      │
      ▼
ProviderModelObservationRepository
```

An observation contains:

- a unique observation identity
- an observation timestamp
- the complete normalized `ProviderModel`

Observations are historical evidence.

They are not the current model catalog.

## Change-Aware Observation

`ProviderModelObserver` coordinates discovery with durable observation history.

For each discovered model it compares the current provider-model fingerprint
with the latest persisted observation.

```text
discover model
     │
     ▼
compare fingerprint
     │
     ├── unchanged ──► reuse latest observation
     │
     └── changed ────► persist new observation
```

The result is represented by `ProviderModelObservationUpdate`, which contains
the observation and whether a new historical record was created.

The observer also validates that:

- discovered models belong to the expected provider
- a provider directory does not return duplicate model identities

Observation history therefore records meaningful provider-state changes
without becoming the source of current runtime truth.

## Current Model Catalog

`ModelCatalog` is an immutable inventory of normalized model metadata available
to Azathoth.

It contains ordered `ModelMetadata` values and rejects duplicate
provider-qualified identifiers.

The catalog supports:

- lookup by provider-qualified identifier
- provider-specific filtering
- requirement-based queries
- deterministic identifier ordering

```text
ModelCatalog
    │
    ├── get(identifier)
    ├── models_for_provider(provider)
    └── find(query)
```

`ModelMetadata` describes normalized model identity and capabilities.

It includes:

- provider
- model
- display name
- input modalities
- output modalities
- capabilities
- context-window limits
- maximum output limits
- pricing

`ModelCatalog` describes model metadata.

It does not contain executable model clients.

## Building Current Catalogs From Providers

`ProviderModelCatalogSynchronizer` builds a current runtime catalog from
provider discovery.

```text
ProviderModelDirectory
        │
        ▼
ProviderModelObserver
        │
        ├────────────► observation history
        │
        ▼
ProviderModel
        │
        ▼
model_metadata_from_provider_model
        │
        ▼
ModelMetadata
        │
        ▼
ModelCatalog
```

The synchronizer uses current discovery results to construct the returned
catalog.

Historical observations do not determine which models remain current.

If a model disappears from current provider discovery, its historical
observations may remain durable while the model is absent from the newly
constructed current catalog.

This distinction is intentional:

```text
observation history ≠ current availability
```

## Durable Model Metadata

Azathoth also defines `ModelRepository` for durable `ModelMetadata`
persistence.

`ModelCatalogLoader` reconstructs an immutable catalog from repository state.

Repository implementations include:

- `InMemoryModelRepository`
- `SQLiteModelRepository`

This persistence boundary stores normalized model metadata without owning
provider discovery or executable provider clients.

## Model Requirements and Queries

Model eligibility is expressed through provider-neutral requirements.

`ModelRequirements` describes capability requirements used when selecting
models for executable strategies.

`ModelQuery` provides catalog filtering across:

- providers
- required capabilities
- required input modalities
- required output modalities
- minimum context-window size
- minimum output size
- maximum input pricing
- maximum output pricing
- known-pricing requirements

Queries operate on normalized `ModelMetadata`.

They do not call providers and do not change authorization policy.

## Organizational Authorization

`ModelPortfolio` describes the ordered models an organization has explicitly
authorized for general Azathoth selection.

A portfolio contains immutable `ModelPortfolioEntry` values.

Each entry identifies exactly one:

```text
provider/model
```

The distinction between catalog and portfolio is fundamental:

```text
ModelCatalog
    what models are available

ModelPortfolio
    what models Azathoth is authorized to select
```

A model being available does not authorize Azathoth to choose it.

A model being authorized does not guarantee that it is currently available.

Each entry also holds its `data_policy`, the `DataPolicy` whoever authorized
it declared: whether its provider retains the data it is sent, and whether
it trains on it (ADR 0123). Both are unknown until declared, and an entry
whose policy is unknown serializes as an entry did before policies, so its
digest is unchanged. Only an entry declared to neither retain nor train on
data may be sent restricted input.

## Portfolio Persistence

`ModelPortfolioRepository` persists organizational model authorization.

Implementations include:

- `InMemoryModelPortfolioRepository`
- `SQLiteModelPortfolioRepository`

`ModelPortfolioLoader` reconstructs the immutable ordered portfolio from
repository state.

`set_data_policy(identifier, policy, author=None)` replaces one entry's
declared policy and returns the entry. The entry keeps its place and its
provenance, which records who added it; an entry not in the portfolio
raises `ValueError`. Who declared the policy, and when, is a
`PolicyDeclaration`, kept beside the entry so it is no part of the entry's
digest: `policy_declaration(identifier)` returns the latest, which each
declaration replaces. An entry saved with a declared policy records its
author as having declared it when it was added. Removing an entry removes
its declaration.

Portfolio authorization is durable policy.

It is independent of provider discovery.

## Authorized Current Models

`model_catalog_for_portfolio` explicitly composes current availability with
organizational authorization.

```text
ModelCatalog
 current models
      │
      ├──────────┐
      │          │
      │     ModelPortfolio
      │      authorized models
      │          │
      └────┬─────┘
           ▼
    ModelCatalog
 authorized AND current
```

Portfolio order determines the order of the resulting catalog.

Authorized models that are absent from the current catalog are omitted.

Current models that are absent from the portfolio are not added.

This intersection is explicit rather than implicit.

## Model Selection Authority

Azathoth distinguishes between models that may be selected dynamically and
models that have already been fixed by durable workflow intent.

General candidate generation may use organizational portfolio authorization
when resolving model requirements.

Production workflow prompt steps use exact fixed model selections materialized
during explicit promotion.

Therefore:

```text
development / experimentation
    model requirements
          +
    current catalog
          +
    portfolio authorization
          │
          ▼
    executable selection
```

while production uses:

```text
WorkflowProductionState
          │
          ▼
fixed primary model
          │
          ├── executable ──► use primary
          │
          ▼
explicit ordered production substitutes
```

The provider package supplies model truth and authorization primitives.

It does not silently expand production model authority.

## Executable Language Models

`LanguageModel` is the provider-neutral protocol for executable language model
implementations.

Its execution boundary is intentionally small:

```python
async def complete(
    prompt: Prompt,
) -> ModelResponse: ...
```

Provider-specific implementations satisfy this protocol.

V1 includes:

- `OpenRouterLanguageModel`
- `DeterministicLanguageModel`

Azathoth 1.1 adds `BedrockLanguageModel`, and 1.7
`OpenAICompatibleLanguageModel`, which every provider with an OpenAI-shaped
API shares.

`DeterministicLanguageModel` provides predictable execution for tests and local
composition.

## Language Model Registry

`LanguageModelRegistry` contains process-local executable `LanguageModel`
implementations keyed by provider-qualified identifier.

This is distinct from `ModelCatalog`.

```text
ModelCatalog
    metadata describing models

LanguageModelRegistry
    executable implementations
```

A model may therefore be represented in metadata without an executable client
being present in a particular process.

Runtime generation and production resolution can require both current metadata
and executable registry presence before a model can actually execute.

## Provider-Neutral Requests and Responses

`Prompt` represents a rendered prompt sent to a language model: its `text`,
or, when it shows the model content, its `parts`, text and content in order
(ADR 0115). A `TextPart` holds text, and a `ContentPart` is a content handle;
a prompt holds one or the other, never both, and a prompt of text serializes
as it always did.

A prompt names its content and never holds its bytes. The engine checks and
reads them before the model is called, and gives them to the provider for
the length of the call with `giving_prompt_content`; a provider reads each
by digest with `prompt_content_bytes`, which raises `PromptContentError` for
content it was not given. The deterministic model reads them the same way.

`ModelRequest` represents a provider-neutral request.

`ModelResponse` records provider-neutral execution evidence including:

- response text
- provider
- model
- resolved model when supplied
- prompt token count
- completion token count
- total token count
- prompt tokens the provider read from its own cache, when there are any
- latency
- estimated cost, or `None` when it is unknown

These values allow higher-level Azathoth systems to reason about model
execution without depending on provider-specific response formats.

An unknown cost is never free. A provider that cannot price a call, such as
Bedrock for a model its operator has not priced, reports `None`, and
whatever weighs cost treats the model as unpriced: scoring a run that used
it fails naming the model, and it is never substituted as a cheaper model.

A known price of zero is free at the margin (ADR 0145): the model's
hardware is paid for, and a call costs nothing more. It is a price, not an
unknown one. A free model is strictly cheaper than any paid model, two free
models are not cheaper than each other, and a call to one costs an
estimated zero. `FREE_AT_THE_MARGIN` is that price.

`cached_prompt_tokens` counts the prompt tokens the provider read from its
own prompt cache; `prompt_tokens` includes them. A `ModelPricing` may carry
`cached_input_usd_per_million_tokens`, and `estimated_cost` charges cached
tokens at that rate, or at the full input rate when there is none (ADR
0144). `cache_write_prompt_tokens` counts those the provider wrote to its
cache, which `prompt_tokens` also includes, charged at
`cache_write_input_usd_per_million_tokens` or the full input rate (ADR
0146). A response with no cached or written tokens, and a price with no
cached or write rate, serialize as they always did, so no model's
fingerprint changes.

## Prices Over Time

The prices document's version 2 dates each model's prices, and
`ModelPrices.price(identifier, at)` returns the one in effect at a time
(ADR 0162). `PriceHistory.price_at(identifier, at)` says what a model cost
then: its provider's own price as last observed by then, from the provider
model observations, else the document's, as a `PriceInEffect` naming its
source. A price `PricedModelDirectory` fills in is marked `priced_by:
"document"`, so an observation of it is never taken for the provider's.

## Model Executor

`ModelExecutor` executes durable provider-neutral `ModelRequest` values through
a `LanguageModel`.

The executor validates whether request controls are supported by the current
provider boundary before invoking the language model.

Unsupported controls fail explicitly with
`UnsupportedModelRequestError`.

Provider execution failures use `ModelExecutionError`. A refused request
names its status, and `refusal_message` adds what the provider said: its
message on one line, cut to `MESSAGE_LIMIT` characters, or `WITHHELD` in its
place when it repeats `QUOTED_WINDOW` or more characters of what was sent, so
a prompt never reaches an error, a run's evidence or a log through it.
A refused listing of a provider's models raises `ModelDiscoveryError` with
`discovery_failure`: its status and what the provider said, or, when the
provider was never reached, the kind of failure. A message that repeats the
listing request's address or headers, its key among them, is withheld.

The execution abstraction therefore avoids silently ignoring unsupported
request semantics.

## Provider Integrations

Every provider Azathoth reaches is one `ProviderIntegration` (ADR 0143). An
integration says:

- its `name`, the provider in every identifier it serves, `<name>/<model>`;
- the environment `variables` it reads;
- whether an environment turns it on;
- the `directory` that discovers its models;
- the `registry` that runs the models of a catalog that are its own.

`provider_integrations()` returns every integration, in the order their
models are listed: OpenRouter, Bedrock, the AI Gateway, local servers,
Ollama, Anthropic, OpenAI, Google, Mistral, xAI, then NanoGPT. The command
line and the service API both build the environment the integrations read
with `provider_environment`, and discover models with
`provider_directories`; neither names a provider.

An integration reads nothing but the environment it is given, and reaches
its provider only when asked for its directory or registry, so listing the
integrations imports no provider's library. Asking an integration that is
off is refused with `ValueError`.

A provider that is on and cannot be used raises `ProviderSetupError`.
Bedrock's two such errors derive from it and keep their classes. The
command line stops on any of them; the service API turns any of them into
`ProviderConfigurationError`.

OpenRouter's key and Bedrock's variables have fields of their own in
`ProviderSettings` and the command line's configuration. Every provider
added since keeps its variables in `provider_secrets`, each a `SecretStr`
that is never printed; `provider_secrets()` collects them from an
environment.

## OpenRouter

V1 includes an OpenRouter integration for both execution and model discovery.

`OpenRouterConfiguration` contains:

- API key
- API base URL
- request timeout

`OpenRouterModelDirectory` translates OpenRouter's current model catalog into
provider-neutral `ProviderModel` values.

`OpenRouterLanguageModel` translates prompt execution into provider-neutral
`ModelResponse` evidence.

`openrouter_request` builds the request a prompt is sent as. A prompt of
text is one user message of text. A prompt of parts is one user message of
OpenRouter content parts, in order: `text`, `image_url` with a data URL for
an image, and `file` with a data URL for a PDF, named `document-<N>.pdf`. A
request holding a PDF pins OpenRouter's file parser to
`OPENROUTER_PDF_ENGINE`, `native`, so the model reads the PDF itself and
OpenRouter never extracts its text with a paid OCR service instead (ADR
0115). Every piece's bytes are found before anything is sent.

A prompt may ask its provider for `native_citations` of the documents it
shows (ADR 0116), and a `ModelResponse` carries them as provider-neutral
`NativeCitation`s: the document, counted from 0 among those the prompt
showed, the quoted text, the pages when the provider names them, and the
part of the reply it supports. Bedrock turns citations on for every
document and reads them from the reply's `citationsContent` blocks, whose
text is part of the answer. OpenRouter's chat completions return none, so
`openrouter_request` refuses a prompt that asks.

`OpenRouterModelRegistryLoader` constructs executable OpenRouter language model
implementations for OpenRouter models represented in a `ModelCatalog`.

Provider-specific translation remains behind the provider-neutral domain
interfaces.

## Amazon Bedrock

Azathoth 1.1 runs models on Amazon Bedrock too (ADR 0103), with the `bedrock`
extra, which installs boto3. [Connecting Amazon Bedrock](../../../docs/bedrock.md)
covers turning it on.

Bedrock models are named `bedrock/<model id>`, by Bedrock's own ID or, for an
inference profile, its profile ID:

```text
bedrock/amazon.nova-pro-v1:0
bedrock/us.anthropic.claude-sonnet-4-20250514-v1:0
```

The integration has five parts:

- `configure_bedrock` reads `AZATHOTH_BEDROCK`, the region (`AWS_REGION`,
  then `AWS_DEFAULT_REGION`, then the AWS profile's) and the pricing document
  `AZATHOTH_BEDROCK_PRICING` names, into a `BedrockConfiguration`. It returns
  `None` when Bedrock is off, raises `BedrockUnavailableError` without the
  extra, and `BedrockConfigurationError` without a region or with a pricing
  document that cannot be used.
- `BedrockClient` is the protocol for the three calls Azathoth makes:
  `converse`, `list_foundation_models` and `list_inference_profiles`.
  `Boto3BedrockClient` implements it with boto3, AWS's credential chain
  and botocore's standard retries, up to three attempts. Connecting and
  listing are given at most 30 seconds; a Converse reply is given the model
  timeout (see [Model Call Timeouts](#model-call-timeouts)). It raises
  `BedrockClientError`, carrying AWS's error code, for any failure. Nothing
  else in Azathoth imports boto3, and it is imported only when Bedrock is on.
- `BedrockModelDirectory` lists every active foundation model that outputs
  text and can be called on demand, and every active system-defined inference
  profile that routes to one. Context windows are unknown; prices come from
  the pricing document. A failed listing is a `ModelDiscoveryError`.
- `BedrockLanguageModel` sends a prompt through Converse as one user message,
  and returns the reply's text blocks, joined, with its tokens, Bedrock's
  latency and its cost at the model's price, or `None` unpriced. A reply
  that a guardrail or content filter stopped (`BLOCKED_STOP_REASONS`) is a
  `ModelExecutionError`, never an answer. `bedrock_content` builds the
  message's blocks: text as `text`, an image as an `image` block and a PDF
  as a `document` block named `document-<N>`, each with its raw bytes (ADR
  0115). It refuses, before anything is sent, a prompt of more than
  `BEDROCK_MAX_IMAGES` images or `BEDROCK_MAX_DOCUMENTS` documents, one
  larger than `BEDROCK_MAX_IMAGE_BYTES` or `BEDROCK_MAX_DOCUMENT_BYTES`, or a
  document with no text beside it.
- `BedrockModelRegistryLoader` builds one for each Bedrock model of a
  catalog, at its catalog price.

The pricing document keys each model by its Bedrock ID:

```json
{
  "version": 1,
  "models": {
    "amazon.nova-pro-v1:0": {
      "input_usd_per_million_tokens": 0.8,
      "output_usd_per_million_tokens": 3.2
    }
  }
}
```

It may also add input modalities Bedrock does not report, by model ID,
under `input_modalities`, such as `["file"]` for a model that reads PDFs
through Converse; Bedrock's listing says nothing of documents. They are
added to what Bedrock reports and never take one away (ADR 0115).

Every test reaches Bedrock through a fake `BedrockClient`, so none needs AWS.

## OpenAI-Shaped APIs

Many providers answer `POST <base URL>/chat/completions` in OpenAI's shape.
`OpenAICompatibleLanguageModel` is what they share: an
`OpenAICompatibleConfiguration` holds the base URL, an optional key, and a
timeout, and each model is named by its provider and model, with its
catalog price and whether its provider reads PDFs.

- A prompt of text is one user message of text. A prompt of parts is one
  user message of content parts, in order: `text`, `image_url` with a data
  URL, and, only for a provider that reads them, `file` with a PDF as a
  data URL, named `document-<n>.pdf`.
- A PDF for a provider that does not read them, and a prompt asking for
  native citations, are refused with `UnsupportedModelRequestError` before
  any content is read.
- A reply's cost is the provider's own when its usage reports one
  (`billed`), the catalog price otherwise (`estimated`), and unknown with
  neither. Cached prompt tokens are read from
  `prompt_tokens_details.cached_tokens`.
- A refused request says its HTTP status, and a reply that is not a
  completion, or has no text, is a `ModelExecutionError`.

## The Vercel AI Gateway

Azathoth 1.7 reaches the Vercel AI Gateway (ADR 0144), at
`https://ai-gateway.vercel.sh/v1`, when `AI_GATEWAY_API_KEY` holds a key.
[Connecting the Vercel AI Gateway](../../../docs/ai-gateway.md) is the
guide.

`AIGatewayModelDirectory` reads the Gateway's catalog, `GET /v1/models`, and
lists its language models as `ai-gateway/<creator>/<model>`:

- the catalog's `pdf` input is the `file` modality;
- the tags `tool-use` and `vision`, an image input, and the
  `structured_outputs` parameter are capabilities;
- a price per token is a price per million, with the cached rate from
  `input_cache_read`; a model priced in tiers takes its base price, and a
  missing or negative price leaves it unpriced.

Embedding and decision models are left out until the steps that use them.

`AIGatewayModelRegistryLoader` runs each Gateway model of a catalog on
`OpenAICompatibleLanguageModel`, at its catalog price, sending PDFs to the
models that take the `file` modality.

## Models on Your Own Hardware

Azathoth 1.7 reaches models on servers you run yourself (ADR 0145).
[Running Models on Your Own Hardware](../../../docs/local-models.md) is the
guide.

### The local models document

`AZATHOTH_LOCAL_MODELS` names a JSON document, read by `load_local_models`
into `LocalModels`. It declares each `LocalServer`, by a name that is one
lowercase segment, with its `base_url`, an optional `api_key_variable`, and
`timeout_seconds`, 300 unless given. Each `LocalModel` may declare a display
name, a price, its limits, its modalities and its capabilities; one whose
input modalities include `file` is sent PDFs. Its `ollama` section prices
Ollama's models by name and tag.

A key is never written in the document. A document holding one, naming a
server or a model twice, or otherwise unusable, raises
`LocalModelsConfigurationError`, a `ProviderSetupError`. The variables the
document names for its servers' keys are kept in `provider_secrets` with
every other new provider's, never printed.

### Local servers

`LocalIntegration` is on when the document is named, and reads it each time
it is reached. `LocalModelDirectory` asks each server `GET /models`, within
`DISCOVERY_TIMEOUT_SECONDS`, and names each model it has loaded
`local/<server>/<model>`:

- loaded and declared: listed as declared;
- loaded and not declared: listed unpriced, so it can be seen and never
  substituted as a cheaper model;
- declared and not loaded: not available.

`LocalModelRegistryLoader` runs each on `OpenAICompatibleLanguageModel`
with its server's base URL, key and timeout, asking for it by the name its
server knows it by, `request_model`.

### Ollama

`OllamaIntegration` is on with `AZATHOTH_OLLAMA`, and finds Ollama where
`OLLAMA_HOST` says, as `ollama_base_url` reads it, or at
`http://localhost:11434`. `OllamaModelDirectory` asks `GET /api/tags`, then
`POST /api/show` for each model, and lists those whose capabilities include
`completion` as `ollama/<model:tag>`: `tools` is tool use, `vision` is
vision and image input, and the context length is
`<architecture>.context_length`. Each is free at the margin unless the
document's `ollama` section prices it. `OllamaModelRegistryLoader` runs
them through Ollama's OpenAI-shaped completions at `/v1`.

## Model Call Timeouts

Azathoth 1.7.6 gives every hosted provider the same timeout: OpenRouter,
Bedrock, the AI Gateway, Anthropic, OpenAI, Google, Mistral, xAI and
NanoGPT. [Giving a Model Call Longer](../../../docs/install.md#optional-giving-a-model-call-longer)
is the guide.

`model_timeout_seconds` reads `AZATHOTH_MODEL_TIMEOUT_SECONDS`
(`MODEL_TIMEOUT_VARIABLE`) from an environment: the seconds a call may
take, or `HOSTED_MODEL_TIMEOUT_SECONDS`, 600, when it is unset or blank. A
value that is not a finite number above 0 raises `ModelTimeoutError`, a
`ProviderSetupError`. Each hosted integration passes it to its
configuration, and `provider_secrets` passes the variable to the
integrations, so the command line and the service API read it alike.

`discovery_timeout_seconds` caps how long a listing may take at
`DISCOVERY_TIMEOUT_SECONDS` in `model_timeouts`, 30, however long a call may
take. Servers on your own hardware keep the timeout their local models
document gives them, and list within their own `DISCOVERY_TIMEOUT_SECONDS`.

## Declared Prices

Azathoth 1.7 prices models their provider does not price (ADR 0146).
[Pricing Models](../../../docs/model-prices.md) is the guide.

`AZATHOTH_MODEL_PRICES` names a JSON document, read by `load_model_prices`
into `ModelPrices`, whose `models` map a full identifier,
`<provider>/<model>`, to a `ModelPricing`. A document that cannot be used
raises `ModelPricesConfigurationError`, a `ProviderSetupError`.

`provider_directories` gives each provider that is on its directory, as the
command line and the service API both discover models. With a document
named, each is a `PricedModelDirectory`, which fills in the document's price
for a model its provider lists without one. A provider's own price is never
overridden. The document is read only when some provider is on.

## Anthropic

Azathoth 1.7 reaches Anthropic directly (ADR 0147), at
`https://api.anthropic.com/v1`, when `ANTHROPIC_API_KEY` holds a key.
[Connecting Anthropic](../../../docs/anthropic.md) is the guide. Every
request carries the key in `x-api-key` and `ANTHROPIC_VERSION` in
`anthropic-version`.

`AnthropicModelDirectory` reads every page of `GET /v1/models`, and lists
each model that is not retired as `anthropic/<id>`: `image_input` is vision
and image input, `pdf_input` file input, `structured_outputs` structured
output, and every model uses tools. Its limits are `max_input_tokens` and
`max_tokens`. Its listing names no price.

`AnthropicLanguageModel` sends a prompt to `POST /v1/messages` as one user
message, asking for the model's output limit, or
`DEFAULT_ANTHROPIC_MAX_TOKENS`:

- text, images as base64 image blocks, and PDFs as base64 document blocks
  named `document-<n>`, only to a model that reads them;
- documents cited when the prompt asks for native citations, Anthropic's
  citations becoming the reply's;
- one cache breakpoint after the last image or document, and none on a
  prompt of text alone.

Anthropic's `input_tokens` counts only the tokens neither read from nor
written to its cache. A reply's `prompt_tokens` are all three, with
`cached_prompt_tokens` and `cache_write_prompt_tokens` counted apart. A
refusal is a `ModelExecutionError`, and so is a refused request, naming its
status and Anthropic's error type.

## Decision Models

A decision model answers typed questions about one input rather than
completing a prompt (ADR 0150). Its output modality is `decision`: a
`ModelQuery` that does not ask for decisions never finds one, and one that
does finds nothing else.

A `DecisionRequest` asks at least one question of one input, its text and
optionally a JSON object, each question named once. A question is a
`PredicateQuestion`, a `ChoiceQuestion` of 1 to 255 string or boolean
values, or a `ScoreQuestion` of 2 to 10 levels, held to those limits
before anything is sent. A `DecisionModel` answers with a
`DecisionResponse`: the answers in question order, each a predicate's
probability, a choice with its confidence and each value's probability, a
score with its confidence and each level's probability, or a refusal;
with the tokens, latency and cost of any model call. `answered()` turns
the answers into one JSON object keyed by question name.

A `LanguageModelRegistry` holds decision models beside language models,
`decision_models`, read with `get_decision`; an identifier names one model
of one kind. `DeterministicDecisionModel` answers every question with
certainty, for tests.

The AI Gateway lists its catalog's models of type `decision` as text in
and decisions out, at their input price, and nothing for their output when
the catalog prices only their input. `AIGatewayDecisionModel` asks them at
`POST /v1/decisions`:

- the input as text, or text and an `input_json` part, and every question
  in one request;
- answers that do not answer the questions asked, in order, by type or as
  a refusal, are a `ModelExecutionError`;
- a decision's cost is the Gateway's `cost`, billed, or the catalog price,
  estimated; a refused request names its status and the Gateway's error
  type and parameter.

## Effort

An effort is a `ModelEffort`, one of `minimal`, `low`, `medium` and `high`
(ADR 0152). A model lists those it takes as `efforts`, and a model at one
is a variant of it, named `provider/model@low`: `split_effort` and
`with_effort` read and write the name. `ModelCatalog.get` returns a variant
at an effort its model takes, and `LanguageModelRegistry.get` runs it as
its model's `at_effort`, which an `EffortLanguageModel` has. A portfolio
entry authorizes every effort its model takes. `ModelRequirements.efforts`
and `ModelQuery.efforts` ask for variants, and `ModelQuery.variants` turns
the models a query found into them.

## Embedding Models

An embedding model turns texts into vectors (ADR 0151). Its output
modality is `embeddings`, and `model_kind` says a model's kind from its
outputs: a `ModelQuery` finds language, decision or embedding models, never
two kinds at once.

An `EmbeddingRequest` embeds at least one text, none blank, and may ask for
a dimension. An `EmbeddingModel` answers with an `EmbeddingResponse`: one
vector per text, in their order, all of one dimension, with the tokens read
and the cost, billed or estimated. `cosine_similarity` says how alike two
vectors point. A registry holds `embedding_models`, read with
`get_embedding`; `DeterministicEmbeddingModel` embeds by digest, for tests.

`OpenAICompatibleEmbeddingModel` is the shared client: texts in batches of
at most its `batch_size`, `POST <base URL>/embeddings`, vectors put back in
order by `index`, a dimension sent only when asked for. A call costs the
provider's bill, OpenRouter's `usage.cost` or the AI Gateway's
`providerMetadata.gateway.cost`, when every batch has one, and the input
price otherwise. `catalog_embedding_models` builds a provider's embedding
models from a catalog.

| Provider | Embedding models |
| --- | --- |
| AI Gateway | Catalog entries of type `embedding` |
| OpenRouter | Its `GET /embeddings/models` listing |
| OpenAI | `openai_embeds`: `text-embedding-` models |
| Google | `google_embeds`: `embedContent` without chat, `GOOGLE_EMBEDDING_BATCH_SIZE` a request |
| Mistral | `mistral_embeds`: no chat, named for embedding |
| Ollama | The `embedding` capability |
| Local servers | Declared with `"output_modalities": ["embeddings"]` |

## Providers Reached Directly

Azathoth 1.7 reaches five more providers on their own keys (ADR 0148). Each
is on when its variable holds a key, and each one's guide is linked from the
project README. Their listings say different amounts about their models;
Azathoth reads what each says and assumes nothing more. A model of unknown
limits is a text model, so a step that requires images, files or a minimum
context window is never filled by it.

Every one runs its models on `OpenAICompatibleLanguageModel` at its catalog
price, with the cached prompt tokens its provider reports at the cached
rate, and is given the model timeout for a call and at most 30 seconds to
list (see [Model Call Timeouts](#model-call-timeouts)).

| Provider | Variable | Identifier | Priced by |
| --- | --- | --- | --- |
| OpenAI | `OPENAI_API_KEY` | `openai/<id>` | The prices document |
| Google | `GEMINI_API_KEY` | `google/<id>` | The prices document |
| Mistral | `MISTRAL_API_KEY` | `mistral/<id>` | The prices document |
| xAI | `XAI_API_KEY` | `xai/<id>` | Its own listing |
| NanoGPT | `NANOGPT_API_KEY` | `nanogpt/<id>` | Its own listing |

### OpenAI

`OpenAIModelDirectory` reads `GET /v1/models`, which names each model and
nothing else. `openai_chats` keeps the families that chat, leaving out
those whose names start with one of `NOT_CHAT_PREFIXES` (embedding, speech,
transcription, images, moderation and the legacy completion models) or hold
one of `NOT_CHAT_MARKERS` (realtime, transcription, audio, speech and live). It
also leaves out the families OpenAI serves only through its Responses API,
which answers a chat completion naming one with a 404: those whose names hold
a word of `RESPONSES_ONLY_WORDS`, such as `gpt-5-pro` and `gpt-5.3-codex`, or
one of `RESPONSES_ONLY_MARKERS`, deep research and computer use. Each model
kept is listed as `openai/<id>`, a text model of unknown limits. A model the
rule misses is listed unpriced, so the optimizer never chooses it.

### Google

`GoogleModelDirectory` reads every page of the Gemini API's own listing,
`GET /v1beta/models`, `PAGE_SIZE` at a time, with the key in
`x-goog-api-key`. `google_chats` keeps a model that supports
`generateContent` and does not speak, draw, stream audio or run live; it is
listed as `google/<id>`, a text model with the listing's input and output
limits. Its models run at `GOOGLE_OPENAI_BASE_URL`, Google's
OpenAI-compatible endpoint.

### Mistral

`MistralModelDirectory` reads `GET /v1/models` and lists each model whose
capabilities include `completion_chat` as `mistral/<id>`: `vision` is vision
and image input, `function_calling` is tool use, and its context length is
`max_context_length`.

### xAI

`XAIModelDirectory` reads xAI's own listing, `GET /v1/language-models`,
which gives each model's input and output modalities and its prices (ADR
0157). `xai_chats` keeps a model whose output modalities include text; it
is listed as `xai/<id>`, a model of unknown limits that reads images, with
vision, when its input modalities include `image`. A model is named by its
ID, never by one of its aliases.

Its prompt, cached prompt and completion prices are given in
ten-thousandths of a dollar per million tokens, `PRICE_UNITS_PER_USD` to
the dollar. A model with no prompt or completion price, or a price of
nothing, is unpriced, so the prices document can fill it in. A cached
price of nothing is no cached price, and cached tokens are charged in full.

### NanoGPT

`NanoGPTModelDirectory` reads `GET /api/v1/models?detailed=true` and lists
each model not marked unavailable as `nanogpt/<id>`, keeping the maker in
NanoGPT's identifier, as in `nanogpt/openai/<model>`:

- `vision` is vision and image input, `pdf_upload` file input,
  `tool_calling` tool use, and `structured_output` structured output;
- its limits are `context_length` and `max_output_tokens`;
- `prompt` and `completion` are its price per million tokens, when the
  listing's `unit` is `per_million_tokens`, and its cache read and write
  rates, given per thousand tokens, are multiplied by a thousand.

A price in any other unit or currency is no price, so the prices document
can fill it in.

## Persistence Boundaries

The provider package defines independent persistence contracts for:

```text
ModelRepository
    normalized model metadata

ModelPortfolioRepository
    organizational authorization

ProviderModelObservationRepository
    historical provider observations
```

These repositories intentionally store different kinds of truth.

They should not be treated as interchangeable model inventories.

## Architectural Boundaries

The V1 provider architecture deliberately maintains the following distinctions:

```text
ProviderModel
    current facts reported by a provider

ProviderModelObservation
    immutable historical provider evidence

ModelMetadata
    normalized provider-neutral model metadata

ModelCatalog
    immutable model inventory

ModelPortfolioEntry
    durable authorization of one model

ModelPortfolio
    ordered organizational authorization

LanguageModel
    executable provider-neutral model protocol

LanguageModelRegistry
    process-local executable implementations
```

The most important consequences are:

```text
history ≠ current provider state

availability ≠ authorization

metadata ≠ executable implementation

authorization ≠ production execution authority
```

These boundaries allow external provider state, organizational policy,
runtime composition, experimentation, optimization, and production deployment
to evolve independently without silently changing what Azathoth is authorized
to execute.