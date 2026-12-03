# Connecting xAI

Azathoth can reach xAI's Grok models directly, with your own xAI API key,
at xAI's own prices.

Each command is shown for the macOS Terminal and for Windows PowerShell.
Choosing models, the portfolio and judges work as
[Connecting OpenRouter](openrouter.md) describes; only the identifiers
differ.

## 1. Get a Key

1. Sign in to the [xAI Console](https://console.x.ai).
2. Add credit, and create an API key, named such as `azathoth`.
3. Copy the key. The console shows it only once.

Treat the key like a password. Azathoth reads it only from the
environment, never stores it, and never prints it.

## 2. Make the Key Available

Azathoth reads the key from the `XAI_API_KEY` environment variable.
Setting it turns xAI on.

```bash
printf 'xAI key: '; read -rs XAI_API_KEY; echo
export XAI_API_KEY
```

```powershell
$secret = Read-Host -AsSecureString "xAI key"
$env:XAI_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
Remove-Variable secret
```

To keep it for every new terminal, store it as
[Connecting OpenRouter](openrouter.md#for-every-new-terminal) shows for
OpenRouter's key, with `XAI_API_KEY` in its place.

## 3. Find and Authorize Models

```bash
azathoth model list | grep '^xai/'
azathoth model authorize xai/<model>
```

```powershell
azathoth model list | Select-String -Pattern '^xai/'
azathoth model authorize xai/<model>
```

Every model that answers in text is listed; those that make images or
video are not. A model xAI says reads images can fill a step that requires
images. xAI's listing gives no model's limits, so a step that requires
files or a minimum context window is never filled by an xAI model reached
directly.

## Prices

xAI's own listing gives each model's price, and Azathoth charges it at
that price. xAI caches repeated prompts on its own and says how many tokens
it read from its cache; those tokens are charged at the cached rate the
listing gives, or in full when it gives none.

xAI bills a request whose prompt reaches 200,000 tokens at its long-context
rates, about twice the others, for every token in it. The listing gives one
price, so Azathoth estimates such a request at the lower one. Check xAI's
bill for steps with very long prompts.

A model xAI lists without a price is unpriced, so the optimizer never
chooses it. Price it in a prices document, as
[Pricing Models](model-prices.md) describes. A prices document never
overrides xAI's own price.

## Effort

Models reached directly here take no effort, as the listing does not say
which a model takes. Reach the same model through OpenRouter or the AI
Gateway to ask it for one. See [Asking a Model for an Effort](effort.md).

## Troubleshooting

**No `xai/` models are listed**: `XAI_API_KEY` isn't set in this terminal
(step 2).

**`xAI model discovery request failed`**: the key was revoked or mistyped.

**A model is never chosen by the optimizer**: xAI lists it without a
price. Price it in a prices document (see [Prices](#prices)).

## Next

- [Getting Started](getting-started.md): one workflow from import to
  production.
