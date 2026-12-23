# Installing Azathoth

Azathoth is published on PyPI as `azathoth-ai`. Installing it gives you the
`azathoth` command.

With Azathoth, you build a workflow by composing JSON documents: steps,
prompts, models, tools and child workflows. You write code only for tools.
So you don't need to be a Python developer to use it. You do need a working
Python, because that is what Azathoth runs on.

This guide covers macOS and Windows. Each command is shown twice:

- for the macOS Terminal (zsh or bash);
- for Windows PowerShell.

On Linux, the macOS commands work unchanged.

To work on Azathoth itself rather than use it, see
[Contributing](../CONTRIBUTING.md) instead. To run Azathoth in a container,
without installing Python, see [Running in a Container](container.md).

## What You Need

- Python 3.11 or newer.
- A terminal: Terminal on macOS, or PowerShell 7 on Windows.
- About five minutes.

You don't need an OpenRouter key to install Azathoth, or to import and
inspect workflows. You need one only to run steps that call language models.
[Connecting OpenRouter](openrouter.md) covers getting one.

## 1. Install Python

Check what you already have:

```bash
python3 --version
```

```powershell
py --version
```

If the version is 3.11 or newer, skip to step 2.

### macOS

The `python3` that comes with Apple's Command Line Tools is too old for
Azathoth. Install a current Python in one of two ways:

