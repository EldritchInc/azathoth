# Connecting the Vercel AI Gateway

The [Vercel AI Gateway](https://vercel.com/ai-gateway) serves models from
many providers behind one API key. Azathoth reads its catalog, prices each
model from it, and runs the Gateway's language models as it runs
OpenRouter's.

This guide covers getting a key, making it available to Azathoth, and
finding and authorizing the Gateway's models. Each command is shown for the
macOS Terminal and for Windows PowerShell. Choosing models, the portfolio
and judges work as [Connecting OpenRouter](openrouter.md) describes; only
the identifiers differ.

Start with Azathoth installed and its venv active. See
[Installing Azathoth](install.md).

## 1. Get a Key

1. Sign in to [Vercel](https://vercel.com) and open AI Gateway for your
   team.
2. Add credit, or bring your own provider keys, as the Gateway's
   dashboard offers.
3. Create an API key. Give it a name such as `azathoth`.
4. Copy the key. The Gateway shows it only once.

Treat the key like a password. Never put it in a workflow document, a
benchmark, or anything you commit to git. Azathoth reads it only from the
environment, never stores it, and never prints it.

## 2. Make the Key Available

Azathoth reads the key from the `AI_GATEWAY_API_KEY` environment variable.
Setting it turns the Gateway on; it may be set beside `OPENROUTER_API_KEY`
and Bedrock, and every provider that is on contributes its models.

### For this terminal only

These commands prompt for the key without showing it, so it stays out of
your shell history:

```bash
printf 'AI Gateway key: '; read -rs AI_GATEWAY_API_KEY; echo
export AI_GATEWAY_API_KEY
```

```powershell
$secret = Read-Host -AsSecureString "AI Gateway key"
$env:AI_GATEWAY_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
Remove-Variable secret
```

The key lasts until you close the window.

### For every new terminal

#### macOS

```bash
printf 'AI Gateway key: '; read -rs key; echo
printf 'export AI_GATEWAY_API_KEY=%q\n' "$key" >> ~/.zshrc
unset key
```

Run it once. If you replace the key later, edit `~/.zshrc` and remove the
old line, rather than appending a second one.

#### Windows

```powershell
$secret = Read-Host -AsSecureString "AI Gateway key"
[Environment]::SetEnvironmentVariable(
    "AI_GATEWAY_API_KEY",
    [System.Net.NetworkCredential]::new("", $secret).Password,
    "User"
)
Remove-Variable secret
```

#### After storing it

The stored key reaches only terminals opened afterwards. Close the
terminal, open a new one, and activate the venv again.

### Check it

```bash
test -n "$AI_GATEWAY_API_KEY" && echo "key is set" || echo "key is NOT set"
```

```powershell
if ($env:AI_GATEWAY_API_KEY) { "key is set" } else { "key is NOT set" }
```

## 3. Find Models

The Gateway's models are named `ai-gateway/<creator>/<model>`, apart from
the same model reached through OpenRouter or directly, because each route
has its own price, limits and terms. List them:

```bash
azathoth model list | grep '^ai-gateway/'
```

```powershell
azathoth model list | Select-String -Pattern '^ai-gateway/'
```

Look at one before you choose it:

```bash
azathoth model show ai-gateway/<creator>/<model>
```

```powershell
azathoth model show ai-gateway/<creator>/<model>
```

What Azathoth reads from the Gateway's catalog:

- **Only language models.** The catalog's embedding and decision models
  are not listed yet.
- **Modalities.** A model that takes PDFs is sent them as files; one that
  does not refuses a prompt that shows a PDF.
- **Prices.** The catalog's price per token becomes a price per million
  tokens. A model priced in tiers by the size of its context takes its base
  price. A model with no usable price is unpriced, and the optimizer never
  substitutes it as a cheaper model.
- **The cached rate.** When the catalog says what a prompt token costs once
  the provider has cached it, Azathoth charges the tokens a reply says were
  cached at that rate.

## 4. Authorize Models

```bash
azathoth model authorize ai-gateway/<creator>/<model>
azathoth model portfolio
```

```powershell
azathoth model authorize ai-gateway/<creator>/<model>
azathoth model portfolio
```

The portfolio works as it does for OpenRouter's models: a step runs on the
first authorized model that is available and meets its requirements.

## Costs

You pay the Gateway for every call. When a reply says what it cost,
Azathoth records that as billed. Otherwise it estimates the cost from the
catalog price, with cached tokens at the cached rate, and records it as
estimated. A prompt past a tiered model's first tier costs more than the
estimate, and a provider that charges to write its cache costs a little
more on the first call. The Gateway's dashboard shows exactly what was
spent.

## Effort

A model takes the efforts among the values of its catalog's `effort`
reasoning option, sent as `reasoning_effort`, and each is a variant of it,
such as `ai-gateway/anthropic/claude-sonnet-5@low`. See
[Asking a Model for an Effort](effort.md).

## Embedding Models

The Gateway's embedding models, such as `ai-gateway/openai/text-embedding-3-small`,
are listed beside its language models, text in and embeddings out, at their
catalog price, and are billed as the Gateway says. See
[Embedding Texts](embeddings.md).

## Troubleshooting

**No `ai-gateway/` models are listed**: `AI_GATEWAY_API_KEY` isn't set in
this terminal. Check it (step 2).

**`AI Gateway model discovery request failed`**: the key was revoked or
mistyped, or the Gateway could not be reached.

**`… is not sent PDFs by its provider`**: the model's catalog entry does not
take PDFs. Choose one whose `model show` lists the `file` modality.

**A step that calls a thinking model times out**: Azathoth waits 600
seconds for an answer. Give it longer with `AZATHOTH_MODEL_TIMEOUT_SECONDS`
(see [Giving a Model Call Longer](install.md#optional-giving-a-model-call-longer)).

## Next

- [Getting Started](getting-started.md): one workflow from import to
  production.
