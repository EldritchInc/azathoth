# Pricing Models

Azathoth weighs every model by what it costs. The optimizer substitutes a
cheaper model only when it knows both prices, and spend counts a call with
no price as unpriced. This guide says where each model's price comes from,
and how to give a price to a model whose provider gives none.

## Where a Price Comes From

| Models | Their price |
| --- | --- |
| OpenRouter, the AI Gateway, NanoGPT and xAI | The provider's own catalog |
| Amazon Bedrock | Your Bedrock pricing document, named by `AZATHOTH_BEDROCK_PRICING` ([Connecting Amazon Bedrock](bedrock.md)) |
| Servers on your own hardware | Your local models document, named by `AZATHOTH_LOCAL_MODELS` ([Running Models on Your Own Hardware](local-models.md)) |
| Ollama | Free at the margin, unless your local models document prices them |
| Anthropic, OpenAI, Google, Mistral, and any other model its provider leaves unpriced | Your prices document, named by `AZATHOTH_MODEL_PRICES` |

A price of zero is free at the margin: the model's hardware is paid for,
and a call costs nothing more. It is a price, not an unknown one.

## The Prices Document

The prices document prices models by their full identifier, as
`azathoth model list` prints it, per million tokens:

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

- `input_usd_per_million_tokens` and `output_usd_per_million_tokens` are
  required.
- `cached_input_usd_per_million_tokens` is what a prompt token costs when
  the provider reads it from its own prompt cache, and
  `cache_write_input_usd_per_million_tokens` what one costs when it writes
  it there. Without them, those tokens cost the full input price.

Name the document with the `AZATHOTH_MODEL_PRICES` environment variable:

```bash
export AZATHOTH_MODEL_PRICES="$HOME/model-prices.json"
azathoth model show anthropic/claude-opus-5-5
```

```powershell
$env:AZATHOTH_MODEL_PRICES = "$HOME\model-prices.json"
azathoth model show anthropic/claude-opus-5-5
```

A declared price fills in only where a model's provider gives none. It
never overrides a provider's own price, which is the truth about what that
provider charges. A model the document prices that its provider also
prices keeps the provider's price.

The document is read each time a command discovers models, so a change to
it is seen by the next command. A document that cannot be used stops the
command, saying where the problem is. It holds no secret, so a team may
share it and commit it.

## How a Call Is Priced

When a provider says what a call cost, the call is billed at that. When it
does not, Azathoth estimates it from the model's price: prompt tokens at
the input price, those read from the cache at the cached price, those
written to it at the write price, and output tokens at the output price.
`azathoth spend` reports billed and estimated costs apart, and `workflow
run` and `run show` name each step's cost `Billed Cost` or `Estimated Cost`
by the same rule. A tool calls no model, so neither names a cost for it:
what a tool's server charges, such as an MCP server's price per call, is
not known to Azathoth.

## Troubleshooting

**`AZATHOTH_MODEL_PRICES … is not a valid prices document`**: the message
says where in the document the problem is. Every model is named with its
provider, such as `anthropic/claude-opus-5-5`.

**A model still shows `unknown` prices**: its identifier in the document
does not match `azathoth model list` exactly.

**A declared price is ignored**: the model's provider gives a price of its
own, and that one is used.
