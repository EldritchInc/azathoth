# Running Models on Your Own Hardware

Azathoth can run models on servers you run yourself: vLLM or llama.cpp's
server on a GPU machine, LM Studio on a laptop, Ollama, or anything else
that serves an OpenAI-shaped API. You declare each server, and what each of
its models costs, in a local models document; Ollama needs only to be
turned on. A model you declare as free costs
nothing more per call, so the optimizer chooses it whenever it passes your
benchmark.

Each command is shown for the macOS Terminal and for Windows PowerShell.
Choosing models, the portfolio and judges work as
[Connecting OpenRouter](openrouter.md) describes; only the identifiers
differ.

Start with Azathoth installed and its venv active. See
[Installing Azathoth](install.md).

## 1. Start a Server

Start your server, and load the models you want Azathoth to use. Note its
base URL, the address its API answers at, ending in `/v1`:

| Server | Usual base URL |
| --- | --- |
| LM Studio | `http://localhost:1234/v1` |
| vLLM | `http://localhost:8000/v1` |
| llama.cpp's `llama-server` | `http://localhost:8080/v1` |

Check that it answers and lists its models:

```bash
curl http://localhost:1234/v1/models
```

```powershell
Invoke-RestMethod http://localhost:1234/v1/models
```

## 2. Write the Local Models Document

The document declares each server and its models. Save it anywhere, such as
`local-models.json` in your home folder:

```json
{
  "version": 1,
  "servers": {
    "studio": {
      "base_url": "http://localhost:1234/v1",
      "models": {
        "qwen3-32b": {
          "display_name": "Qwen3 32B",
          "pricing": {"input_usd_per_million_tokens": 0, "output_usd_per_million_tokens": 0},
          "context_window_tokens": 32768,
          "input_modalities": ["text", "image"]
        }
      }
    }
  }
}
```

A server has:

- a name, one lowercase word or several joined by hyphens, such as
  `studio` or `gpu-box`;
- its `base_url`;
- `api_key_variable`, when it takes a key: the name of the environment
  variable that holds the key. The key itself is never written in the
  document, and Azathoth refuses a document that holds one, so the
  document can be shared and committed. Start the name with
  `AZATHOTH_LOCAL_`, such as `AZATHOTH_LOCAL_STUDIO_KEY`, so child
  workflows reach the server too (see [Child Workflows](#child-workflows));
- `timeout_seconds`, how long a model is given to answer: 300 unless you
  say, since local models are often slow.

Each model is named as the server names it, and may declare:

- `display_name`;
- `pricing`, per million tokens. Zero is free at the margin: the hardware
  is paid for, so a call costs nothing more. A model with no price can run,
  but the optimizer never chooses it as a cheaper model;
- `context_window_tokens` and `maximum_output_tokens`;
- `input_modalities` and `output_modalities`, `text` unless you say. A
  model with `file` among its inputs is sent PDFs;
- `capabilities`, such as `tool_use`, `vision` and `structured_output`;
- `efforts`, of `minimal`, `low`, `medium` and `high`, that the server
  takes as `reasoning_effort`. See [Asking a Model for an Effort](effort.md).

If a server's GPU or electricity costs you something you want counted, give
its models a price above zero.

## 3. Name the Document

Azathoth reads the document named by the `AZATHOTH_LOCAL_MODELS`
environment variable:

```bash
export AZATHOTH_LOCAL_MODELS="$HOME/local-models.json"
```

```powershell
$env:AZATHOTH_LOCAL_MODELS = "$HOME\local-models.json"
```

To keep it for every new terminal, add the line to `~/.zshrc` on macOS, or
set it as a user environment variable on Windows, as
[Connecting OpenRouter](openrouter.md#for-every-new-terminal) shows for a
key. For a server that takes a key, set the variable its
`api_key_variable` names the same way.

## 4. Find and Authorize Models

Local models are named `local/<server>/<model>`:

```bash
azathoth model list | grep '^local/'
azathoth model authorize local/studio/qwen3-32b
azathoth model portfolio
```

```powershell
azathoth model list | Select-String -Pattern '^local/'
azathoth model authorize local/studio/qwen3-32b
azathoth model portfolio
```

Each server is asked which models it has loaded:

- a model it has loaded and the document declares is listed as declared;
- a model it has loaded and the document does not declare is listed with
  no price, so you can see it and decide what to declare;
- a model the document declares and the server has not loaded is not
  available until the server loads it.

A server that is off, or does not answer, lists nothing, and the command
says so on its error output, then carries on with every other provider:

```text
Local server 'studio' at http://localhost:1234/v1 could not be reached; its models are not available.
```

## Ollama

Ollama says which models it has and what each can do, so it needs no
document. Turn it on with `AZATHOTH_OLLAMA`:

```bash
export AZATHOTH_OLLAMA=1
azathoth model list | grep '^ollama/'
```

```powershell
$env:AZATHOTH_OLLAMA = "1"
azathoth model list | Select-String -Pattern '^ollama/'
```

Azathoth finds Ollama where Ollama's own `OLLAMA_HOST` says, and at
`http://localhost:11434` otherwise. Its models are named
`ollama/<model:tag>`, such as `ollama/llama3.3:70b`. Only models that
complete prompts are listed; embedding models are not. A model Ollama says
has vision takes images, one with tools has tool use, and one that thinks
takes `low`, `medium` and `high` effort, as `ollama/gemma4:latest@low`.

Ollama's models are free at the margin. To count something per token, price
them by name and tag in the `ollama` section of the local models document,
and name the document with `AZATHOTH_LOCAL_MODELS`:

```json
{
  "version": 1,
  "ollama": {
    "llama3.3:70b": {"input_usd_per_million_tokens": 0.02, "output_usd_per_million_tokens": 0.02}
  }
}
```

A model the section does not name stays free. Ollama that is not running
lists nothing, and says so, as a local server does:

```text
Ollama at http://localhost:11434 could not be reached; its models are not available.
```

## Embedding Models

A model your server loads that embeds, rather than chats, is declared with
`"output_modalities": ["embeddings"]`, and embeds at the server's
`POST /embeddings`. Ollama's models with the `embedding` capability, such
as `ollama/nomic-embed-text:latest`, are listed as embedding models on their
own, free at the margin. See [Embedding Texts](embeddings.md).

## Child Workflows

A child workflow, run by the standard `run_workflow`, `loop_workflow` or
`map_workflow` tool, reaches the same servers as its parent. A child run in
its parent's process, as a step that names no runtime runs it, reaches every
server its parent does.

A child run in a process of its own, as a step that names the `process`
runtime runs it, reaches what its tool grants: `AZATHOTH_OLLAMA`,
`OLLAMA_HOST` and every variable whose name starts with `AZATHOTH_LOCAL_`,
which includes `AZATHOTH_LOCAL_MODELS`. A server whose `api_key_variable`
starts with `AZATHOTH_LOCAL_` is reached by such a child too; one whose key
is named otherwise is reached by its parent only.

## Troubleshooting

**A server is listed as not reached while it is running**: check its
`base_url` ends in `/v1`, and that `GET <base_url>/models` answers (step 1).

**`Local server '…' takes its key from …, which is not set`**: set the
variable that server's `api_key_variable` names.

**`AZATHOTH_LOCAL_MODELS … is not a valid local models document`**: the
message says where in the document the problem is.

**A local model is never chosen by the optimizer**: give it a price in the
document. A model with no price is never chosen as a cheaper one.

## Next

- [Getting Started](getting-started.md): one workflow from import to
  production.
