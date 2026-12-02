# ADR 0154: Which Providers an Instance Reaches

- Status: Accepted
- Date: 2026-12-02

## Context

Azathoth 1.7 reaches eleven model providers, each turned on by its own
environment variables: a key for most, `AZATHOTH_BEDROCK` and a region for
Bedrock, `AZATHOTH_OLLAMA` for Ollama, a document for local servers. A
person setting up an instance, or the editor's setup page, has to learn
from each guide which variables those are, and has no way to ask an
instance which providers it reaches but to list its models and read their
prefixes.

The integrations already know their own variables and whether an
environment turns them on (ADR 0143). The editor may import only
`azathoth.api`, so it cannot ask them itself.

## Decision

- **`providers.list` says which providers an instance reaches.** It
  returns a `ProviderStatus` for every provider `provider_integrations()`
  lists, in its order: the name model identifiers use, whether the
  instance's settings turn it on, the names of the variables it reads, in
  documented order, and the URL of its guide.
- **It never tells a value.** A key, a region, a host or a document's path
  is held by the settings and never returned. Only whether the provider
  is on says anything of what the variables hold.
- **It reaches no provider.** Saying whether a provider is on reads the
  settings alone. Bedrock's driver is looked up only as Bedrock is
  reached, so boto3 is not needed to list it.
- **It is a `read_portfolio` call**, as listing models is, and a remote
  serves it, saying which providers the remote reaches.
- **`azathoth model providers`** prints the same, and takes `--remote`.

## Consequences

- A person can see at once which providers an instance reaches, and what
  to set to turn another on.
- The editor's setup page reads it, and links each provider's guide.
- An instance made with its own model directories, as tests make one,
  says every provider is off, since its settings turn none on.

## Alternatives Considered

### Listing models and reading their prefixes

It reaches every provider, takes as long as the slowest, and says nothing
of a provider that is off, or of what turns it on.

### Saying which variables are set

Whether a variable is set is not whether its provider is on: an empty
key turns nothing on, and Bedrock is on only when `AZATHOTH_BEDROCK` says
so. The integration's own answer is the one the instance acts on.

### Returning the values, masked

A masked key still tells its length and its ends, and a region or a host
tells where an instance runs. Names are enough to set a provider up.
