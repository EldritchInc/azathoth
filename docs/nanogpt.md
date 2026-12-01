# Connecting NanoGPT

Azathoth can reach the models NanoGPT serves, with your own NanoGPT API
key. NanoGPT prices its own models, so there is nothing to price.

Each command is shown for the macOS Terminal and for Windows PowerShell.
Choosing models, the portfolio and judges work as
[Connecting OpenRouter](openrouter.md) describes; only the identifiers
differ.

## 1. Get a Key

1. Sign in to [NanoGPT](https://nano-gpt.com).
2. Add credit, and create an API key, named such as `azathoth`.
3. Copy the key.

Treat the key like a password. Azathoth reads it only from the
environment, never stores it, and never prints it.

## 2. Make the Key Available

Azathoth reads the key from the `NANOGPT_API_KEY` environment variable.
Setting it turns NanoGPT on.

```bash
printf 'NanoGPT key: '; read -rs NANOGPT_API_KEY; echo
export NANOGPT_API_KEY
```

```powershell
$secret = Read-Host -AsSecureString "NanoGPT key"
$env:NANOGPT_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
Remove-Variable secret
```

To keep it for every new terminal, store it as
[Connecting OpenRouter](openrouter.md#for-every-new-terminal) shows for
OpenRouter's key, with `NANOGPT_API_KEY` in its place.

## 3. Find and Authorize Models

```bash
azathoth model list | grep '^nanogpt/'
azathoth model authorize nanogpt/<model>
```

```powershell
azathoth model list | Select-String -Pattern '^nanogpt/'
azathoth model authorize nanogpt/<model>
```

NanoGPT's own identifiers name the model's maker, so an identifier has two
slashes, as in `nanogpt/openai/<model>`. Every model NanoGPT does not mark
unavailable is listed, with its context window, its output limit, whether
it sees images or reads PDFs, and whether it calls tools or answers in a
schema, as NanoGPT's listing says.

## 4. Prices

Each model is priced as NanoGPT's listing prices it: input and output per
million tokens, and the rates for prompt tokens read from or written to its
cache, which NanoGPT gives per thousand tokens and Azathoth converts. A
call's cost counts its cached tokens at those rates.

A model NanoGPT leaves unpriced, or prices in another unit, is unpriced;
price it in a prices document, as [Pricing Models](model-prices.md)
describes. The document fills in only what NanoGPT leaves out.

## Troubleshooting

**No `nanogpt/` models are listed**: `NANOGPT_API_KEY` isn't set in this
terminal (step 2).

**`NanoGPT model discovery request failed`**: the key was revoked or
mistyped.

**A model is never chosen by the optimizer**: it is unpriced (step 4).

## Next

- [Getting Started](getting-started.md): one workflow from import to
  production.
