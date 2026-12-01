# ADR 0143: Providers Plug In Through One Seam

- Status: Accepted
- Date: 2026-11-30

## Context

Azathoth reaches two model providers, OpenRouter and Amazon Bedrock. Which
of them is on, the directory that discovers each one's models, and the
registry that runs them were decided twice: once where the command line
composes its runtime, and once where the service API answers what an
instance serves (ADR 0120). Each place named both providers, branch by
branch, and each turned Bedrock's errors into its own.

Azathoth 1.7 adds a gateway, local model servers, and providers reached
directly, about eight in all. Written into both places, each would be a
pair of branches that has to agree with its twin, and a provider added to
one and not the other would be served by the command line and missing
from the editor, or the reverse.

## Decision

### A provider is one integration

`azathoth.providers.integration` defines `ProviderIntegration`. An
integration is one provider, and says:

- its `name`, the provider in every model identifier, `<name>/<model>`;
- the environment `variables` it reads;
- whether an environment turns it on;
- the directory that discovers its models, from that environment;
- the registry that runs the models of a catalog that are its own.

An integration reads nothing but the environment it is given, and reaches
its provider only when its directory or registry is asked for. Listing the
integrations imports no provider's library, so an instance that never
reaches Bedrock never imports boto3. Asking an integration that is off for
its directory or registry is a mistake, and is refused.

`provider_integrations()` returns every integration, in the order their
models are listed: OpenRouter, then Bedrock. Bedrock is reached through
the driver the caller passes, boto3's unless a test gives a fake.

### The command line and the service API walk the same list

Both build the environment the integrations read from the settings they
hold, with `provider_environment`: the variables kept, and OpenRouter's
key. Both then ask each integration that is on, in order, for its
directory and its registry. Neither names a provider; a test holds both to
that.

`CliRuntimeConfiguration` and `ProviderSettings` keep the fields they
had, so the editor and every caller of the service API are unchanged.

### A provider that cannot be used raises a setup error

`ProviderSetupError` is raised when a provider that is on is set up in a
way that cannot be used. Bedrock's two such errors derive from it and keep
the classes they had. The command line stops on any of them before it
changes anything, as it did on Bedrock's; the service API turns any of
them into `ProviderConfigurationError`, as it did Bedrock's. A provider
added later raises its own, and both places stop on it unchanged.

## Consequences

- A provider is added in one module and one line of
  `provider_integrations()`, and both the command line and the editor
  reach it.
- What OpenRouter and Bedrock do does not change: the same variables turn
  them on, they are discovered and run in the same order, and they fail
  with the same errors.
- An integration can be tested alone, against the environment and catalog
  it is given.

## Alternatives Considered

### A registry providers add themselves to

Each provider module could register itself on import. The list would then
depend on what had been imported, and its order on the order of imports.
One function that names every integration says which providers exist and
in what order, in one place.

### Entry points, so a package can add a provider

A separate package could then add a provider without a release of
Azathoth. Nothing asks for that yet, and a provider reached from a remote's
host is code a team has to trust; adding one stays a change to Azathoth
until a team asks otherwise.

### One configuration object for every provider

`ProviderSettings` could hold every provider's settings as one mapping of
variables. It would change a type the editor and other callers of the
service API use. Each new provider's variables can join the settings when
its integration does, without changing what is already there.
