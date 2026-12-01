# Connecting Mistral

Azathoth can reach Mistral's models directly, with your own Mistral API
key. Mistral's model listing says which models chat, see and call tools,
and each one's context length, but not its price, so you price them in a
prices document.

Each command is shown for the macOS Terminal and for Windows PowerShell.
Choosing models, the portfolio and judges work as
[Connecting OpenRouter](openrouter.md) describes; only the identifiers
differ.

## 1. Get a Key

1. Sign in to [La Plateforme](https://console.mistral.ai).
2. Choose a plan, and set a spending limit.
3. Create an API key, named such as `azathoth`, and copy it.

Treat the key like a password. Azathoth reads it only from the
environment, never stores it, and never prints it.

## 2. Make the Key Available

Azathoth reads the key from the `MISTRAL_API_KEY` environment variable.
Setting it turns Mistral on.

```bash
printf 'Mistral key: '; read -rs MISTRAL_API_KEY; echo
export MISTRAL_API_KEY
```

```powershell
$secret = Read-Host -AsSecureString "Mistral key"
$env:MISTRAL_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
Remove-Variable secret
```

To keep it for every new terminal, store it as
[Connecting OpenRouter](openrouter.md#for-every-new-terminal) shows for
OpenRouter's key, with `MISTRAL_API_KEY` in its place.

## 3. Price the Models

Mistral's listing names no price. Price the models you use in a prices
document named by `AZATHOTH_MODEL_PRICES`, with the prices from Mistral's
pricing page, as [Pricing Models](model-prices.md) describes.

## 4. Find and Authorize Models

```bash
azathoth model list | grep '^mistral/'
azathoth model show mistral/<model>
azathoth model authorize mistral/<model>
```

```powershell
azathoth model list | Select-String -Pattern '^mistral/'
azathoth model show mistral/<model>
azathoth model authorize mistral/<model>
```

Every model that chats is listed: one that sees takes images, and one that
calls functions has tool use. Embedding models are not listed. Mistral
lists a model under each of its names, such as a dated version and its
`-latest` alias; authorize the dated one to keep a workflow on a model that
does not change under it.

## Embedding Models

Mistral's embedding models, such as `mistral/mistral-embed`, are listed
as embedding models with their context length. Price them in the prices
document, with an output price of 0. See
[Embedding Texts](embeddings.md).

## Troubleshooting

**No `mistral/` models are listed**: `MISTRAL_API_KEY` isn't set in this
terminal (step 2).

**`Mistral model discovery request failed`**: the key was revoked or
mistyped.

**A model is never chosen by the optimizer**: price it (step 3).

## Next

- [Getting Started](getting-started.md): one workflow from import to
  production.