- the macOS installer from [python.org](https://www.python.org/downloads/);
- or [Homebrew](https://brew.sh).

With Homebrew:

```bash
brew install python@3.13
python3.13 --version
```

After installing from python.org, open a new Terminal window and use
`python3.13` (or whichever version you installed) in the next step.

### Windows

Install Python from [python.org](https://www.python.org/downloads/). On the
installer's first screen, select **Add python.exe to PATH**. Alternatively,
use `winget`:

```powershell
winget install Python.Python.3.13
py -3.13 --version
```

Open a new PowerShell window after installing.

Use PowerShell 7 rather than the Windows PowerShell 5.1 that comes with
Windows. Azathoth takes JSON on the command line, as in
`--input '"hello"'`, and Windows PowerShell 5.1 strips the inner double
quotes before Azathoth sees them. PowerShell 7 passes them through intact.
Install it, then open **PowerShell 7** from the Start menu and check the
version:

```powershell
winget install --id Microsoft.PowerShell --source winget
$PSVersionTable.PSVersion
```

The version should start with 7. Use PowerShell 7 for every command in these
guides.

If typing `python` opens the Microsoft Store, turn the Store's aliases off:
Settings → Apps → Advanced app settings → App execution aliases. Then switch
off **python.exe** and **python3.exe**.

## 2. Create a Virtual Environment

A virtual environment ("venv") is a private copy of Python for one project.
Azathoth must be installed in an activated venv.

### Why not pipx or `uv tool`?

Some of Azathoth's own tools start Python as a child process:

- `run_workflow`, which calls a child workflow;
- `loop_workflow`, which repeats a child workflow;
- `validate_workflow`, which checks a workflow document.

They run whichever `python` comes first on your `PATH`, and that Python must
be able to import Azathoth. An activated venv puts its own `python` first.

`pipx` and `uv tool install` work differently. They hide Azathoth in an
environment of its own and expose only the `azathoth` command. The `python`
on your `PATH` is then a different Python that can't see Azathoth. Ordinary
workflows still run, but any workflow that uses those tools fails with
`No module named azathoth`.

### Create and activate it

Make a folder for your Azathoth work, then create the venv inside it:

```bash
mkdir -p ~/azathoth-work
cd ~/azathoth-work
python3.13 -m venv .venv
source .venv/bin/activate
```

```powershell
New-Item -ItemType Directory -Force -Path ~/azathoth-work | Out-Null
Set-Location ~/azathoth-work
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
```

Use the Python version you installed in step 1, such as `python3.12` or
`py -3.12`.

Once the venv is active, your prompt starts with `(.venv)`, and both `python`
and `pip` refer to the venv. You don't need `python3` or `py` again until you
create another venv.

### Windows: allowing the activation script

If PowerShell refuses with "running scripts is disabled on this system",
allow local scripts for your user account once, then activate again:

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
.venv\Scripts\Activate.ps1
```

### Windows: UTF-8 output

Workflows produce text in any language, and Azathoth writes it as UTF-8.
Windows terminals don't default to UTF-8. Without these two settings, saving
a result with `>` can garble any character outside plain English, such as an
accented letter, a curly quote or a dash:

```powershell
$env:PYTHONUTF8 = "1"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
```

They last only for this window. To apply them in every new PowerShell window,
add them to your PowerShell profile once:

```powershell
if (-not (Test-Path $PROFILE)) { New-Item -ItemType File -Path $PROFILE -Force | Out-Null }
Add-Content -Path $PROFILE -Value '$env:PYTHONUTF8 = "1"', '[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()'
```

macOS terminals already use UTF-8.

## 3. Install Azathoth

With the venv active:

```bash
python -m pip install --upgrade pip
python -m pip install azathoth-ai
```

```powershell
python -m pip install --upgrade pip
python -m pip install azathoth-ai
```

## 4. Check the Installation

First, confirm that the command runs:

```bash
azathoth --version
azathoth --help
```

```powershell
azathoth --version
azathoth --help
```

`azathoth --version` prints the installed version, for example
`azathoth 1.7.6`.

Then confirm that the `python` on your `PATH` is the venv's, and that it can
import Azathoth. Azathoth's child-process tools depend on this:

```bash
command -v python
python -c "import azathoth; print(azathoth.__version__)"
```

```powershell
(Get-Command python).Source
python -c "import azathoth; print(azathoth.__version__)"
```

The first line should print a path inside your folder that ends in
`.venv/bin/python` (macOS) or `.venv\Scripts\python.exe` (Windows). The second
should print the same version as `azathoth --version`.

## 5. Choose a Database

Azathoth keeps everything it knows in one SQLite file:

- imported workflows, tools, goals and benchmarks;
- authorized models;
- runs, experiments, promotions and invocations.

By default the file is `azathoth.db` in whatever folder you are in when you
run a command. Set `AZATHOTH_DATABASE` so that every command uses the same
file wherever you run it:

```bash
export AZATHOTH_DATABASE="$HOME/azathoth-work/azathoth.db"
```

```powershell
$env:AZATHOTH_DATABASE = "$HOME\azathoth-work\azathoth.db"
```

Then create the database and install Azathoth's standard tools into it:

```bash
azathoth init
```

```powershell
azathoth init
```

```text
Database: /Users/you/azathoth-work/azathoth.db (created)
Installed tool run_workflow@1.0.0 revision 1.
Installed tool run_workflow@1.1.0 revision 1.
Installed tool loop_workflow@1.1.0 revision 1.
Installed tool map_workflow@1.0.0 revision 1.
Installed tool json_select@1.0.0 revision 1.
Installed tool json_object@1.0.0 revision 1.
Installed tool json_merge@1.0.0 revision 1.
Installed tool validate_json@1.0.0 revision 1.
Installed tool chunk_text@1.0.0 revision 1.
Installed tool join_text@1.0.0 revision 1.
Installed tool render_template@1.0.0 revision 1.
Installed tool split_s3_object@1.0.0 revision 1.
Installed tool read_s3_object@1.0.0 revision 1.
Installed tool segment_pdf@1.0.0 revision 1.
Installed tool wiki_submit@1.0.0 revision 1.
Installed tool wiki_receipt@1.0.0 revision 1.
Installed tool wiki_read@1.0.0 revision 1.
Installed tool wiki_page@1.0.0 revision 1.
Installed tool wiki_recall@1.0.0 revision 1.
Installed tool context_get@1.0.0 revision 1.
Installed tool context_set@1.0.0 revision 1.
```

The standard tools ship inside the package, so composing workflows needs no
copy of the repository:

- `run_workflow` runs a child workflow once;
- `loop_workflow` runs a child workflow repeatedly;
- `map_workflow` runs a child workflow once per item of a list;
- `json_select`, `json_object` and `json_merge` reshape the JSON that passes
  between steps, and `validate_json` checks it against a JSON Schema;
- `chunk_text`, `join_text` and `render_template` split, join and fill in
  text;
- `split_s3_object` splits an object in S3 too large to pass between steps
  into chunk objects, and `read_s3_object` reads one of them back.

Like every tool, they reach the database only by a recorded import, which is
what `init` does. It needs no provider key, and running it again is safe: it
reports each tool as already installed and writes nothing. It stops at the
database and its tools. Authorizing models needs a provider key, so it is a
separate step (see [Connecting OpenRouter](openrouter.md)).

To start over, delete the file and run `azathoth init` again.

To share one database between several machines, see
[Optional: Sharing a Database With PostgreSQL](#optional-sharing-a-database-with-postgresql).

## 6. Get the Examples

The standard tools are part of the PyPI package, but the examples aren't.
They live in the repository. Clone it next to your venv:

```bash
cd ~/azathoth-work
git clone https://github.com/EldritchInc/azathoth.git
```

```powershell
Set-Location ~/azathoth-work
git clone https://github.com/EldritchInc/azathoth.git
```

If you don't have `git`, download the repository as a ZIP from
[GitHub](https://github.com/EldritchInc/azathoth) (**Code** → **Download
ZIP**) and unzip it into `azathoth-work`.

The example commands assume you run them from inside the repository folder:

```bash
cd ~/azathoth-work/azathoth
```

```powershell
Set-Location ~/azathoth-work/azathoth
```

## Optional: Sharing a Database With PostgreSQL

The SQLite file of step 5 suits one machine. When Azathoth runs on several
machines, or in several containers, that must share what they know, keep it
in a PostgreSQL database instead. Most people don't need this; skip it unless
you do.

You need a PostgreSQL server, version 15 or later, and an empty database on
it that you may create tables in. PostgreSQL support is an optional extra.
Install it into the same venv:

```bash
python -m pip install "azathoth-ai[postgres]"
```

```powershell
python -m pip install "azathoth-ai[postgres]"
```

Then set `AZATHOTH_DATABASE` to the database's URL instead of a file:

```bash
export AZATHOTH_DATABASE="postgresql://azathoth:<PASSWORD>@db.example.com:5432/azathoth"
```

```powershell
$env:AZATHOTH_DATABASE = "postgresql://azathoth:<PASSWORD>@db.example.com:5432/azathoth"
```

The URL is PostgreSQL's own, so anything it accepts works, such as
`?sslmode=require` at the end. To keep the password out of the URL, leave it
out and set `PGPASSWORD`, or use a `.pgpass` file, as you would for `psql`.

Create the schema once, from any one machine:

```bash
azathoth init
```

```powershell
azathoth init
```

```text
Database: postgresql://azathoth@db.example.com:5432/azathoth (created)
Installed tool run_workflow@1.0.0 revision 1.
Installed tool run_workflow@1.1.0 revision 1.
Installed tool loop_workflow@1.1.0 revision 1.
Installed tool map_workflow@1.0.0 revision 1.
Installed tool json_select@1.0.0 revision 1.
Installed tool json_object@1.0.0 revision 1.
Installed tool json_merge@1.0.0 revision 1.
Installed tool validate_json@1.0.0 revision 1.
Installed tool chunk_text@1.0.0 revision 1.
Installed tool join_text@1.0.0 revision 1.
Installed tool render_template@1.0.0 revision 1.
Installed tool split_s3_object@1.0.0 revision 1.
Installed tool read_s3_object@1.0.0 revision 1.
Installed tool segment_pdf@1.0.0 revision 1.
Installed tool wiki_submit@1.0.0 revision 1.
Installed tool wiki_receipt@1.0.0 revision 1.
Installed tool wiki_read@1.0.0 revision 1.
Installed tool wiki_page@1.0.0 revision 1.
Installed tool wiki_recall@1.0.0 revision 1.
Installed tool context_get@1.0.0 revision 1.
Installed tool context_set@1.0.0 revision 1.
```

Azathoth never shows the password: every message names the database without
it. Unlike an SQLite file, a PostgreSQL database must be initialized before
anything else can use it; until it is, every command stops with:

```text
Database postgresql://azathoth@db.example.com:5432/azathoth is not initialized; run azathoth init.
```

Running `init` again is safe, from any number of machines at once. A database
already in use by SQLite stays where it is: Azathoth does not copy one into
the other.

When you upgrade Azathoth to a release with a newer schema, every command
stops until the database is upgraded too:

```text
Database postgresql://azathoth@db.example.com:5432/azathoth has schema version 1, but this Azathoth uses version 11; run azathoth init.
```

Upgrade Azathoth on every machine, then run `init` once, from any one of
them. It adds the tables the database lacks, fills in what they need for the
rows it already holds, and keeps everything in it:

```bash
azathoth init
```

```powershell
azathoth init
```

```text
Database: postgresql://azathoth@db.example.com:5432/azathoth (upgraded to schema version 11)
```

An SQLite file needs no such step: Azathoth adds the tables it lacks the
first time it needs them.

## Optional: Models on Amazon Bedrock

Azathoth runs its models through OpenRouter by default. To run them on
Amazon Bedrock instead, or as well, with your AWS credentials, install the
`bedrock` extra and follow [Connecting Amazon Bedrock](bedrock.md).

## Optional: Running Jobs From a Queue

Azathoth can take job requests from an Amazon SQS queue and run them, one at
a time, with `azathoth worker run`. Most people don't need this; it is how
Azathoth runs behind a queue on AWS, usually in a container (see
[Running in a Container](container.md#8-run-a-worker), and
[Running on AWS](aws.md) for a whole deployment).

The worker is an optional extra. Install it into the same venv:

```bash
python -m pip install "azathoth-ai[worker]"
```

```powershell
python -m pip install "azathoth-ai[worker]"
```

Without it, `azathoth worker run` runs nothing and says so:

```text
azathoth worker needs boto3, which is not installed; install azathoth-ai[worker].
```

The worker is tested on Linux and macOS. On Windows it runs as anywhere,
after one line that says so first:

```text
Running the queue worker on Windows is untested and at your own risk; Azathoth tests it on Linux and macOS (ADR 0142).
```

The [CLI Reference](../src/azathoth/cli/README.md#run-a-worker) describes
its options, its output, and how it stops.

## Optional: Reading PDFs

A workflow can be given a PDF (see the
[CLI Reference](../src/azathoth/cli/README.md)), and the standard
`segment_pdf` tool divides it into segments a model can cite. It reads PDFs
with pdfminer.six, an optional extra. Install it into the same venv:

```bash
python -m pip install "azathoth-ai[documents]"
```

```powershell
python -m pip install "azathoth-ai[documents]"
```

Without it, a step that runs `segment_pdf` fails and says so:

```text
segment_pdf needs pdfminer.six, which is not installed; install azathoth-ai[documents].
```

The [standard tools](../src/azathoth/standard/README.md#segment_pdf)
describe what it extracts, and
[Reading Documents and Citing Them](documents.md) walks through dividing a
PDF and answering from it, citing it.

## Optional: Serving a Remote

Azathoth can serve its workflows, tools and benchmarks to other instances,
which push to it and pull from it, with `azathoth remote serve` (ADR 0124).
The server is an optional extra. Install it into the same venv:

```bash
python -m pip install "azathoth-ai[remote]"
```

```powershell
python -m pip install "azathoth-ai[remote]"
```

Without it, `azathoth remote serve` serves nothing and says so:

```text
azathoth remote serve needs starlette and uvicorn, which are not installed; install azathoth-ai[remote].
```

[Sharing Workflows Through a Remote](remote.md) walks through serving a
remote, its tokens, and pushing and pulling, and the
[CLI Reference](../src/azathoth/cli/README.md#serving-a-remote) describes
each command.

## Optional: Calling MCP Tools

A workflow step can call a tool another MCP server serves. Azathoth reaches
it with the MCP SDK, an optional extra; `azathoth-mcp` installs it too.
Install it into the same venv:

```bash
python -m pip install "azathoth-ai[mcp]"
```

```powershell
python -m pip install "azathoth-ai[mcp]"
```

Without it, a step that calls an MCP tool fails and says so:

```text
MCP tools need the mcp package, which is not installed; install azathoth-ai[mcp].
```

[Calling MCP Tools](mcp-tools.md) walks through writing, importing and
calling one.

## Optional: Tracing With OpenTelemetry

Azathoth can send a trace of every workflow it runs to the tracing backend
you already use, such as a local OpenTelemetry Collector, Honeycomb, Datadog
or AWS X-Ray. Most people don't need this; skip it unless you operate
Azathoth alongside other services.

Tracing is an optional extra. Install it into the same venv:

```bash
python -m pip install "azathoth-ai[otel]"
```

```powershell
python -m pip install "azathoth-ai[otel]"
```

Then turn it on, and tell it where to send spans. Everything except
`AZATHOTH_OTEL` is OpenTelemetry's own standard configuration:

```bash
export AZATHOTH_OTEL=1
export OTEL_EXPORTER_OTLP_ENDPOINT="http://localhost:4318"
export OTEL_SERVICE_NAME="azathoth"
```

```powershell
$env:AZATHOTH_OTEL = "1"
$env:OTEL_EXPORTER_OTLP_ENDPOINT = "http://localhost:4318"
$env:OTEL_SERVICE_NAME = "azathoth"
```

Spans go out over OTLP with HTTP and protobuf; gRPC isn't supported. A
backend that needs an API key takes it in `OTEL_EXPORTER_OTLP_HEADERS`, for
example `x-honeycomb-team=<KEY>`. The service name defaults to `azathoth`.

To check that tracing works without a backend, print the spans instead. They
go to stderr, so a command's own output is unchanged:

```bash
export OTEL_TRACES_EXPORTER=console
```

```powershell
$env:OTEL_TRACES_EXPORTER = "console"
```

`azathoth workflow run`, `azathoth workflow invoke`, `azathoth job run` and
`azathoth worker run` are traced. Each workflow run is one trace, with a span for each step, its
model, tokens, cost, retries and confidence. A child workflow continues its
parent's trace, under the step that started it. Spans never carry what a
workflow read, wrote or said: no inputs, prompts, replies, outputs or error
messages. Those stay in Azathoth's database, and each span names the run or
invocation to look up with `azathoth run show` or `azathoth invocation show`.

Child workflows need the 1.1 standard tools to pass the tracing settings on.
If you initialized your database before 1.1, run `azathoth init` again.

If `AZATHOTH_OTEL` is set but the extra isn't installed, a traced command
runs nothing and says so:

```text
AZATHOTH_OTEL is set, but OpenTelemetry is not installed; install azathoth-ai[otel].
```

To turn tracing off, unset `AZATHOTH_OTEL`:

```bash
unset AZATHOTH_OTEL
```

```powershell
Remove-Item Env:AZATHOTH_OTEL
```

The [telemetry reference](../src/azathoth/telemetry/README.md) lists every
span and attribute.

## Optional: Naming Who Imports

Every workflow, tool and benchmark you import, and every model you
authorize, records who did it
([ADR 0122](adrs/0122-lineage-and-digests.md)). By default that is your
operating system's username. To record your name and email instead, set
`AZATHOTH_AUTHOR`:

```bash
export AZATHOTH_AUTHOR="Ada Lovelace <ada@example.com>"
```

```powershell
$env:AZATHOTH_AUTHOR = "Ada Lovelace <ada@example.com>"
```

A name alone, such as `Ada Lovelace`, is fine too. `azathoth workflow show`
then names you on each revision you import:

```text
Author: Ada Lovelace <ada@example.com>
```

An empty `AZATHOTH_AUTHOR` counts as unset. One that is neither form stops
the import, so nothing is recorded under a name you didn't mean:

```text
AZATHOTH_AUTHOR is 'Ada <ada>'; set it to "Name <email>" or "Name".
```

The standard tools that `azathoth init` installs are recorded as Azathoth's,
whoever runs it.

## Optional: Running Restricted Data

If you run data that must not reach just any model, patient records under
HIPAA say, label it restricted
([ADR 0123](adrs/0123-sensitivity-labels.md)). Restricted input reaches
only models you declare to neither retain nor train on what they are sent.
Azathoth never assumes a provider's terms, so declare each model you have
an agreement for:

```bash
azathoth model policy openrouter/openai/gpt-4o-mini --no-retention --no-training
```

```powershell
azathoth model policy openrouter/openai/gpt-4o-mini --no-retention --no-training
```

```text
Declared the data policy of model openrouter/openai/gpt-4o-mini.
Retains Data: no
Trains On Data: no
Restricted Input: allowed
Declared By: Ada Lovelace <ada@example.com>
Declared At: 2026-11-10T22:00:00+00:00
```

Then give the label with the input:

```bash
azathoth workflow run <WORKFLOW_ID> --input-file chart.pdf --sensitivity restricted
```

```powershell
azathoth workflow run <WORKFLOW_ID> --input-file chart.pdf --sensitivity restricted
```

A step that would send the input to a model not declared private sends
nothing, and its failure says which model and what to declare. Every run
the workflow starts is restricted too, and `run show` names the label:

```text
Sensitivity: restricted
```

A command that prints restricted data says so on standard error, so you
know what you are holding:

```text
Run <RUN_ID> is restricted; its output contains restricted data.
```

Unlabelled data is internal, and runs as it always did.

## Optional: Giving a Model Call Longer

Azathoth waits 600 seconds for a hosted provider's model to answer:
OpenRouter, Bedrock, the AI Gateway and the providers reached on their own
keys. That is room for most models that think before they answer. For one
that takes longer, set `AZATHOTH_MODEL_TIMEOUT_SECONDS` to the seconds a
call may take:

```bash
export AZATHOTH_MODEL_TIMEOUT_SECONDS="1200"
```

```powershell
$env:AZATHOTH_MODEL_TIMEOUT_SECONDS = "1200"
```

A value that is not a number of seconds above 0 stops every command that
reaches a model before it runs anything, with exit status 1:

```text
AZATHOTH_MODEL_TIMEOUT_SECONDS must be a number of seconds above 0, not 'ten'.
```

Listing a provider's models never waits more than 30 seconds, whatever the
timeout, so `azathoth model list` stays quick. A server on your own hardware
keeps the timeout its local models document gives it (see
[Running Models on Your Own Hardware](local-models.md)).

Bedrock tries a call up to three times, so a Bedrock call that never answers
can take up to three times the timeout before its step fails.

A child workflow is given the same timeout as its parent. The time the
child itself may take is separate: `run_workflow` 1.0.0 gives it 55
seconds, which is too short for a thinking model. Name `run_workflow` 1.1.0
in the step and give it `child_timeout_seconds` (see
[run_workflow](../src/azathoth/standard/README.md#run_workflow)).
`loop_workflow` and `map_workflow` give each child 600 seconds unless their
settings say otherwise, so raise their `child_timeout_seconds` too when you
raise the model timeout.

## Each New Terminal

A venv and an environment variable last only as long as the terminal window.
In each new window, run:

```bash
cd ~/azathoth-work
source .venv/bin/activate
export AZATHOTH_DATABASE="$HOME/azathoth-work/azathoth.db"
```

```powershell
Set-Location ~/azathoth-work
.venv\Scripts\Activate.ps1
$env:AZATHOTH_DATABASE = "$HOME\azathoth-work\azathoth.db"
```

On Windows, also apply the UTF-8 settings, unless your PowerShell profile
already does (see
[Windows: UTF-8 output](#windows-utf-8-output)).

If you name who imports, set `AZATHOTH_AUTHOR` again too (see
[Optional: Naming Who Imports](#optional-naming-who-imports)).
If you trace, set `AZATHOTH_OTEL` and the `OTEL_*` variables again too (see
[Optional: Tracing With OpenTelemetry](#optional-tracing-with-opentelemetry)).
If you use Bedrock, set `AZATHOTH_BEDROCK`, `AWS_REGION` and
`AZATHOTH_BEDROCK_PRICING` again (see [Connecting Amazon Bedrock](bedrock.md)).
If you give model calls longer, set `AZATHOTH_MODEL_TIMEOUT_SECONDS` again
too (see
[Optional: Giving a Model Call Longer](#optional-giving-a-model-call-longer)).

## Upgrading, Leaving and Uninstalling

Upgrade to the latest release, then install any new versions of the
standard tools into your database:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you also installed `azathoth-mcp`, to serve workflows over MCP (see
[Serving Workflows Over MCP](mcp.md)), upgrade it in the same command. Each
release of it requires its own minor release of `azathoth-ai`, so pip would
otherwise keep Azathoth where it is:

```bash
python -m pip install --upgrade azathoth-ai azathoth-mcp
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai azathoth-mcp
azathoth init
```

A release that changes a standard tool ships it as a new version, which is
added beside the old one. Your workflows keep the exact tool versions they
name, so upgrading never changes what an existing workflow runs.

Upgrading to 1.1 is the one exception. Process tools stop inheriting your
environment, so a tool sees your provider key or database only if it grants
itself them. The 1.1 standard tools do, as new revisions of the same
versions, and `azathoth init` installs them, along with the data-shaping
tools that are new in 1.1; until it runs, child workflows fail. A process tool of your own that relied on an inherited variable must
grant it; see
[Process Environment](../src/azathoth/tools/README.md#process-environment).

To leave the venv without closing the terminal, run `deactivate`.

To uninstall, deactivate and then delete the venv folder. Your database
is a separate file and stays where it is.

```bash
deactivate
rm -rf ~/azathoth-work/.venv
```

```powershell
deactivate
Remove-Item -Recurse -Force ~/azathoth-work/.venv
```

## Troubleshooting

**`azathoth: command not found`**, or **`The term 'azathoth' is not
recognized`**: the venv isn't active in this terminal. Activate it again (see
[Each New Terminal](#each-new-terminal)).

**`No module named azathoth`** from a child or loop workflow: the `python` on
your `PATH` isn't the venv's. This usually means Azathoth was installed with
`pipx` or `uv tool`, or the `azathoth` command was run by its full path without
the venv being activated. Activate the venv and check step 4 again.

**`requires a different Python`** from `pip`: the venv was made with a Python
older than 3.11. Delete `.venv`, then create it again (step 2) with a newer
Python.

**`Value must be valid JSON`** for an `--input` value on Windows: you are in Windows
PowerShell 5.1, which strips the inner quotes. Use PowerShell 7 (step 1).

**Garbled characters in a saved result on Windows**, such as `â€"` where a
dash should be: apply the UTF-8 settings (see
[Windows: UTF-8 output](#windows-utf-8-output)), then run the command again.

**`psycopg is not installed`**: `AZATHOTH_DATABASE` is a PostgreSQL URL, but
the `postgres` extra isn't installed in this venv (see
[Optional: Sharing a Database With PostgreSQL](#optional-sharing-a-database-with-postgresql)).

**`is not initialized; run azathoth init`**: the PostgreSQL database has no
Azathoth schema yet. Run `azathoth init` once.

**PowerShell won't run `Activate.ps1`**: set the execution policy (see
[Windows: allowing the activation script](#windows-allowing-the-activation-script)).

## Next

- [Connecting OpenRouter](openrouter.md): a key, models and judges.
- [Examples Tour](examples.md): every example, in order.
