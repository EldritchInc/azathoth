# Connecting OpenAI

Azathoth can reach OpenAI's models directly, with your own OpenAI API key.
OpenAI's model listing names its models and nothing about them, so you
price them in a prices document.

Each command is shown for the macOS Terminal and for Windows PowerShell.
Choosing models, the portfolio and judges work as
[Connecting OpenRouter](openrouter.md) describes; only the identifiers
differ.

## 1. Get a Key

1. Sign in to the [OpenAI Platform](https://platform.openai.com).
2. Add credit, and set a budget limit for the project.
3. Create an API key, named such as `azathoth`, and copy it. OpenAI shows
   it only once.

Treat the key like a password. Azathoth reads it only from the
environment, never stores it, and never prints it.

## 2. Make the Key Available

Azathoth reads the key from the `OPENAI_API_KEY` environment variable.
Setting it turns OpenAI on.

```bash
printf 'OpenAI key: '; read -rs OPENAI_API_KEY; echo
export OPENAI_API_KEY
```

```powershell
$secret = Read-Host -AsSecureString "OpenAI key"
$env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
Remove-Variable secret
```

To keep it for every new terminal, store it as
[Connecting OpenRouter](openrouter.md#for-every-new-terminal) shows for
OpenRouter's key, with `OPENAI_API_KEY` in its place.

## 3. Price the Models

OpenAI's listing names no price. Price the models you use in a prices
document named by `AZATHOTH_MODEL_PRICES`, with the prices from OpenAI's
pricing page, as [Pricing Models](model-prices.md) describes:

```json
{
  "version": 1,
  "models": {
    "openai/gpt-5.5": {
      "input_usd_per_million_tokens": 2,
      "output_usd_per_million_tokens": 8,
      "cached_input_usd_per_million_tokens": 0.5
    }
  }
}
```

OpenAI caches long prompts on its own, and says how many tokens it read
from its cache; those are charged at the cached price.

## 4. Find and Authorize Models

```bash
azathoth model list | grep '^openai/'
azathoth model authorize openai/<model>
```

```powershell
azathoth model list | Select-String -Pattern '^openai/'
azathoth model authorize openai/<model>
```

Every model of a family that chats in text is listed. Models that embed,
speak, transcribe, draw, moderate or stream audio are not, nor are the live
models such as `gpt-live-1`, and neither are
those OpenAI serves only through its Responses API: the `-pro` and `codex`
models, deep research, computer use and OpenAI's specialized models such as
`gpt-6-astra-healthcare`. Azathoth reaches OpenAI through chat completions,
which refuses them. Reach the same models through OpenRouter or the AI
Gateway to use them.

OpenAI's listing says nothing of what a model can take or how much, so
Azathoth treats each as a text model of unknown limits. A step that
requires images, files or a minimum context window is never filled by an
OpenAI model reached directly; reach the same model through OpenRouter or
the AI Gateway, whose catalogs say what it takes.

## Embedding Models

OpenAI's `text-embedding-` models are listed as embedding models, such as
`openai/text-embedding-3-small`. Price them in the prices document as any
OpenAI model, with an output price of 0. See
[Embedding Texts](embeddings.md).

## Effort

Models reached directly here take no effort, as the listing does not say
which a model takes. Reach the same model through OpenRouter or the AI
Gateway to ask it for one. See [Asking a Model for an Effort](effort.md).

## Troubleshooting

**No `openai/` models are listed**: `OPENAI_API_KEY` isn't set in this
terminal (step 2).

**`OpenAI model discovery request failed`**: the key was revoked or
mistyped.

**A model is never chosen by the optimizer**: price it (step 3).

**`The request for model 'openai/…' failed with status 404`**: OpenAI says
why after it. "Only supported in v1/responses" means OpenAI serves the model
only through its Responses API, which Azathoth doesn't use. Azathoth leaves
the families it knows out of the listing; a family OpenAI adds later may be
listed until Azathoth learns its name. Deauthorize the model meanwhile.

## Next

- [Getting Started](getting-started.md): one workflow from import to
  production.
