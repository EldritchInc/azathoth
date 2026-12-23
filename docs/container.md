# Running Azathoth in a Container

Azathoth is also published as a container image (ADR 0101), at the same
version as the PyPI package:

```text
ghcr.io/eldritchinc/azathoth:1.7.6
```

The image holds Azathoth, its standard tools, OpenTelemetry tracing and the
queue worker. It
is what Azathoth's cloud deployment runs, and it runs anywhere Docker does,
on Intel and ARM machines alike. You don't need Python on your machine to use
it.

This guide covers macOS and Windows. Each command is shown twice:

- for the macOS Terminal (zsh or bash);
- for Windows PowerShell 7.

On Linux, the macOS commands work unchanged. To install Azathoth with
Python instead, see [Installing Azathoth](install.md).

## What You Need

- [Docker Desktop](https://www.docker.com/products/docker-desktop/), running,
  or another Docker engine.
- On Windows, PowerShell 7 rather than Windows PowerShell 5.1, for the same
  reason as the install guide gives: 5.1 strips the inner quotes of the JSON
  passed to `--input`.

## 1. Pull the Image

Name the image once, so the commands below stay short:

```bash
IMAGE=ghcr.io/eldritchinc/azathoth:1.7.6
docker pull $IMAGE
docker run --rm $IMAGE --version
```

```powershell
$IMAGE = "ghcr.io/eldritchinc/azathoth:1.7.6"
docker pull $IMAGE
docker run --rm $IMAGE --version
```

`--version` prints `azathoth 1.7.6`. Everything after the image name is an
`azathoth` command, so `docker run --rm $IMAGE --help` lists them all, and
running the image with no command does the same.

Pin an exact version such as `1.7.6`. The tag `1.7` moves to each 1.7 patch
release, and `latest` to each release.

## 2. Give It a Database

A container keeps nothing once it is removed. Azathoth's database lives in
the folder `/var/lib/azathoth` inside the container, so mount a Docker volume
there, and every container you run shares it:

```bash
docker volume create azathoth-data
docker run --rm -v azathoth-data:/var/lib/azathoth $IMAGE init
```

```powershell
docker volume create azathoth-data
docker run --rm -v azathoth-data:/var/lib/azathoth $IMAGE init
```

```text
Database: /var/lib/azathoth/azathoth.db (created)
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

The image never initializes a database by itself, so run `init` once per
volume. Running it again is safe, and after upgrading to a new image it
installs any new standard tools.

Prefer a named volume to a folder of your own. The container runs as its own
user, uid 10001, not as you; Docker gives a new named volume to that user,
but a folder you mount keeps its own owner, and on Linux the container can't
write to it until it belongs to uid 10001.

### Or a PostgreSQL database

Containers on several hosts can share one PostgreSQL database instead of a
volume. The image includes PostgreSQL support, so pass the database's URL as
`AZATHOTH_DATABASE` (see
[Optional: Sharing a Database With PostgreSQL](install.md#optional-sharing-a-database-with-postgresql)),
and run `init` once, from any one container:

```bash
docker run --rm -e AZATHOTH_DATABASE="postgresql://azathoth:<PASSWORD>@db.example.com:5432/azathoth" $IMAGE init
```

```powershell
docker run --rm -e AZATHOTH_DATABASE="postgresql://azathoth:<PASSWORD>@db.example.com:5432/azathoth" $IMAGE init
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

Then pass the same `-e AZATHOTH_DATABASE=…` wherever this guide passes
`-v azathoth-data:/var/lib/azathoth`. A server on your own machine is
`host.docker.internal` from inside a container, not `localhost`.

A password on the command line stays in your shell's history. To keep it
out, put the variables in a file that only you can read, one `NAME=value`
per line, and pass `--env-file` with its path instead of `-e`:

```bash
docker run --rm --env-file "$HOME/azathoth.env" $IMAGE workflow list
```

```powershell
docker run --rm --env-file "$HOME\azathoth.env" $IMAGE workflow list
```

## 3. Run the Examples

The examples aren't in the image. Clone the repository (see
[Get the Examples](install.md#6-get-the-examples)), and from inside it mount
its `examples` folder, read-only:

```bash
cd ~/azathoth-work/azathoth
docker run --rm -v azathoth-data:/var/lib/azathoth -v "$PWD/examples:/examples:ro" $IMAGE tool import /examples/tools/word-count.json
docker run --rm -v azathoth-data:/var/lib/azathoth -v "$PWD/examples:/examples:ro" $IMAGE tool import /examples/tools/word-count-process.json
docker run --rm -v azathoth-data:/var/lib/azathoth -v "$PWD/examples:/examples:ro" $IMAGE workflow import /examples/workflows/redundant-word-count.json
docker run --rm -v azathoth-data:/var/lib/azathoth $IMAGE workflow run a1000000-0000-4000-8000-000000000001 --input '"that is not dead which can eternal lie"' --output result
```

```powershell
Set-Location ~/azathoth-work/azathoth
docker run --rm -v azathoth-data:/var/lib/azathoth -v "$($PWD.Path)\examples:/examples:ro" $IMAGE tool import /examples/tools/word-count.json
docker run --rm -v azathoth-data:/var/lib/azathoth -v "$($PWD.Path)\examples:/examples:ro" $IMAGE tool import /examples/tools/word-count-process.json
docker run --rm -v azathoth-data:/var/lib/azathoth -v "$($PWD.Path)\examples:/examples:ro" $IMAGE workflow import /examples/workflows/redundant-word-count.json
docker run --rm -v azathoth-data:/var/lib/azathoth $IMAGE workflow run a1000000-0000-4000-8000-000000000001 --input '"that is not dead which can eternal lie"' --output result
```

It prints `8`, exactly as the installed command does. Paths you pass to
Azathoth are paths inside the container, such as `/examples/...`, not paths
on your machine.

Child workflows run inside the container too, because the standard tools
start the container's own Azathoth. The child-workflow example from the
[Examples Tour](examples.md) works unchanged once its documents are imported.

## 4. Pass Your Keys

A provider key is passed to each container that needs it, never built into
an image. `-e NAME` with no value copies the variable from your terminal, so
the key never appears in the command:

```bash
export OPENROUTER_API_KEY="sk-or-..."
docker run --rm -e OPENROUTER_API_KEY -v azathoth-data:/var/lib/azathoth $IMAGE model list
```

```powershell
$env:OPENROUTER_API_KEY = "sk-or-..."
docker run --rm -e OPENROUTER_API_KEY -v azathoth-data:/var/lib/azathoth $IMAGE model list
```

[Connecting OpenRouter](openrouter.md) covers getting a key and authorizing
models; add `-e OPENROUTER_API_KEY` to each of its commands.

A model call gets 600 seconds. For a model that thinks for longer, pass
`AZATHOTH_MODEL_TIMEOUT_SECONDS` too, as
[Giving a Model Call Longer](install.md#optional-giving-a-model-call-longer)
describes:

```bash
docker run --rm -e OPENROUTER_API_KEY -e AZATHOTH_MODEL_TIMEOUT_SECONDS=1200 -v azathoth-data:/var/lib/azathoth $IMAGE workflow run a1000000-0000-4000-8000-000000000001 --input '"the old ones wait"' --output result
```

```powershell
docker run --rm -e OPENROUTER_API_KEY -e AZATHOTH_MODEL_TIMEOUT_SECONDS=1200 -v azathoth-data:/var/lib/azathoth $IMAGE workflow run a1000000-0000-4000-8000-000000000001 --input '"the old ones wait"' --output result
```

### Bedrock

The image includes Bedrock support (see
[Connecting Amazon Bedrock](bedrock.md)). On Fargate, the task's role supplies
the credentials and ECS sets `AWS_REGION`, so a task passes only
`AZATHOTH_BEDROCK` and, if you price your models, `AZATHOTH_BEDROCK_PRICING`.

On your own machine, the container can't see your AWS profile. Export your
profile's current credentials into the terminal, pass them with `-e`, and
mount your pricing document read-only:

```bash
eval "$(aws configure export-credentials --format env)"
docker run --rm -e AZATHOTH_BEDROCK=1 -e AWS_REGION=us-east-1 -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN -e AZATHOTH_BEDROCK_PRICING=/etc/azathoth/bedrock-pricing.json -v "$HOME/azathoth-work/bedrock-pricing.json:/etc/azathoth/bedrock-pricing.json:ro" -v azathoth-data:/var/lib/azathoth $IMAGE model list
```

```powershell
aws configure export-credentials --format powershell | Invoke-Expression
docker run --rm -e AZATHOTH_BEDROCK=1 -e AWS_REGION=us-east-1 -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN -e AZATHOTH_BEDROCK_PRICING=/etc/azathoth/bedrock-pricing.json -v "$HOME\azathoth-work\bedrock-pricing.json:/etc/azathoth/bedrock-pricing.json:ro" -v azathoth-data:/var/lib/azathoth $IMAGE model list
```

The exported credentials expire with your session; export them again when
they do. Child workflows in the container receive them too, through the
standard tools' `AWS_*` grant.

## 5. Run Jobs

`job run` reads a job request on standard input when its source is `-`, so a
program can drive Azathoth in a container with nothing but pipes. Pass `-i`
to keep standard input open:

```bash
docker run --rm -i -e OPENROUTER_API_KEY -v azathoth-data:/var/lib/azathoth $IMAGE job run - < request.json
```

```powershell
Get-Content -Raw request.json | docker run --rm -i -e OPENROUTER_API_KEY -v azathoth-data:/var/lib/azathoth $IMAGE job run -
```

Standard output carries exactly one job result, and nothing else. The
[CLI Reference](../src/azathoth/cli/README.md#run-a-job) describes requests
and results.

## 6. Harden It

The image runs as a non-root user, and works with a read-only root
filesystem. Only two places must be writable: the database's folder, and
`/tmp`, where process tools write the scripts they run:

```bash
docker run --rm --read-only --tmpfs /tmp -v azathoth-data:/var/lib/azathoth $IMAGE workflow list
```

```powershell
docker run --rm --read-only --tmpfs /tmp -v azathoth-data:/var/lib/azathoth $IMAGE workflow list
```

The image runs `tini` as its first process, so stopping a container stops
its workflow and every tool process it started.

## 7. Trace It

The image includes OpenTelemetry. Turn it on as the install guide describes
(see [Optional: Tracing With OpenTelemetry](install.md#optional-tracing-with-opentelemetry)),
passing the variables to the container. A collector on your own machine is
`host.docker.internal` from inside a container:

```bash
docker run --rm -e AZATHOTH_OTEL=1 -e OTEL_EXPORTER_OTLP_ENDPOINT=http://host.docker.internal:4318 -v azathoth-data:/var/lib/azathoth $IMAGE workflow run a1000000-0000-4000-8000-000000000001 --input '"the old ones wait"' --output result
```

```powershell
docker run --rm -e AZATHOTH_OTEL=1 -e OTEL_EXPORTER_OTLP_ENDPOINT=http://host.docker.internal:4318 -v azathoth-data:/var/lib/azathoth $IMAGE workflow run a1000000-0000-4000-8000-000000000001 --input '"the old ones wait"' --output result
```

## 8. Run a Worker

The image runs the queue worker, which takes job requests from an Amazon
SQS queue and runs them one at a time (see
[Run a Worker](../src/azathoth/cli/README.md#run-a-worker)). Give it AWS
credentials as for Bedrock (step 4), a database every worker shares, and a
heartbeat file in `/tmp`:

```bash
QUEUE=https://sqs.us-east-1.amazonaws.com/123456789012/azathoth-jobs
docker run --rm --read-only --tmpfs /tmp -e OPENROUTER_API_KEY -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN -e AZATHOTH_DATABASE $IMAGE worker run --queue-url $QUEUE --heartbeat-file /tmp/azathoth-heartbeat
```

```powershell
$QUEUE = "https://sqs.us-east-1.amazonaws.com/123456789012/azathoth-jobs"
docker run --rm --read-only --tmpfs /tmp -e OPENROUTER_API_KEY -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN -e AZATHOTH_DATABASE $IMAGE worker run --queue-url $QUEUE --heartbeat-file /tmp/azathoth-heartbeat
```

A request may name its input in S3 when the worker allows where it lies;
`--allow-input-bucket` takes a bucket, or a bucket and a key prefix, and may
be given more than once:

```bash
docker run --rm --read-only --tmpfs /tmp -e OPENROUTER_API_KEY -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN -e AZATHOTH_DATABASE $IMAGE worker run --queue-url $QUEUE --allow-input-bucket azathoth-inputs/requests/ --heartbeat-file /tmp/azathoth-heartbeat
```

```powershell
docker run --rm --read-only --tmpfs /tmp -e OPENROUTER_API_KEY -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN -e AZATHOTH_DATABASE $IMAGE worker run --queue-url $QUEUE --allow-input-bucket azathoth-inputs/requests/ --heartbeat-file /tmp/azathoth-heartbeat
```

Inputs given by reference are kept by their digest in the database unless
`AZATHOTH_CONTENT_STORE` names an S3 bucket and prefix for them, which keeps
their bytes out of the database
(see [AZATHOTH_CONTENT_STORE](../src/azathoth/cli/README.md#azathoth_content_store)):

```bash
docker run --rm --read-only --tmpfs /tmp -e OPENROUTER_API_KEY -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN -e AZATHOTH_DATABASE -e AZATHOTH_CONTENT_STORE=s3://azathoth-content/evidence $IMAGE worker run --queue-url $QUEUE --allow-input-bucket azathoth-inputs/requests/ --heartbeat-file /tmp/azathoth-heartbeat
```

```powershell
docker run --rm --read-only --tmpfs /tmp -e OPENROUTER_API_KEY -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN -e AZATHOTH_DATABASE -e AZATHOTH_CONTENT_STORE=s3://azathoth-content/evidence $IMAGE worker run --queue-url $QUEUE --allow-input-bucket azathoth-inputs/requests/ --heartbeat-file /tmp/azathoth-heartbeat
```

Each settled message is one line of JSON on stdout. Several workers share
a queue only through a database they all reach, so `AZATHOTH_DATABASE`
names PostgreSQL (step 2); workers on one SQLite file each wait their turn
for it.

`docker stop` sends SIGTERM, and the worker drains: it hands the job it is
running back to the queue for another worker to resume, and exits with 0.
Docker waits 10 seconds by default before killing it, which can be less than
a drain takes, so give it longer:

```bash
docker stop --time 60 <CONTAINER>
```

```powershell
docker stop --time 60 <CONTAINER>
```

A health check runs `worker health` inside the container:

```bash
docker exec <CONTAINER> azathoth worker health --heartbeat-file /tmp/azathoth-heartbeat
```

```powershell
docker exec <CONTAINER> azathoth worker health --heartbeat-file /tmp/azathoth-heartbeat
```

On Amazon ECS, the same command is the container's `healthCheck`, and a
`stopTimeout` of 60 seconds gives a drain room:

```json
{
  "command": ["worker", "run", "--queue-url", "https://sqs.us-east-1.amazonaws.com/123456789012/azathoth-jobs", "--heartbeat-file", "/tmp/azathoth-heartbeat"],
  "healthCheck": {"command": ["CMD", "azathoth", "worker", "health", "--heartbeat-file", "/tmp/azathoth-heartbeat"]},
  "stopTimeout": 60
}
```

Give the queue a dead-letter queue, so a message that keeps stopping
workers is moved aside rather than received forever.
[Running on AWS](aws.md) deploys all of this, the queues, the dead-letter
queue, the service and its IAM, from one template.

## 9. Serve Workflows Over MCP

The image also holds `azathoth-mcp`, which offers promoted workflows as
Model Context Protocol tools to AI clients (ADR 0111). Its command is not
the image's entrypoint, so it is started through tini by name; see
[In the Container](mcp.md#8-in-the-container).

## Building the Image Yourself

From a clone of the repository, `docker build` builds the image from the
checkout, with nothing else prepared:

```bash
docker build --tag azathoth .
docker run --rm azathoth --version
```

```powershell
docker build --tag azathoth .
docker run --rm azathoth --version
```

[Contributing](../CONTRIBUTING.md#container-tests) covers testing it.

## Verifying the Image

Each release's image is signed, and carries an SBOM and a record of how it
was built (ADR 0109). With [cosign](https://docs.sigstore.dev/cosign/system_config/installation/),
check that an image is the one Azathoth's release workflow built for its
tag:

```bash
cosign verify ghcr.io/eldritchinc/azathoth:1.7.6 --certificate-identity https://github.com/EldritchInc/azathoth/.github/workflows/release.yml@refs/tags/v1.7.6 --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

```powershell
cosign verify ghcr.io/eldritchinc/azathoth:1.7.6 --certificate-identity https://github.com/EldritchInc/azathoth/.github/workflows/release.yml@refs/tags/v1.7.6 --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

For another version, change the version in both places. Docker shows the
SBOM, the list of every package in the image:

```bash
docker buildx imagetools inspect ghcr.io/eldritchinc/azathoth:1.7.6 --format "{{ json .SBOM }}"
```

```powershell
docker buildx imagetools inspect ghcr.io/eldritchinc/azathoth:1.7.6 --format "{{ json .SBOM }}"
```

## Upgrading and Cleaning Up

To upgrade, pull the new version, then run `init` on your volume once, so it
gets any new standard tools. With a PostgreSQL database, run it once against
the database instead, from any one container, before the others use it: it
upgrades the schema if the new version needs a newer one.

```bash
IMAGE=ghcr.io/eldritchinc/azathoth:<VERSION>
docker pull $IMAGE
docker run --rm -v azathoth-data:/var/lib/azathoth $IMAGE init
```

```powershell
$IMAGE = "ghcr.io/eldritchinc/azathoth:<VERSION>"
docker pull $IMAGE
docker run --rm -v azathoth-data:/var/lib/azathoth $IMAGE init
```

To remove everything, including the database, delete the volume and the
image:

```bash
docker volume rm azathoth-data
docker image rm $IMAGE
```

```powershell
docker volume rm azathoth-data
docker image rm $IMAGE
```

## Troubleshooting

**An error ending in `unable to open database file`**: the database's folder
isn't writable by the container's user. Use a named volume (step 2), or, on Linux, make the
folder you mount belong to uid 10001.

**`Connection refused`** from `init` with a PostgreSQL URL naming
`localhost`: inside a container, `localhost` is the container itself. Name
the server's host, or `host.docker.internal` for a server on your own
machine.

**A document you import can't be found**: its path is outside the
container. Mount the folder that holds it, and pass the path
inside the container (step 3).

**A job is rejected as `invalid_request`** although the request is fine:
`docker run` was given `job run -` without `-i`, so the container read an
empty standard input (step 5).

**`Value must be valid JSON`** for an `--input` value on Windows: you are in
Windows PowerShell 5.1. Use PowerShell 7.
