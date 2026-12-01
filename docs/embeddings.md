# Embedding Texts

An embedding model turns a text into a vector, so texts can be compared by
what they say: two texts about the same thing lie close together, and
`cosine_similarity` says how close, from -1 to 1. Azathoth 1.8's wiki
matches claims this way. In 1.7, embedding models are listed, priced and
run as every other model is, through the library and `azathoth model embed`
(ADR 0151).

Each command is shown for the macOS Terminal and for Windows PowerShell.
Start with Azathoth installed and its venv active, and a provider that
serves embedding models turned on.

## Where Embedding Models Come From

| Provider | Embedding models | Priced by |
| --- | --- | --- |
| AI Gateway | Its catalog's `embedding` models | Its catalog; billed as it says |
| OpenRouter | Its embeddings listing | Its catalog; billed as it says |
| OpenAI | `text-embedding-` models | The prices document |
| Google | Models that support `embedContent` and do not chat | The prices document |
| Mistral | Models named for embedding, such as `mistral-embed` | The prices document |
| Ollama | Models with the `embedding` capability | Free at the margin |
| Local servers | Models declared with `"output_modalities": ["embeddings"]` | The local models document |

An embedding model reads tokens and writes none, so its output price is 0.
A step that asks for a language model, or for decisions, is never given an
embedding model.

## 1. Find Them

```bash
azathoth model list | grep embedding
```

```powershell
azathoth model list | Select-String -Pattern 'embedding'
```

`azathoth model show <MODEL_IDENTIFIER>` lists `embeddings` among a model's
output modalities.

## 2. Embed Texts

```bash
azathoth model embed ai-gateway/openai/text-embedding-3-small --text "Earth is round." --text "The Earth is spherical."
```

```powershell
azathoth model embed ai-gateway/openai/text-embedding-3-small --text "Earth is round." --text "The Earth is spherical."
```

```text
Model: ai-gateway/openai/text-embedding-3-small
Texts: 2
Dimensions: 1536
Prompt Tokens: 11
Cost: $0.00000022 (billed)
```

`--dimensions <N>` asks a model that can shorten its vectors for that many.
`--output json` prints the vectors. The model need not be authorized: it
is named exactly. Given `--remote`, the remote embeds with its own
providers, and your token must allow `run_workflow`.

## 3. From Python

```python
from azathoth import api
from azathoth.providers import cosine_similarity

with api.open("azathoth.db") as instance:
    embedded = instance.models.embed(
        "ai-gateway/openai/text-embedding-3-small",
        ["Earth is round.", "The Earth is spherical."],
    )

print(cosine_similarity(*embedded.vectors))
```

`models.embed` returns `Embeddings`: the vectors, in the order of the
texts, their dimension, the tokens read, and the cost, billed or estimated.
A model that is not an embedding model, or a blank text, is an
`InvalidArgumentError`.

## Troubleshooting

**`Model '<MODEL>' is not an embedding model.`**: the model chats or
decides; pick one whose output modalities include `embeddings`.

**`Model '<MODEL>' is served, but cannot be run here.`**: its provider
lists it, but no executable model was built for it; check the provider is
turned on in this terminal.

**The cost is unknown**: the model is unpriced and its provider did not
bill; price it in the prices document, as
[Pricing Models](model-prices.md) describes.

## Next

- [Connecting the Vercel AI Gateway](ai-gateway.md)
- [Running Models on Your Own Hardware](local-models.md)
