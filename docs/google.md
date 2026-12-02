# Connecting Google

Azathoth can reach Google's Gemini and Gemma models directly, through the
Gemini API, with your own key. Google's model listing gives each model's
limits but not its price, so you price them in a prices document.

Each command is shown for the macOS Terminal and for Windows PowerShell.
Choosing models, the portfolio and judges work as
[Connecting OpenRouter](openrouter.md) describes; only the identifiers
differ.

## 1. Get a Key

1. Sign in to [Google AI Studio](https://aistudio.google.com).
2. Create an API key, in a Google Cloud project with billing set up if you
   need more than the free tier, and copy it.

Treat the key like a password. Azathoth reads it only from the
environment, never stores it, and never prints it.

## 2. Make the Key Available

Azathoth reads the key from the `GEMINI_API_KEY` environment variable.
Setting it turns Google on.

```bash
printf 'Gemini key: '; read -rs GEMINI_API_KEY; echo
export GEMINI_API_KEY
```

```powershell
$secret = Read-Host -AsSecureString "Gemini key"
$env:GEMINI_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
Remove-Variable secret
```

To keep it for every new terminal, store it as
[Connecting OpenRouter](openrouter.md#for-every-new-terminal) shows for
OpenRouter's key, with `GEMINI_API_KEY` in its place.

## 3. Price the Models

Google's listing names no price. Price the models you use in a prices
document named by `AZATHOTH_MODEL_PRICES`, with the prices from Google's
pricing page, as [Pricing Models](model-prices.md) describes. A model
priced in tiers by prompt size takes its first tier's price.

## 4. Find and Authorize Models

```bash
azathoth model list | grep '^google/'
azathoth model show google/<model>
azathoth model authorize google/<model>
```

```powershell
azathoth model list | Select-String -Pattern '^google/'
azathoth model show google/<model>
azathoth model authorize google/<model>
```

Every model that generates content is listed, with its input and output
limits, except those that speak, draw, stream audio or run live. Embedding
models are not listed. Google's listing says nothing of what a model can
take besides text, so Azathoth treats each as a text model: a step that
requires images or files is never filled by a Google model reached
directly.

Models run through Google's OpenAI-compatible endpoint.

## Embedding Models

Gemini API models that embed and do not chat, such as
`google/gemini-embedding-001`, are listed as embedding models, with their
input limit, and embed at most 100 texts a request. Price them in the
prices document, with an output price of 0. See
[Embedding Texts](embeddings.md).

## Effort

Models reached directly here take no effort, as the listing does not say
which a model takes. Reach the same model through OpenRouter or the AI
Gateway to ask it for one. See [Asking a Model for an Effort](effort.md).

## Troubleshooting

**No `google/` models are listed**: `GEMINI_API_KEY` isn't set in this
terminal (step 2).

**`Google model discovery request failed`**: the key is not valid, or its
project cannot use the Gemini API.

**A model is never chosen by the optimizer**: price it (step 3).

## Next

- [Getting Started](getting-started.md): one workflow from import to
  production.
