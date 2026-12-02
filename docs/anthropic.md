# Connecting Anthropic

Azathoth can reach Anthropic's Claude models directly, with your own
Anthropic API key. Anthropic's model listing says what each model can take
and its limits, but not its price, so you price them in a prices document.

Each command is shown for the macOS Terminal and for Windows PowerShell.
Choosing models, the portfolio and judges work as
[Connecting OpenRouter](openrouter.md) describes; only the identifiers
differ.

Start with Azathoth installed and its venv active. See
[Installing Azathoth](install.md).

## 1. Get a Key

1. Sign in to the [Claude Console](https://platform.claude.com).
2. Add credit, and set a spend limit so that a runaway loop can't spend
   more than you intend.
3. Create an API key, named such as `azathoth`, and copy it. The Console
   shows it only once.

Treat the key like a password. Azathoth reads it only from the
environment, never stores it, and never prints it.

## 2. Make the Key Available

Azathoth reads the key from the `ANTHROPIC_API_KEY` environment variable.
Setting it turns Anthropic on.

```bash
printf 'Anthropic key: '; read -rs ANTHROPIC_API_KEY; echo
export ANTHROPIC_API_KEY
```

```powershell
$secret = Read-Host -AsSecureString "Anthropic key"
$env:ANTHROPIC_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
Remove-Variable secret
```

To keep it for every new terminal, store it as
[Connecting OpenRouter](openrouter.md#for-every-new-terminal) shows for
OpenRouter's key, with `ANTHROPIC_API_KEY` in place of
`OPENROUTER_API_KEY`.

## 3. Price the Models

Anthropic's listing names no price. A model with no price can run, but the
optimizer never chooses it as a cheaper model, and its spend is unknown.
Write a prices document, with the prices from Anthropic's pricing page, per
million tokens:

```json
{
  "version": 1,
  "models": {
    "anthropic/claude-opus-5-5": {
      "input_usd_per_million_tokens": 5,
      "output_usd_per_million_tokens": 25,
      "cached_input_usd_per_million_tokens": 0.5,
      "cache_write_input_usd_per_million_tokens": 6.25
    }
  }
}
```

Name it with the `AZATHOTH_MODEL_PRICES` environment variable:

```bash
export AZATHOTH_MODEL_PRICES="$HOME/model-prices.json"
```

```powershell
$env:AZATHOTH_MODEL_PRICES = "$HOME\model-prices.json"
```

The document prices any model its provider leaves unpriced, not only
Anthropic's. It never overrides a price a provider gives.
[Pricing Models](model-prices.md) says more.

## 4. Find and Authorize Models

```bash
azathoth model list | grep '^anthropic/'
azathoth model show anthropic/<model>
azathoth model authorize anthropic/<model>
```

```powershell
azathoth model list | Select-String -Pattern '^anthropic/'
azathoth model show anthropic/<model>
azathoth model authorize anthropic/<model>
```

`model show` reports what each model takes, from Anthropic's own listing:
images, PDFs, structured output, and its context window and output limit.
Retired models are not listed.

## Citations and the Cache

A step that asks for native citations gets Anthropic's own citations of the
PDFs it shows, as [Reading Documents and Citing Them](documents.md)
describes.

A prompt that shows a document or an image asks Anthropic to cache it.
The first call writes the cache, at a little more than the plain price;
calls that show the same content again within a few minutes read it, at a
tenth of the price. A run shows how many tokens were read from and written
to the cache, and its cost counts each at its own rate.

## Effort

A model takes the efforts its effort capability supports, of `low`,
`medium` and `high`, sent as `output_config.effort`; each is a variant of
it, such as `anthropic/claude-opus-5-5@low`. See
[Asking a Model for an Effort](effort.md).

## Troubleshooting

**No `anthropic/` models are listed**: `ANTHROPIC_API_KEY` isn't set in this
terminal (step 2).

**`Anthropic model discovery request failed`**: the key was revoked or
mistyped.

**`… failed with status 529 (overloaded_error)`**: Anthropic is overloaded.
Run again later.

**`… refused to answer`**: the model declined the prompt.

**A model is never chosen by the optimizer**: price it (step 3).

## Next

- [Getting Started](getting-started.md): one workflow from import to
  production.
