# Changelog

Each release of Azathoth, newest first. Every change of substance was made by
an [architecture decision](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/README.md), linked from its entry. The
release dates are on the
[GitHub releases](https://github.com/EldritchInc/azathoth/releases) and on
[PyPI](https://pypi.org/project/azathoth-ai/#history).

## Unreleased

Azathoth 1.8 runs child workflows in their parent's process. A map of 100
items started 100 processes, each loading Azathoth and asking every provider
for its models; it now starts none, and asks each provider once. It also
stores a run's context once: a run of 100 steps took 9,592 KiB, and now
takes 359 KiB. Each step is given only what it reads, and spend prices
every call at the price in effect when it ran. Tools say what they do and
what data they may be given, and an instance can refuse what they do. An
operator can cap what the instance spends on models, and a call that would
cross a cap is refused before its model is asked. And workflows gain a wiki:
the engine keeps what they submit and what the instance's judge decides,
works out what stands, and shows each run only the evidence its caller may
see. Steps and operators recall what it knows by a name or a description,
with how far to trust each claim. A step can check another on a model of
its own, never the one whose work it checks. And a step can declare the
memory it reads, from the wiki and from a mutable context of keyed values
that runs and operators set, read as its run reads and recorded with it.
Runs can act for an agent, with a slice of that memory of its own, and
stop when it is paused, stopped or ended. An agent can be launched and kept
working, its spend reported and capped on its own, and granted to read
another agent's memory, and the context is compacted by a workflow the
instance names, one compartment group at a time. A tool step whose tool only
reads may replay its recorded outputs too. SQLite keeps a connection for
each thread, so a write on Windows no longer pays to open the file.

### Child Workflows

- A fourth tool runtime, `workflow`, invokes child workflows in the
  parent's process ([ADR 0159](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0159-run-child-workflows-in-their-parents-process.md)). A child is invoked as
  `azathoth workflow invoke` would invoke it: it runs its promoted
  production state, records its own invocation, run and lineage, runs under
  its step attempt's key, and is refused beyond 8 levels. It reaches every
  provider its parent does, with nothing to grant.
- `run_workflow`, `loop_workflow` and `map_workflow` each gain a workflow
  implementation beside their process one. They take the same inputs, give
  the same outputs and report the same failures, word for word.
- A step that names no runtime runs its children in process. The editor
  writes steps that way, so steps written with 1.7's editor run their
  children in process too, once `azathoth init` installs the new tools. A
  step that names `process`, as every example does, keeps a process for
  each child.
- A map in process whose budget runs out cancels the children still
  running, rather than leaving them to finish; they are resumed with their
  parent.
- Two refusals read differently: "Only process, MCP and workflow tool
  implementations may declare a timeout." and "Tool implementations other
  than MCP and workflow ones must declare a source." The supported runtimes
  are `context, mcp, process, python, wiki, workflow`, with the wiki's and
  the mutable context's (below).
- `loop_workflow` in process refuses a `child_timeout_seconds` that is not
  a positive number, as `map_workflow` does. Its process implementation
  failed on one as it started.
- `run_workflow` 1.1.0, which 1.7.6 shipped, gains a workflow
  implementation too. In process, `run` gives the child the
  `child_timeout_seconds` its call says, refusing what the process
  implementation refuses in its words, and otherwise 55 seconds, as
  `run_workflow` 1.0.0's process implementation does.

### Prices Over Time

- Spend prices each call that was not billed at the price in effect when it
  ran: its recorded tokens at its provider's own price as last observed by
  then, else the prices document's ([ADR 0162](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0162-price-spend-at-the-price-in-effect-when-each-call-ran.md)). A call unpriced when
  it ran is priced once its price is given, dated, and a corrected price
  corrects every call made at it. What each call recorded is kept beside
  it, and a billed cost is never priced again.
- `azathoth spend` says what the calls cost "at prices then" beside what
  they recorded, wherever the two differ. The service API's spend totals
  gain `estimated_then_usd` and `unpriced_then_calls`, and the CSV two
  trailing columns of the same names, empty where nothing differs.
- The prices document's version 2 dates each model's prices, each in effect
  `from` a date or a time `until` another. Version 1 documents are read as
  they always were, their prices in effect at every time.
- A step and a judge call record the prompt tokens their provider read from
  its prompt cache and wrote there, and a decision step the effort its
  model was asked for.

### Steps Given What They Read

- A step is given the run's initial context, then the latest event of each
  type it reads by name, then the inputs bound for it
  ([ADR 0161](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0161-give-each-step-only-what-it-reads.md)). It was given every event every earlier step produced.
  Its evidence now records what went into it and what came out, and every
  prompt the shipped workflows send is unchanged.
- A strategy declares the event types it reads by name as `context_reads`
  (`ReadsContext`): a prompt or decision template the types its event-field
  bindings name, `EventFieldStrategy` its one type, and a tool or a fixed
  prompt none.
- A strategy of your own that reads the run's context without declaring it
  no longer finds what it read: "No context event found with type
  'note.written'." Declare `context_reads` to read it.

### What Tools Do and May Be Given

- A tool implementation declares what it may do beyond returning its
  output, as `side_effects` (`read`, `write`, `delete`, `send` and
  `spend`), and the labels of the data it may be given, as `data_labels`
  ([ADR 0163](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0163-declare-what-a-tool-does-and-what-it-may-be-given.md)). One that declares no side effects may do anything,
  and one that declares no labels may be given public and internal data,
  never restricted. An implementation that declares neither keeps its
  digest.
- Every standard tool declares both: `split_s3_object` may read and write,
  `read_s3_object` may read, and the rest do neither; each may be given
  data of every label. `azathoth init` installs their new versions.
- `azathoth tool implementation-show` prints `Side Effects` and `Data
  Labels`, and the service API's `ToolImplementationDetail` carries
  `side_effects`, `side_effects_declared`, `data_labels` and
  `data_labels_from`.
- `azathoth tool policy <IMPLEMENTATION_ID> --data-labels <LABELS>`, and
  `tools.declare_data_labels`, declare the labels one implementation may be
  given on this instance, whatever its document says, recording who
  declared them and when. `--clear` returns it to its own.
- `azathoth tool refuse --side-effects send,spend`, and
  `tools.refuse_side_effects`, refuse those side effects for the instance;
  `azathoth tool allow`, and `tools.allow_side_effects`, allow them again.
  On a remote, all three are `declare_policy` actions, audited as
  `tool_policy_declared`, `tool_side_effects_refused` and
  `tool_side_effects_allowed`.
- A tool step whose tool may do something refused runs nothing, and one
  whose tool may not be given the run's data sends nothing. Either fails
  before any input file is written or any process starts, naming the tool
  and the command that would let it run. A step that names no
  implementation runs the first that may. `runs.readiness` says so, and a
  production caller is told why, as for models.
- A tool of your own that declares no labels, run on restricted data, now
  fails: "Step <STEP_ID> sent nothing. Tool <TOOL> (implementation
  <IMPLEMENTATION_ID>) may not be given restricted data: it does not
  declare the labels it may be given, so it may be given only public and
  internal data." Declare its `data_labels`, or declare them here with
  `azathoth tool policy`. Refusing any side effect refuses every tool that
  declares none, since it may do anything.

### Budgets

- Every model call is written to the spend ledger as it is answered: the
  model asked and the one that answered, its tokens, its cost, and, for a
  step's call, its run and the root of its tree ([ADR 0164](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0164-cap-what-an-instance-spends-on-models.md)).
  Judges' calls and embeddings are written too.
- `azathoth budget set` sets a budget `--per-run` (with `--workflow
  <WORKFLOW_ID>`, of one workflow's runs), `--per-day`, `--per-week` or
  `--per-month`, in US dollars, recording who set it and when. `budget
  show` lists them, and `budget clear` clears one. A budget per run counts
  a run and every child it starts; the others count UTC calendar periods,
  a week from Monday. The service API's `budgets` does the same. On a
  remote, setting and clearing is the new `set_budget` action, audited as
  `budget_set` and `budget_cleared`.
- Before a call held to a budget is asked, Azathoth works out what it may
  cost: its prompt's tokens, counted high, at the input price, and the
  output allowance at the output price. The allowance is 4,096 tokens
  until `azathoth budget set --output-allowance <TOKENS>` sets it.
- A call whose cost would take spend past a budget is refused before its
  model is asked, and its step fails without retrying: "Step <STEP_ID>
  asked nothing. Model <MODEL> may cost up to $0.0615, which would take
  spend past the budget per day of $5.00: $4.98 spent and $0.005 reserved
  today (UTC)." A judge refused ends judging, a production caller is told
  why, and the service API's embed raises `api.BudgetExceededError`, code
  `budget_exceeded`.
- `azathoth workflow run --budget-usd <USD>`, and `runs.run(budget_usd=...)`,
  hold one run and every child it starts to a budget below the budget per
  run; one above it is refused before the run starts. `runs.readiness`
  says, as `spent_budgets`, each budget per day, week or month already
  spent.
- Under any budget, a model with no price, or a prompt that shows an image
  or a document, is refused, since what it may cost cannot be told before
  it is asked. A model on your own hardware priced at zero runs. With no
  budget set, nothing is refused.

### The Wiki

- Workflows gain the mechanics of a wiki ([ADR 0165](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0165-give-workflows-the-mechanics-of-a-wiki.md)).
  A submission proposes claims about subjects, with the evidence for them,
  each item filed in the compartments its workflow names. The instance's
  judge, a workflow, accepts, rejects or finds it insufficient, and each
  verdict names the judge revision that made it. Nothing is changed or
  removed: what stands for a subject is worked out from every claim
  accepted, corrected, overlaid, retired or expired. The engine reads no
  meaning into a source, a compartment or a kind of evidence.
- A fifth tool runtime, `wiki`, and three standard tools reach the wiki from
  a step: `wiki_submit`, `wiki_receipt` and `wiki_read`. `azathoth init`
  installs them.
- Only a production tree writes to the wiki. A step of a tree started by
  `workflow run` submits to that tree's own memory, which only it reads, no
  judge decides, and `run prune` removes with it.
- Every root run records who started it, as a `workflow.run.caller` event,
  last in its initial context: `AZATHOTH_AUTHOR` or the operating system
  user on the command line, the instance's author through the service API,
  and on a remote the principal it authenticated. A child's lineage
  carries its root's, with whether the tree is production. The queue
  worker records none.
- A run reads the wiki as its caller: the compartment `everyone`, their
  own, `caller:<principal>`, and the compartments granted them, never
  evidence more sensitive than its own label. It is shown only what it
  works out from evidence it may see. Evidence its source says came from
  the caller is attested only when the caller was authenticated.
- `azathoth wiki subjects`, `show`, `history`, `submissions` and `receipt`
  read the wiki in every compartment; `wiki submit <FILE>` submits outside
  any run; and `wiki grant`, `revoke` and `grants` change and list the
  compartments each principal's runs read, recording who granted each. The
  service API's `wiki` does the same. On a remote, reading is the new
  `read_wiki_evidence` action, with `read_restricted` too for restricted
  evidence, submitting `submit_wiki` and granting `grant_wiki`, audited as
  `wiki_read`, `wiki_submitted`, `wiki_granted` and `wiki_revoked`.
- A submission waits until the instance's judge decides it.
- Evidence seen again is kept once and counted ([ADR 0166](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0166-keep-evidence-seen-again-once-and-count-it.md)):
  each item is named by what it says, from whom, where it is filed, of what
  kind, whether attested and its label, and keeps how often it was seen and
  when and by which run first and last. The same submission made again is
  kept once and counted while it waits, was refused, or was accepted and
  its claims still stand. 1,000 runs making the same submission took
  2,452 KiB, and now take 356 KiB.
- `azathoth wiki submit` says when it made a submission again, "Submitted
  <SUBMISSION_ID> again; it has been made 3 times, and was accepted.", and
  `wiki submissions`, `show`, `history` and `receipt` say how often each
  was made. A count never makes a weight stale.
- A subject's page is worked out from the claims the wiki accepted, never
  written ([ADR 0167](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0167-work-out-pages-links-and-topics-from-claims.md)):
  what stands in each scope, the subjects it links to and that link to it,
  the topics it is in and, for a topic, its members, each from evidence the
  reader may see. A linked subject is named only when something of it is
  visible. A summary of the page is written from its claims alone.
- A claim may link its subject to another in `links_to`, and a subject is
  in a topic when its claim in the scope `topic:<id>` links to it. Topics
  nest, and are walked 1 to 8 levels.
- The standard tool `wiki_page` reads a page and its summary from a step,
  as its run. `azathoth wiki page` and `wiki topic`, and the service API's
  `wiki.page` and `wiki.topic`, read them in every compartment; on a
  remote they are `read_wiki_evidence`, with `read_restricted` too for
  restricted evidence.

### Running the Judge and the Weigher

- The wiki names a workflow to judge it and one to weigh it, each with the
  models its runs may use ([ADR 0169](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0169-run-the-judge-and-the-weigher-the-wiki-names.md)):
  at least one judge model, a language model, and at least one decision
  model. `azathoth wiki judge` and `wiki weigher` `show`, `set` and `clear`
  name them, and every naming is kept. A workflow is named only when its
  schemas take what the role is given and allow every answer, as published
  in `docs/schemas`.
- A run started for a role may use only the models it was given, and so
  may every child it starts. A step asking any other model sends nothing.
- `azathoth wiki judge run` runs the judge on each waiting submission,
  oldest first, and keeps each verdict with its run. A run that fails, or
  answers with no verdict, is kept as an attempt and skipped until
  `--retry`; a budget's refusal ends the pass. `wiki receipt` lists the
  attempts.
- `azathoth wiki weigher run` weighs each standing claim with no weight
  from the weigher's revision, and each whose evidence has been seen twice
  as often as when it was weighed. A later weight is kept beside the
  earlier one.
- `wiki judge waiting` and `wiki weigher waiting` say what a pass would run
  next, running nothing.
- A verdict's reasons are shown only to who may see everything its judge
  was given. `wiki receipt --no-reasons` shows the decision and when, and
  the receipt a submission gets never says why.
- When a claim a verdict rested on stops standing, each judging pass makes
  that submission again for the next pass to judge again, naming what
  broke it, and lists it under "To judge again". Deciding it ends the old
  claims, unless the evidence is found insufficient, and what rested on
  them is judged again in turn.
- What is under review is flagged with why in `wiki show`, `wiki page` and
  `wiki receipt`, and in the service API's readings, pages and receipts.
- On a remote, naming and running them is the new `judge_wiki` action,
  with `read_restricted` too for a pass over restricted evidence, audited
  as `wiki_workflow_set`, `wiki_workflow_cleared`, `wiki_verdict` and
  `wiki_weight`.

### Recalling From the Wiki

- Each claim shown says how far to trust it ([ADR 0170](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0170-recall-what-the-wiki-knows-and-how-far-to-trust-it.md)):
  whether it is `accepted`, `under_review` or `ended`, the weight of it by
  the weigher in production, the kinds of evidence the reader may see that
  it rests on and how often each was seen, naming no one, when that
  evidence was last given, and whether its lifetime ran out. `wiki show`
  and `wiki page` print it under `Veracity`.
- The wiki keeps a revision, raised by each change to what a reading
  returns. Readings, pages, topics and recalls say the revision they were
  read at, and are read again when the wiki changed while they were read.
- `azathoth wiki recall` finds subjects by a name or an alias, or else by
  a description: by the embedding model the wiki names, or by the words it
  shares with each subject's name, aliases and page summary. Each match
  prints its summary and how far each claim may be trusted. A reader is
  never told of a subject it may not see.
- `azathoth wiki embedding show`, `set` and `clear` name the embedding
  model, served and authorized, and every naming is kept. Each text's
  vector is kept once per model. When the model cannot be asked, a recall
  matches by shared words and says why.
- The standard tool `wiki_recall` recalls from a step, as its run. A step
  never embeds, so recalling never spends a run's budget.
- On a remote, `wiki recall` is `read_wiki_evidence`, with
  `read_restricted` too for restricted evidence and `run_workflow` too only
  when the recall would embed: a model is named, nothing is named as asked,
  and a text has no vector kept. Naming or clearing the embedding model is
  `judge_wiki`, audited as `wiki_embedding_set` and
  `wiki_embedding_cleared`.

### Distinct Models

- A step names in `distinct_from` the steps whose model it must never run
  on ([ADR 0171](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0171-let-a-step-run-on-a-model-other-than-the-ones-it-checks.md)),
  so a check never runs on the model whose work it checks. It holds both
  ways. The same model at another effort is the same model; the same model
  from another provider is another. A step naming none leaves its
  workflow's digest unchanged.
- A workflow is refused at import when its steps cannot keep it: a step
  naming itself, a step it does not have or a tool step, a tool step naming
  any, and two steps that must differ naming the same fixed model.
- Runs, resumes, benchmarks, experiments and child workflows give each such
  step the first model no step it must differ from took, taking the next
  when that leaves a later step none, and refuse a run that cannot, saying
  what each step could use. A workflow whose first models already differ
  runs on them.
- Production chooses so among each step's approved models, and an
  invocation that cannot fails with the new stable code
  `no_distinct_model`. Optimization never proposes a model a step it must
  differ from runs on.
- `wiki judge set` and `wiki weigher set` refuse a workflow whose steps
  that must differ cannot each have one of the role's models, so a judge
  that checks its draft names at least two judge models.
- A step that ran on a model other than its first says which it passed
  over, in `passed_over` and after its model in `run show`. `workflow show`
  and `workflow production` name the steps each must differ from, and
  `workflow export` keeps them.

### Memory in a Step

- The mutable context keeps keyed values that runs and operators read and
  write ([ADR 0172](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0172-give-a-step-the-memory-it-reads.md)), in slices: the
  instance's, `instance`, and an agent's, `agent:` and its ID. A
  benchmark, an experiment or a run not invoked writes a slice of its own,
  `run:` and its root run's ID, and reads the instance's values with its
  own over them, so it changes nothing another run reads. The last
  writer wins, and every set and unset is kept, never changed or removed.
  Values are filed in compartments and labelled as wiki evidence is, and
  the wiki's grants decide who reads both. Schema version 11 adds
  `context_values` and `context_writes`.
- `azathoth context list`, `show`, `set`, `unset` and `history` read and
  write it, and the service API's `context` does; a `run:` slice is read
  there, never written. On a remote, reading is
  the new `read_context` action and writing the new `write_context`,
  audited as `context_read`, `context_set` and `context_unset`.
- A step whose template renders its prompt or decision may declare
  `reads`: a subject's `page`, the pages it `links` to, a `topic`, what
  the wiki would `recall` of a question, or the `context`'s values. Each
  fills one variable no binding fills, up to `max_tokens`, cut saying how
  many lines were. A subject or question is named, or the input that holds
  it. `workflow show` lists them under the step, and a step that declares
  none serializes as it always did.
- A step is read its memory as its run reads, once its inputs are bound,
  and given it in its own context as `memory.read` events, never the run's
  log. A read that cannot be read fails the step once.
- A step run keeps what each read read, its revision and the digest of
  what the step was shown, as `reads`; `run show` names them after the
  model. A journaled run records them before the step's first attempt, so
  a resumed step is given what it read then. A step whose memory changed
  asks its model anew, since its prompt did.
- The standard `context_get` and `context_set` tools read and write the
  context from a step, on the new `context` runtime, `context_set`
  labelling each write at least as the run is. `context_get`, `wiki_page`
  and `wiki_recall` return a `read` saying what they read. `azathoth init`
  installs the two tools.

### Agents

- An agent is an ID that runs act for, with a name, a status and every
  change ever made to it ([ADR 0174](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0174-run-workflows-for-agents.md)). It is created `active`, paused
  and resumed, stopped and resumed, and ended for ever, which unsets its
  slice of the context and keeps every write. Schema version 11 adds
  `agents` and `agent_changes`.
- `azathoth agent list`, `show`, `history`, `create`, `pause`, `resume`,
  `stop` and `end` manage agents, as the service API's `agents` does. On
  a remote, reading is the new `read_agents` action and changing the new
  `manage_agents`, one of the actions of high privilege, now six, each
  change audited as what it did.
- `workflow run` and `workflow invoke` take `--agent <AGENT_ID>`, and
  `runs.run` and `runs.invoke` take `agent_id`: the run acts for the agent,
  which must be active, and so does every child it starts. `run show`
  prints `Agent ID:`, and `RunDetail` gains `agent_id`.
- `context_get`, `context_set` and a declared `context` read take `slice:
  "agent"`, reaching the slice of the agent the run acts for. A tree not
  started for production writes `run:<ROOT_RUN_ID>/agent:<AGENT_ID>` and
  reads the agent's values with those over them. A read of the instance's
  slice is kept as before, digests and all.
- A run checks its agent before each step. A paused agent stops a root run
  there, journaled as `run.paused`, and `agent resume` carries it on; a
  stopped or ended agent halts a run there as `agent_stopped` or
  `agent_ended`. `agents.paused_runs` names the runs a pause stopped.

### Agent Loops

- A paused agent's children stop as its root does, before their next step
  ([ADR 0175](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0175-keep-agents-working.md)). The step that started each records no failure and is not
  retried, and resuming the root resumes its tree. `agents.paused_runs`
  names roots alone, each with `paused_children`. A command whose run was
  paused exits with status 75.
- Each model call names the agent its tree acts for, in
  `model_spend.agent_id`. `azathoth spend --agent <AGENT_ID>` reports one
  agent's spend, and `spend.report` takes `agent_id`.
- A budget per day, week or month can name an agent: `azathoth budget set
  --per-day 5 --agent <AGENT_ID>` caps that agent's calls alone, beside the
  instance's budgets. `budgets.set` and `budgets.clear`
  take `agent_id`.
- `azathoth agent launch` creates an agent and invokes its launch workflow
  for it, stopping the agent when the launch does not succeed. `agent
  create --loop` and `agent loop` name the workflow an agent loops on, a
  `looped` change. The service API gains `agents.launch` and
  `agents.set_loop`, audited as `agent_launched` and `agent_looped`.
- `azathoth agent run <AGENT_ID>` invokes the agent's loop workflow every
  `--every` seconds, `--times` times or until stopped, backing off after
  failures. It waits while the agent is paused and ends once it is stopped
  or ended.
- `azathoth agent grant <READER_ID> --reads <AGENT_ID>` lets one agent's
  runs read another's slice, with `slice: "agent:<AGENT_ID>"` on
  `context_get` or a declared `context` read, and `agent revoke` takes it
  back; `agent grants` lists them. No step writes another agent's slice.
  Schema version 11 adds `agent_grants`, and the service API gains
  `agents.grant`, `agents.revoke` and `agents.grants`, audited as
  `agent_granted` and `agent_revoked`.

### Context Compaction

- The instance names a compactor, a workflow given one compartment group
  of a slice at a time and returning the keys to set and unset to keep
  what matters ([ADR 0176](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0176-compact-the-mutable-context.md)). `azathoth context compactor show`, `set`
  and `clear` name it, refusing a workflow whose schemas do not fit
  `docs/schemas/context-compactor-input.json` and
  `context-compactor-output.json`.
- `azathoth context compact` compacts a slice as it stood when the
  compaction started, one production run for each group written since its
  last compaction, labelled as the group is, and never given another
  group's values. Each answer is written by its run; a key written since
  keeps that later write. A run that fails or answers a key of another
  group is kept as an attempt, and the compaction is carried on by running
  it again. Schema version 11 adds `context_workflows`,
  `context_compactions` and `context_compaction_attempts`.
- `azathoth context fold` removes, from this machine's database, the
  writes a finished compaction superseded, keeping each key's latest
  write; it takes no `--remote`. `run prune` removes a pruned tree's own
  `run:` slices.
- On a remote, naming, clearing and compacting are the new
  `compact_context` action, audited as `context_compactor_set`,
  `context_compactor_cleared` and `context_compacted`, and one of the
  actions of high privilege, now seven; compacting a slice holding
  restricted values asks `read_restricted` too.
- `examples/workflows/context-compactor.json` is a compactor to start from.

### Tool Replay

- A tool implementation may say it is `replayable` when it declares its
  side effects and they are `read` at most, with no content inputs or
  extraction ([ADR 0177](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0177-replay-tool-steps.md)); `tool implementation-show` says so. The
  standard `wiki_read`, `wiki_page` and `wiki_recall` are replayable from
  their implementations' version 1.1.0.
- A tool step may name `replay`, and replays a replayable tool's recorded
  outputs as a step asking a model replays its answers: slots, scopes,
  production, labels, retries, eviction, `latest` and `off`. A step naming
  `replay` whose tool is not replayable is refused when its candidate is
  made.
- A tool's key is `tool_replay_key`: the implementation's digest, its
  inputs, and what it reads at. The wiki's tools read at the wiki revision,
  the reader, the caller and a trial tree, so a changed wiki asks again and
  no output crosses callers.
- `workflow replays` counts tool steps, as `kind` `tool`, and every step's
  `saved_seconds`; a workflow's summary counts its `tool_steps`.

### SQLite Connections

- Each thread keeps one connection to an SQLite file, shared by every
  repository on it, rather than opening the file for each transaction
  ([ADR 0173](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0173-keep-an-sqlite-connection-for-each-thread.md)). A write transaction took about 3.2 ms on Linux and
  takes 0.8; a read took 0.08 ms and takes 0.01. On Windows a thousand
  submissions made again took 140 seconds and take 27.
- `close()` on an SQLite database closes every connection the process holds
  to the file, each once its transaction ends, which empties its `-wal`.
  Copy, move or replace a file only once the instance on it is closed, or
  copy it through SQLite's backup API.
- CI's Windows job turns off Defender's real-time scanning and takes about
  15 minutes rather than 39; every test job runs with `--dist worksteal`,
  reports what an SQLite transaction costs under "timings", and stops
  after 25 minutes.

### Runs Stored Once

- A run's final context is its log, and every other context it records is
  stored as the prefix of the log it begins with and the events after it
  ([ADR 0160](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0160-store-a-runs-context-once.md)). Each step repeated the run's context up to its layer,
  so a run's record grew with the square of its steps; it now grows with
  its steps. A run reads back exactly as it was recorded.
- A run's journal is stored the same way, against the run's initial context
  and the events of each layer it committed.
- Runs and journals recorded before 1.8 read as written. `azathoth run
  compact` stores them once, a batch at a time (`--batch-size`, 100 by
  default), and is finished by running it again if it is stopped. `azathoth
  init` says how many are left: "3 runs and 2 journals were stored before
  1.8; azathoth run compact stores each once."
- `azathoth run prune --before <DATE_OR_TIME>` removes the runs that
  finished before then, with their journals, evaluations and replay
  answers, and `--dry-run` says what it would remove. It keeps any run that
  production, a benchmark's execution, an experiment, a benchmark case or a
  person's feedback names, or that holds an answer replay could still give,
  with every run in its tree.
- `run compact` and `run prune` act on this machine's database and take no
  `--remote`.
- Azathoth 1.7 cannot read the runs 1.8 stores. Once 1.8 has written to an
  SQLite database, do not open it with 1.7 again.

### Upgrading From 1.7

Upgrade, and run `azathoth init` as after every upgrade:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows: 1.8 of it requires 1.8 of
`azathoth-ai`.

The database schema moves from version 10 to version 11, which adds the
tables of:

- the data labels an operator declares each tool implementation may be
  given, and the side effects the instance refuses ([ADR 0163](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0163-declare-what-a-tool-does-and-what-it-may-be-given.md));
- the spend ledger of every model call, and the caps an operator sets on
  spend ([ADR 0164](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0164-cap-what-an-instance-spends-on-models.md));
- the wiki's subjects, submissions, verdicts and claims ([ADR 0165](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0165-give-workflows-the-mechanics-of-a-wiki.md));
- the mutable context's values and every write to them ([ADR 0172](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0172-give-a-step-the-memory-it-reads.md)), and
  the workflows that compact it and what they compacted ([ADR 0176](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0176-compact-the-mutable-context.md));
- agents and every change to one ([ADR 0174](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0174-run-workflows-for-agents.md)), and the grants of one
  agent's memory to another ([ADR 0175](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0175-keep-agents-working.md)).

An SQLite file is upgraded the first time it is used. A PostgreSQL database
refuses every command until `azathoth init` has run once, from any one
machine, and 1.7 refuses it after that, so upgrade Azathoth on every machine
first. `init` keeps everything the database holds.

`azathoth init` installs the new standard tools, `wiki_submit`,
`wiki_receipt`, `wiki_read`, `wiki_page`, `wiki_recall`, `context_get` and
`context_set`, and new versions of the others, which declare what they do
and run child workflows in process. It also says how many runs and journals
were stored before 1.8, and `azathoth run compact` stores each once.

What you may notice:

- A step is given only the events it reads by name. A strategy of your own
  that reads the run's context must declare `context_reads`.
- A step that names no runtime runs its child workflows in process, as
  steps written with 1.7's editor do, once `init` has installed the new
  tools.
- A tool implementation of your own that declares no data labels may be
  given public and internal data, never restricted, so on a run holding
  restricted data its step sends nothing. Declare its `data_labels`, or
  give it them with `azathoth tool policy`.
- `azathoth spend` prices each call that was not billed at the price in
  effect when it ran, beside what it recorded.
- A run started with `--replay latest` replays the standard wiki tools'
  recorded outputs too, as it replays a model's answers.
- Azathoth 1.7 cannot read the runs 1.8 stores. Once 1.8 has written to an
  SQLite database, do not open it with 1.7 again.

Nothing else changes until you set it. No budget refuses a call until one
is set. The wiki holds what workflows submit to it, and decides nothing
until the instance names a judge. A run acts for an agent only when it is
started for one, and no slice of the context is compacted until the
instance names a compactor.

## 1.7.6

Azathoth 1.7.6 waits for a model that thinks before it answers. It gave up
on OpenRouter's and Bedrock's after 30 seconds, and the AI Gateway's after
60, while the providers reached on their own keys waited 600, so a thinking
model failed on one provider and answered on another. A child workflow run
by `run_workflow` had 55 seconds, whatever it called.

This release changes what the image runs on AWS: the stack's workers give
an OpenRouter or Bedrock call 600 seconds. Release validation requires a
release that changes what the stack runs to be deployed to an AWS sandbox
before it ships, and no sandbox was available, so this release was not
deployed. The template was read, the worker run against botocore's
`Stubber` and the S3 tools against a stand-in for S3, as for every
release; what only a real deployment proves, that the stack's workers run
jobs on real SQS and S3, is unproven for 1.7.6, as what 1.7.1, 1.7.0,
1.6.0, 1.5.0, 1.4.0 and 1.3.0 left unproven still is
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

1.7.6 is made from `release-1.7` while 1.8 is under way on `main`.

### Model Call Timeouts

- Every hosted provider waits 600 seconds for a model's answer: OpenRouter,
  Bedrock, the AI Gateway, Anthropic, OpenAI, Google, Mistral, xAI and
  NanoGPT.
- `AZATHOTH_MODEL_TIMEOUT_SECONDS` sets another number of seconds for all
  of them
  ([Giving a Model Call Longer](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#optional-giving-a-model-call-longer)).
  A server on your own hardware keeps the timeout its local models document
  gives it.
- Listing a provider's models never waits more than 30 seconds, whatever a
  call may take, so `azathoth model list` stays quick. OpenRouter's and the
  AI Gateway's listings were given their call timeout before.

### Child Workflows

- `run_workflow`, `loop_workflow` and `map_workflow` grant their child
  `AZATHOTH_MODEL_TIMEOUT_SECONDS`, so a child waits for a model as long as
  its parent does.
- `run_workflow` 1.1.0 takes `child_timeout_seconds`, 55 when a step does
  not give it, and declares a 24-hour timeout, as `loop_workflow` does, so a
  step can give a child that calls a thinking model the time it needs
  ([run_workflow](https://github.com/EldritchInc/azathoth/blob/main/src/azathoth/standard/README.md#run_workflow)).
  A workflow that names `run_workflow` 1.0.0 runs as it did; to give its
  child longer, name 1.1.0 in the step.

### Upgrading From 1.7.5

Upgrade, and run `azathoth init` as after every upgrade:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows.
The database schema is unchanged, at version 10, and so is the service
API.

`azathoth init` installs `run_workflow` 1.1.0, and new revisions of
`run_workflow` 1.0.0, `loop_workflow` 1.1.0 and `map_workflow` 1.0.0 that
grant the timeout, under the same versions. Until it runs, a child workflow
waits 600 seconds for a model whatever its parent's timeout, and a run whose
step names `run_workflow` 1.1.0 fails with
`No tool definition satisfies requirement 'run_workflow'.`

What you may notice:

- A call to a provider that has stopped answering fails after 600 seconds
  where it failed after 30 or 60, so a step's retries take longer to run
  out. Set `AZATHOTH_MODEL_TIMEOUT_SECONDS` lower to fail sooner.
- Bedrock tries a call up to three times, so a Bedrock call that never
  answers can take up to three times its timeout to fail.
- `loop_workflow` and `map_workflow` give each child 600 seconds unless
  their settings say otherwise. A child whose model now takes that long
  needs a larger `child_timeout_seconds`.
- A value of `AZATHOTH_MODEL_TIMEOUT_SECONDS` that is not a number of
  seconds above 0 stops every command that reaches a model, with exit
  status 1:

  ```text
  AZATHOTH_MODEL_TIMEOUT_SECONDS must be a number of seconds above 0, not 'ten'.
  ```

## 1.7.5

Azathoth 1.7.5 names a step's cost in a run report only where Azathoth
knows one. 1.7.4 printed every tool step's recorded $0 as a cost whose
basis was not recorded. A tool calls no model, so its own work costs
nothing Azathoth knows of, and `azathoth spend` counts none. It changes no
step's behavior and nothing a run records, and the AWS stack runs nothing
differently, so it was not deployed to an AWS sandbox
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

### Costs in Run Reports

- `workflow run` and `run show` name no cost for a step that called no
  model and started nothing that cost anything, such as a tool's. A tool's
  own charges, such as an MCP server's for each call, are its server's to
  report: Azathoth does not know them, and `azathoth spend` does not count
  them.
- A step that called no model but started child runs, as `run_workflow`
  does, carries what they cost, summed whatever their basis. Its report
  names that as `Child Runs Cost`, saying billed and estimated are together
  there and that `azathoth spend` keeps them apart.
- A model call's cost is named as 1.7.4 names it: `Billed Cost`,
  `Estimated Cost`, or `Cost` saying how it is known was not recorded.

### Upgrading From 1.7.4

Upgrade, and run `azathoth init` as after every upgrade:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows.
The database schema is unchanged, at version 10, and so is the service
API.

## 1.7.4

Azathoth 1.7.4 says how each step's cost is known. `workflow run` and
`run show` printed every step's cost as "Estimated Cost", even one its
provider billed, so a run's own report said otherwise than
`azathoth spend`, which has kept billed and estimated cost apart
[since 1.5](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0132-spend-and-reports.md). It changes no step's
behavior and nothing a run records, and the AWS stack runs nothing
differently, so it was not deployed to an AWS sandbox
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

### Costs in Run Reports

- `workflow run` and `run show` print a step's cost as `Billed Cost` when
  its provider reported what it charged, and `Estimated Cost` when
  Azathoth priced it. The basis is the one `azathoth spend` totals by: the
  call's own, or, for a cost recorded before 1.5, its provider's, so
  OpenRouter's is billed and every other provider's estimated. A cost
  nothing says the basis of is printed as `Cost`, saying how it is known
  was not recorded, and never called one or the other.
- The service API's `StepMetrics` carries the same basis, as `cost_basis`:
  `billed`, `estimated`, or `null` for a step with no cost.

### Upgrading From 1.7.3

Upgrade, and run `azathoth init` as after every upgrade:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows.
The database schema is unchanged, at version 10. `StepMetrics` gains a
field, as the service API grows within 1.x, and a client before 1.7.4
refuses a field it does not know: upgrade a client that reads runs from a
1.7.4 remote, as `run show --remote` does, along with the remote.

## 1.7.3

Azathoth 1.7.3 lets a workflow cite what it fetched. A cited step could
check citations only against a document someone handed the run, so a
briefing drafted from a data service's answers could ask its model for
citations, but nothing checked them against what the service said, and
nothing kept what it said. Now a tool can divide what a step fetched into
segments, and the engine checks every citation against exactly those bytes
and keeps them. Nothing changes for a tool that does not ask for it: every
existing tool definition reads and writes as before, under the same digest.
It changes no template, worker or S3 tool, and the stack runs nothing
differently unless a workflow's own tool names an extraction source, so it
was not deployed to an AWS sandbox
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

1.7.3 is made from `release-1.7`, branched from 1.7.2, while 1.8 is under
way on `main`; its decision record is numbered after `main`'s.

### Citing What a Tool Fetched

- A process tool may name one of its inputs its extraction source, with
  `"extraction_source"` beside its `"extraction_output"`. Its extraction is
  then of the value it was given in that input: a step's output, such as
  an MCP tool's answer. The engine works the source's digest out from the
  value itself, a string from its UTF-8 bytes and any other value from its
  canonical JSON, refuses an extraction of anything else, and keeps both the
  source and the extraction, so a cited step checks every citation against
  exactly what was fetched
  ([ADR 0168](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0168-extract-a-citable-source-from-a-value-a-tool-was-given.md)).
- The extraction's `extraction` resource names the input it was of, as
  `source_input`. A citation of it names the source's digest but no origin,
  since no run received it, so `invocation show --links` has nothing to
  link it to.
- A tool naming an extraction source is refused before it runs where there
  is no content store to keep what it extracts, rather than leave a cited
  step to find the extraction missing.

### Upgrading From 1.7.2

Upgrade, and run `azathoth init` as after every upgrade:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows.
The database schema is unchanged, at version 10. A tool definition that
names an extraction source is refused by Azathoth 1.7.2 and earlier, which
do not know the key, so install 1.7.3 everywhere a workflow using one runs.

## 1.7.2

Azathoth 1.7.2 says why a provider refused to list its models. A refused
listing was reported only as "model discovery request failed", so a revoked
key, a rate limit and an outage read alike. It also stops listing OpenAI's
live models, which no endpoint Azathoth uses will run. It changes no step's behavior,
and the AWS stack runs nothing differently except the text of these errors,
so it was not deployed to an AWS sandbox
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

### Refused Listings

- Listing the models of the AI Gateway, Anthropic, Google, Mistral,
  NanoGPT, OpenAI, xAI or OpenRouter names, when the provider refuses, its
  status and what the provider said, such as "OpenAI model discovery request
  failed with status 401. The provider said: "Incorrect API key provided."".
  A listing that never reached its provider names how it failed, such as
  `ConnectError`. A message that repeats the request's address or headers,
  its key among them, is withheld, as 1.7.1 withholds one that quotes a
  prompt. Bedrock's errors already named botocore's reason.

### OpenAI

- OpenAI's live models, `gpt-live-1` and `gpt-live-1.1`, are not listed.
  Chat completions, the Responses API, realtime and completions all refuse
  them, so 1.7.1 listed models that could never run.

### Upgrading From 1.7.1

Upgrade, and run `azathoth init` as after every upgrade:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows.
The database schema is unchanged, at version 10.

## 1.7.1

Azathoth 1.7.1 fixes what the first users of 1.7.0 found: a model observed
unchanged was recorded again by every command, child workflows reached only
OpenRouter and Bedrock, OpenAI's models served only through its Responses
API were listed though they could never run, and a refused model request
said only its status.

This release changes what the image runs on AWS: the stack's one-off
`init` task removes the observations 1.7.0 repeated, and its workers'
child workflows reach every provider. Release validation requires a
release that changes what the stack runs to be deployed to an AWS sandbox
before it ships, and no sandbox was available, so this release was not
deployed. The template was read, the worker run against botocore's
`Stubber` and the S3 tools against a stand-in for S3, as for every
release; what only a real deployment proves, that the stack's workers run
jobs on real SQS and S3, is unproven for 1.7.1, as what 1.7.0, 1.6.0, 1.5.0,
1.4.0 and 1.3.0 left unproven still is
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

### Stable Fingerprints

- Every set a model of Azathoth's holds, a model's modalities, capabilities
  and efforts and a step's needs among them, is written to JSON sorted.
  Python orders a set of strings differently in every process, so 1.7.0
  gave a model observed unchanged a new fingerprint in each one and
  recorded it again on every command, and gave a step whose needs named two
  or more efforts, modalities or capabilities a different definition digest
  in each ([ADR 0158](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0158-stable-sets-child-grants-and-refusal-messages.md)).
- `azathoth init` removes the provider model observations 1.7.0 repeated,
  keeping the first of each run of identical ones and every one that
  recorded a change, and says how many it removed.

### Child Workflows

- `run_workflow`, `loop_workflow` and `map_workflow` grant a child every
  provider's variables, `AZATHOTH_LOCAL_*` and `AZATHOTH_MODEL_PRICES`, as
  implementations 1.0.6, 1.1.6 and 1.0.1. In 1.7.0 a child workflow
  reached only OpenRouter and Bedrock. A local server's key reaches a child
  when its variable's name starts with `AZATHOTH_LOCAL_` ([ADR 0158](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0158-stable-sets-child-grants-and-refusal-messages.md)).

### OpenAI

- Models OpenAI serves only through its Responses API are not listed: the
  `-pro` and `codex` models, deep research, computer use and OpenAI's
  specialized models, as OpenAI's API reference names them. Azathoth reaches
  OpenAI through chat completions, which refuses them ([ADR 0158](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0158-stable-sets-child-grants-and-refusal-messages.md)).

### Refused Requests

- A refused model, embedding or decision request adds what the provider
  said, on one line and cut to 300 characters, so a 404 from OpenAI says the
  model is served only through the Responses API. A message that quotes the
  request is withheld, so a prompt never reaches an error through it
  ([ADR 0158](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0158-stable-sets-child-grants-and-refusal-messages.md)).

### Upgrading From 1.7.0

Upgrade, and run `azathoth init`, which removes the provider model
observations 1.7.0 repeated and installs the composition tools' new
revisions:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows.

The database schema is unchanged, at version 10. Removing the repeated
observations frees their space inside an SQLite file without shrinking it.
To give it back to the disk, once `init` has run, run this once while
nothing else uses the database, with free space about the size of the
database:

```bash
sqlite3 azathoth.db 'VACUUM;'
```

A PostgreSQL database reuses the space itself.

A workflow whose step's needs name two or more efforts, modalities or
capabilities gets a new definition digest once: a replay window of scope
`step` starts afresh for it, and a remote may show it as changed until it
is pushed. A local server whose key a child workflow should reach needs its
`api_key_variable` named `AZATHOTH_LOCAL_…`.

## 1.7.0

Azathoth 1.7 widens the models a workflow can use. Every provider plugs
into Azathoth the same way, and eleven are reached: OpenRouter, Amazon
Bedrock, the Vercel AI Gateway, servers you run yourself, Ollama,
Anthropic, OpenAI, Google, Mistral, xAI and NanoGPT. Prompt tokens read
from or written to a provider's cache are priced at their own rates, and a
document prices the models a provider does not. A decision step asks a
decision model, such as Jev, typed questions answered with probabilities.
Every provider's embedding models are listed and run, ready for 1.8's
wiki. A model at an effort is a variant of it, named
`provider/model@low`. A step can replay its model's recorded answers
rather than ask again, and Azathoth says what replay saved across every
workflow. The database schema moves from version 9 to version 10, as
Upgrading From 1.6 below says.

This release changes what the image runs on AWS: the stack's one-off
`init` task moves its database from schema version 9 to version 10, and
its workers replay as production does. Release validation requires a
release that changes what the stack runs to be deployed to an AWS sandbox
before it ships, and no sandbox was available, so this release was not
deployed. The template was read, the worker run against botocore's
`Stubber` and the S3 tools against a stand-in for S3, as for every
release; what only a real deployment proves, that the stack's workers run
jobs on real SQS and S3, is unproven for 1.7.0, as what 1.6.0, 1.5.0, 1.4.0
and 1.3.0 left unproven still is
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

### Providers

- A provider plugs in as one `ProviderIntegration`: the variables it
  reads, whether they turn it on, the directory that discovers its models,
  and the registry that runs them. The command line and the service API
  both reach providers through `provider_integrations()`, OpenRouter then
  Bedrock, so a provider added once is reached both ways. A provider that
  is on and cannot be used raises `ProviderSetupError`; Bedrock's errors
  derive from it and keep their classes
  ([ADR 0143](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0143-providers-plug-in-through-one-seam.md)).
- A model's price may say what a prompt token costs when the provider
  reads it from its own prompt cache, and a model's reply says how many of
  its prompt tokens were read that way. A cost Azathoth estimates charges
  those tokens at the cached rate, or at the full input rate when the price
  has none. OpenRouter's replies now say how many tokens it read from
  cache. A price or a reply without them is recorded as before
  ([ADR 0144](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0144-the-vercel-ai-gateway.md)).
- The Vercel AI Gateway is a provider, on when `AI_GATEWAY_API_KEY` holds
  a key. Its language models are discovered from its catalog as
  `ai-gateway/<creator>/<model>`, priced per million tokens with their
  cached rate, and run through its OpenAI-shaped completions; a model that
  reads PDFs is sent them. The key, like every provider's added since, is
  kept as a secret beside the settings OpenRouter and Bedrock have.
  [Connecting the Vercel AI Gateway](https://github.com/EldritchInc/azathoth/blob/main/docs/ai-gateway.md)
  is the guide ([ADR 0144](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0144-the-vercel-ai-gateway.md)).
- `providers.list`, a `read_portfolio` call, says which providers an
  instance reaches: each provider Azathoth knows, in order, whether the
  instance's settings turn it on, the names of the variables it reads and
  its guide, never what they hold. It reaches no provider.
  `azathoth model providers` prints it, for a remote with `--remote`
  ([ADR 0154](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0154-which-providers-an-instance-reaches.md)).

### Models on Your Own Hardware

- `AZATHOTH_LOCAL_MODELS` names a document that declares servers on your
  own hardware, such as vLLM, LM Studio or llama.cpp's server, and the
  models each serves: what each costs per million tokens, zero being free
  at the margin, its limits, its modalities and its capabilities. A server
  that takes a key names the variable that holds it; a document holding a
  key, or naming a server or model twice, is refused
  ([ADR 0145](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0145-models-on-your-own-hardware.md)).
- Local servers are a provider, `local`, on when `AZATHOTH_LOCAL_MODELS`
  names the document. Each server is asked which models it has loaded, and
  each is named `local/<server>/<model>`: listed as declared, or unpriced
  when the document does not declare it, and run through the server's
  OpenAI-shaped completions by the name the server knows it by. A server
  that cannot be reached lists nothing and says so, without stopping the
  command.
  [Running Models on Your Own Hardware](https://github.com/EldritchInc/azathoth/blob/main/docs/local-models.md)
  is the guide ([ADR 0145](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0145-models-on-your-own-hardware.md)).
- Ollama is a provider, on when `AZATHOTH_OLLAMA` turns it on, and found
  where `OLLAMA_HOST` says. Its models that complete prompts are listed as
  `ollama/<model:tag>`, with the context length and capabilities Ollama
  shows, and run through its OpenAI-shaped completions. They are free at
  the margin unless the local models document's `ollama` section prices
  them. Ollama that cannot be reached lists nothing and says so
  ([ADR 0145](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0145-models-on-your-own-hardware.md)).
- A price of zero is free at the margin. A free model is strictly cheaper
  than any paid one, so the optimizer substitutes it when it passes, and
  two free models are not cheaper than each other. A call to one is spent
  as an estimated zero, never an unpriced call. `model show` says
  `free at the margin` for a price of zero, here and on a remote
  ([ADR 0145](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0145-models-on-your-own-hardware.md)).

### Declared Prices

- `AZATHOTH_MODEL_PRICES` names a document that prices models by their full
  identifier, for providers whose listings name no price. A declared price
  fills in only where a model's provider gives none, and never overrides a
  provider's own. The command line and the service API both discover
  models through `provider_directories`, which fills the prices in
  ([ADR 0146](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0146-prices-for-models-their-provider-does-not-price.md)).
- A model's price may say what a prompt token costs when the provider
  writes it to its own cache, and a reply says how many it wrote. An
  estimated cost charges those at the write rate, or at the full input rate
  when there is none. The AI Gateway's catalog gives the write rate. A
  price or a reply without them is recorded as before
  ([ADR 0146](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0146-prices-for-models-their-provider-does-not-price.md)).

### Anthropic

- Anthropic is a provider, on when `ANTHROPIC_API_KEY` holds a key. Its
  models are listed from its own listing as `anthropic/<id>`, with the
  images, PDFs, structured output and limits it gives, and priced by the
  prices document. A prompt is sent to its Messages API; documents are
  cited when a step asks for native citations, and a prompt that shows a
  document or an image asks Anthropic to cache it. Tokens read from and
  written to the cache are counted and priced apart.
  [Connecting Anthropic](https://github.com/EldritchInc/azathoth/blob/main/docs/anthropic.md)
  is the guide ([ADR 0147](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0147-anthropic-reached-directly.md)).

### Providers Reached Directly

- OpenAI is a provider, on when `OPENAI_API_KEY` holds a key. Every model of
  a family that chats in text is listed as `openai/<id>`, a text model of
  unknown limits; models that embed, speak, transcribe, draw, moderate or
  stream audio are not. They run through OpenAI's chat completions, priced
  by the prices document, with the tokens OpenAI read from its cache at the
  cached rate.
  [Connecting OpenAI](https://github.com/EldritchInc/azathoth/blob/main/docs/openai.md)
  is the guide ([ADR 0148](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0148-providers-reached-directly.md)).
- Google's Gemini API is a provider, on when `GEMINI_API_KEY` holds a key.
  Every page of its own listing is read; each model that generates content,
  and does not speak, draw, stream audio or run live, is listed as
  `google/<id>` with its input and output limits. They run through Google's
  OpenAI-compatible chat completions, priced by the prices document.
  [Connecting Google](https://github.com/EldritchInc/azathoth/blob/main/docs/google.md)
  is the guide ([ADR 0148](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0148-providers-reached-directly.md)).
- Mistral is a provider, on when `MISTRAL_API_KEY` holds a key. Each model
  its listing says chats is listed as `mistral/<id>`, with vision and tool
  use as the listing says and its context length. They run through
  Mistral's chat completions, priced by the prices document.
  [Connecting Mistral](https://github.com/EldritchInc/azathoth/blob/main/docs/mistral.md)
  is the guide ([ADR 0148](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0148-providers-reached-directly.md)).
- xAI is a provider, on when `XAI_API_KEY` holds a key. Every model its own
  listing says answers in text is listed as `xai/<id>`, reading images where
  the listing says it does; those that make images or video are not. Each is
  priced as the listing prices it, and the prices document fills in a model
  it leaves unpriced. They run through xAI's chat completions, with the
  tokens xAI read from its cache at the cached rate.
  [Connecting xAI](https://github.com/EldritchInc/azathoth/blob/main/docs/xai.md)
  is the guide ([ADR 0148](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0148-providers-reached-directly.md),
  [ADR 0157](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0157-pricing-xais-models-from-its-listing.md)).
- NanoGPT is a provider, on when `NANOGPT_API_KEY` holds a key. Every model
  its detailed listing does not mark unavailable is listed as
  `nanogpt/<id>`, keeping the maker in NanoGPT's identifier, with its
  limits, modalities and capabilities. Each is priced from the listing,
  with its cache read and write rates converted from per thousand tokens to
  per million. They run through NanoGPT's chat completions.
  [Connecting NanoGPT](https://github.com/EldritchInc/azathoth/blob/main/docs/nanogpt.md)
  is the guide ([ADR 0148](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0148-providers-reached-directly.md)).

### Decision Steps

- A decision model answers typed questions about one input rather than
  completing a prompt: a predicate with the probability that it holds, a
  choice with the value chosen and each value's probability, a score on an
  ordered scale with each level's probability. Its output modality is
  `decision`, so a step asking for a language model never gets one, and
  one asking for decisions gets nothing else. The AI Gateway lists its
  decision models, such as `ai-gateway/typesafe-ai/jev`, as text in and
  decisions out, priced by their input
  ([ADR 0150](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0150-decision-steps.md)).
- A decision model the AI Gateway serves answers at `POST /v1/decisions`:
  the input as text, or text and a JSON object, and every question in one
  request. Answers that do not answer the questions asked, in order, are
  refused, and a refused question is kept as a refusal. A decision's cost
  is the Gateway's bill, or the model's catalog price without one; a
  refused request names its status and the Gateway's error
  ([ADR 0150](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0150-decision-steps.md)).
- A decision step asks a decision model typed questions about its input,
  rendered from context by a template as a prompt step's is. Its output is
  one JSON object keyed by question name, so later steps bind
  `["queue", "choice"]` or `["damaged", "probability"]`. A refused
  question is answered `refused: true`, its other fields null, so its
  bindings still resolve. Its model selection must require
  decision output, and a prompt step's may not; a decision step whose input
  shows content is refused before anything is sent
  ([ADR 0150](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0150-decision-steps.md)).
- A decision step is generated, run, benchmarked, optimized and promoted
  as a prompt step is, among decision models only: the optimizer
  substitutes a cheaper decision model, a promoted step is pinned to the
  decision model it ran on, and production falls back only to an approved
  decision model. The service API's step readiness names its kind
  `decision`, and `workflow show` its type
  ([ADR 0150](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0150-decision-steps.md)).
- `examples/workflows/decision-triage.json` triages a support ticket with
  three questions. [Deciding With Decision Models](https://github.com/EldritchInc/azathoth/blob/main/docs/decisions.md)
  is the guide
  ([ADR 0150](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0150-decision-steps.md)).

### Embedding Models

- An embedding model turns texts into vectors, one per text, all of one
  dimension, priced by the tokens it read. Its output modality is
  `embeddings`, and a model's outputs say its kind: a query finds language,
  decision or embedding models, never two kinds at once. A registry holds
  embedding models beside the others, and `cosine_similarity` says how
  alike two vectors point
  ([ADR 0151](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0151-embedding-models.md)).
- Embedding models reached through an OpenAI-shaped embeddings API share
  one client, `OpenAICompatibleEmbeddingModel`: texts are sent in batches,
  the vectors put back in the order of the texts, and a dimension sent
  only when asked for. A reply without one vector per text, or of another
  dimension than asked, is refused. A call costs the provider's bill when
  every batch has one, and the model's input price otherwise
  ([ADR 0151](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0151-embedding-models.md)).
- The AI Gateway lists its catalog's embedding models, and OpenRouter
  those of its own embeddings listing, each as text in and embeddings out,
  priced by its input; a model in both of OpenRouter's listings is listed
  once. Both embed through the shared client at their bills: OpenRouter's
  `usage.cost`, and the Gateway's `providerMetadata.gateway.cost`
  ([ADR 0151](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0151-embedding-models.md)).
- OpenAI's `text-embedding-` models, Mistral's embedding models such as
  `mistral-embed`, Google's models that support `embedContent` and do not
  chat, and Ollama's models with the `embedding` capability are listed as
  embedding models, and embed at each provider's OpenAI-shaped
  `/embeddings`; Google's at most 100 texts a request. A local server's
  model declared with `"output_modalities": ["embeddings"]` embeds on its
  server. Ollama's are free at the margin; the others are priced by the
  prices document
  ([ADR 0151](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0151-embedding-models.md)).
- `models.embed` returns an embedding model's vectors for a list of texts,
  with their dimension, tokens and cost, and `azathoth model embed` prints
  them, or the vectors as JSON. The model need not be authorized. On a
  remote it asks `run_workflow`, and embeds with the remote's providers.
  [Embedding Texts](https://github.com/EldritchInc/azathoth/blob/main/docs/embeddings.md)
  is the guide
  ([ADR 0151](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0151-embedding-models.md)).

### Replaying Model Calls

- A step that asks a model may say how it replays its model's recorded
  answers, as `replay`: `slots`, from 0 to 999, and `scope`, `model` or
  `step`. With n answers kept, it replays with probability n/(slots+1), so
  it always runs fresh some of the time. A call's answers are kept under a
  key: the model at its effort, the filled prompt or the decision's
  questions, content by its digest, and the output format; scope `step`
  finds only answers recorded with the step's definition. A tool step
  never replays, and a step that does not serializes as steps always did
  ([ADR 0153](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0153-replaying-model-calls.md)).
- A step bound to a model names its answer's key as `replay_key` in its
  metrics. Each recorded answer is indexed by its key, pointing at the run
  and step that hold it, and found latest first, by source, by the asking
  run's label and, for scope `step`, by the step's definition. An evicted
  run's answers are never found again. Schema version 10 adds the
  `replay_answers` and `replay_evicted_runs` tables
  ([ADR 0153](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0153-replaying-model-calls.md)).
- A run replays a step's recorded answers on its first attempt, drawing as
  its slots say; a retry asks. A replayed answer names the run and step it
  came from as `replayed_from` and costs nothing. Production runs are given
  only production's answers, configured runs either; benchmarks and
  experiments neither. A run records its answers only when it succeeds,
  never those it was given again, and a run judged bad is evicted
  ([ADR 0153](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0153-replaying-model-calls.md)).
- `workflow run --replay slots|latest|off` and `runs.run(replay=...)` say
  how a configured run replays: as its steps say, the latest answer for
  every step that asks a model whatever its slots, or never, still
  recording what it is answered. Production takes no mode
  ([ADR 0153](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0153-replaying-model-calls.md)).
- `workflow replays <WORKFLOW_ID>` and `runs.replays`, a `read_runs` call,
  report each step that asked a model across a workflow's configured and
  production runs: answers asked and replayed, what they cost and saved,
  with unknown costs counted apart, and how often the model agreed with
  itself
  ([ADR 0153](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0153-replaying-model-calls.md)).
- `runs.replay_summary`, a `read_runs` call, sums what replay did in each
  workflow with a configured or production run, reading every kept run
  once: its runs, the steps that asked a model, the answers asked and
  replayed, and what they spent and saved, then the instance's totals.
  `workflow replays` without a workflow prints it, and a remote serves it
  ([ADR 0155](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0155-matching-variants-summing-replay-and-resuming-its-mode.md)).
- A run's journal records the replay mode it was told, and `runs.resume`
  replays in it, so a run started with `latest` resumes giving the latest
  answers. A journal that names no mode resumes as each step says
  ([ADR 0155](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0155-matching-variants-summing-replay-and-resuming-its-mode.md)).
- [Replaying Model Calls](https://github.com/EldritchInc/azathoth/blob/main/docs/replay.md)
  is the guide: letting a step replay, whose answers a run is given,
  re-running with `--replay latest`, taking an answer back, and reading
  what replay did
  ([ADR 0153](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0153-replaying-model-calls.md)).

### Effort as a Model Variant

- An effort is one of `minimal`, `low`, `medium` and `high`, and a model
  lists those it takes as `efforts`. A model at one is a variant of it,
  named `provider/model@low`: the catalog returns it, the registry runs
  its model asked for that effort, and authorizing a model authorizes
  every effort it takes. A fixed selection's `effort` names a variant,
  promotion pins the variant a candidate ran, and a step fixed on an effort
  its model does not take has no candidate. A selection without one, and a
  model that takes none, serialize as they always did
  ([ADR 0152](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0152-effort-as-a-model-variant.md)).
- OpenRouter's models that take `reasoning` take every effort, sent as
  `reasoning.effort`; the AI Gateway's take those of their catalog's
  effort option, and Ollama's thinking models `low`, `medium` and `high`,
  sent as `reasoning_effort`; Anthropic's take those their effort
  capability supports, sent as `output_config.effort`; and a local
  server's model takes the `efforts` the local models document declares.
  Providers whose listings name no efforts list none
  ([ADR 0152](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0152-effort-as-a-model-variant.md)).
- A portfolio selection's requirements may name `efforts`, and each model
  that takes one is then tried as its variants at them, so an experiment
  weighs one effort against another. A step's metrics say the effort its
  model was asked for; spend, an experiment's steps and a run that cannot
  be scored name the variant; and an approved production substitute may be
  one
  ([ADR 0152](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0152-effort-as-a-model-variant.md)).
- `azathoth model show` names a model's efforts, `azathoth model list` marks
  a model that takes any, and the service API's model summary lists them; a
  step's details name the effort its model was asked for.
  [Asking a Model for an Effort](https://github.com/EldritchInc/azathoth/blob/main/docs/effort.md)
  is the guide
  ([ADR 0152](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0152-effort-as-a-model-variant.md)).
- `models.matching` names what a step would run on: requirements that ask
  for efforts match each matching model's variants at the efforts asked
  that it takes, in effort order, and no model that takes none, as
  candidate generation finds them. A model summary's `effort` names a
  variant's, and is None for a model
  ([ADR 0155](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0155-matching-variants-summing-replay-and-resuming-its-mode.md)).

### Stopping a Command

- SIGTERM cancels a command's own tasks and no longer cancels asyncio's. A
  command terminated just as a tool's process started, before the
  process's pipes connected, waited for ever on Python 3.11 and 3.12; it
  now kills the process and exits with status 143 at once
  ([ADR 0149](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0149-termination-cancels-the-commands-tasks.md)).

### Contributing

- Every commit is signed off by its author, certifying the Developer
  Certificate of Origin, as `git commit -s` does. CI's `sign-off` job
  checks each commit a pull request brings and names any that is not;
  merge commits and Dependabot's are not checked. CONTRIBUTING.md says
  what signing off certifies and how to fix a commit that missed it
  ([ADR 0156](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0156-signing-off-every-commit.md)).

### Upgrading From 1.6

Upgrade, and run `azathoth init` as after every upgrade:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows: 1.7 of it requires 1.7 of
`azathoth-ai`.

The database schema moves from version 9 to version 10, which adds the
tables that index the answers models gave, for replaying them
([ADR 0153](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0153-replaying-model-calls.md)).
An SQLite file is upgraded the first time it is used. A PostgreSQL
database refuses every command until `azathoth init` has run once, from
any one machine, and 1.6 refuses it after that, so upgrade Azathoth on
every machine first. `init` keeps everything the database holds.

Nothing a workflow does changes until you change it: a step replays only
once it says it does, asks for an effort only once it names one, and a
provider added in 1.7 is off until its variables are set.
`azathoth model providers` says which are on. Answers a run is given from
now on are indexed as it finishes, so a step told to replay has none to
give until runs after the upgrade have recorded some.

## 1.6.0

Azathoth 1.6 makes a remote an Azathoth people work on, not only one they
push to. It names, in code, what a remote asks its policy and tells its
audit for every call of the service API, and what a remote's plugins may
build on; a remote answers its requests together rather than one at a
time, and serves every call of the service API, asking and telling as
named; it runs the calls that take minutes as jobs, kept in its database
and followed as they go; `api.connect` calls a remote as an instance of
its own; every command but a few runs on a remote with `--remote`; and a
named remote's token may be printed by a command, as an identity
provider's tool prints one. A new example, the model watch, tries the
models released since its last run on your own workflows' benchmarks, and
leaves any that do the same work for less for you to promote. The
database schema moves from version 7 to version 9, as Upgrading From 1.5
below says.

This release changes what the image runs on AWS: the stack's one-off
`init` task moves its database from schema version 7 to version 9, and its
workers run jobs as 1.5's did. Release validation requires a release that
changes what the stack runs to be deployed to an AWS sandbox before it
ships, and no sandbox was available, so this release was not deployed. The
template was read, the worker run against botocore's `Stubber` and the S3
tools against a stand-in for S3, as for every release; what only a real
deployment proves, that the stack's workers run jobs on real SQS and S3, is
unproven for 1.6.0, as what 1.5.0, 1.4.0 and 1.3.0 left unproven still is
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

### The Action Catalog

- `Action` names all 27 actions of the catalog, the protocol's six keeping
  their values, and `HIGH_PRIVILEGE_ACTIONS` the five that let a caller run
  code on the remote, read what should not spread, or let others in
  ([ADR 0134](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0134-the-action-catalog-in-code.md)).
- `AuditEventKind` gains a kind for each outcome of an action that changes
  something or reads restricted data, so promoting and rolling back are
  told apart; each kind names the action it records
  ([ADR 0134](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0134-the-action-catalog-in-code.md)).
- `azathoth.api.calls` lists every call of the service API once, with the
  actions it always asks, the resource it acts on, what more it asks and
  when, and what it tells the audit; the calls that name an instance's own
  remotes are never served. Every call's docstring, and a new Actions table
  in the service API's README, say the same, and tests hold all three
  together
  ([ADR 0134](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0134-the-action-catalog-in-code.md)).
- `PermissionDeniedError`, `permission_denied`, is what a call will raise
  when a remote's policy refuses it, its message the policy's reason; it is
  never a `NotFoundError`
  ([ADR 0134](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0134-the-action-catalog-in-code.md)).

### A Remote Serves Requests Together

- A remote answers requests together. Every call to its seams and
  repositories runs off the event loop, at most eight at once, so a slow
  policy or a long push holds up no other request, `/health` included
  ([ADR 0135](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0135-a-remote-serves-requests-concurrently.md)).
- A transaction may be read-only, `transaction(read_only=True)`, taking no
  write lock; a write in one raises `ReadOnlyTransactionError`. Everything
  a remote reads, it reads so
  ([ADR 0135](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0135-a-remote-serves-requests-concurrently.md)).
- An SQLite file is put in WAL mode the first time it is opened, so readers
  never wait for a writer; it gains `-wal` and `-shm` files beside it while
  it is open
  ([ADR 0135](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0135-a-remote-serves-requests-concurrently.md)).
- A PostgreSQL database keeps a pool of up to eight connections rather than
  one; a transaction that finds none free for thirty seconds raises
  `DatabaseBusyError`. A transaction begun inside another on the same
  thread raises `NestedTransactionError`, on either database
  ([ADR 0135](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0135-a-remote-serves-requests-concurrently.md)).
- Of two pushes of one lineage built on its latest revision, the second is
  told the lineage diverged, never saved as a fork, between the threads of
  one server and between servers on one PostgreSQL database. A save with
  `fast_forward` raises `NotFastForwardError` when it would not build on the
  latest
  ([ADR 0135](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0135-a-remote-serves-requests-concurrently.md)).
- `azathoth remote serve` refuses to serve an SQLite database another
  server is already serving: SQLite serves one remote process on one
  machine, and PostgreSQL serves more
  ([ADR 0135](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0135-a-remote-serves-requests-concurrently.md)).

### The Service API on a Remote

- A remote serves every call of the service API at `POST /v1/calls/<NAME>`,
  its arguments a JSON object by name and its answer the call's result as
  JSON, read from the call's method so no route is written by hand; bytes
  travel in base64. `azathoth.remote.calling` says how each call travels
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).
- What a caller changes through a remote is recorded as theirs, under
  their principal's name
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).
- A call asks the policy its actions about what it names, and each
  condition it names before a change is made or restricted data is sent; a
  listing leaves out what is refused
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).
- The eight calls that take a callback for their events, such as `runs.run`,
  are answered 501 `job` until a remote runs them on its workers
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).
- `GET /v1/service` says what a remote serves and its edition, and `GET`
  and `POST /v1/permissions` what the caller may do on it and on each
  resource asked about
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).
- A service route refuses with `{"error", "code"}`, the code an
  `ApiError`'s own, and the status its kind is given
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).
- A remote tells its audit before it acts or sends what it read, the push
  route too, and follows a change that fails with `request_failed`, a new
  kind; an audit that cannot be told stops the request, answered 503
  `audit_unavailable`. A push's audit says how many revisions it offered
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).
- A push carrying a process tool asks `import_process_tool` for it, and is
  told as one, as importing one is
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).
- `tools.install_standard` installs the standard tool library through the
  service API, and `init`, `tool install-standard` and `api.initialize`
  install it the same way
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).
- `azathoth remote token create` and `revoke` tell the remote's audit before
  the token changes, as `operator:<AUTHOR>`, and `revoke` now needs an
  author as `create` does
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).
- A remote reads which providers are on, and their keys, when `remote
  serve` starts
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).

### A Client for the Service API

- `api.connect(url)` returns an instance whose every call is sent to the
  remote, and `instance.remote(name).connect()` connects to a remote an
  instance named, with the token its own variable holds
  ([ADR 0137](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0137-a-client-for-the-service-api.md)).
- `api.Instance` is a Protocol that a local `Azathoth` and a
  `ConnectedInstance` both satisfy, so code written for one runs against
  either; a connected instance's collections are typed as a local
  instance's and take the same arguments
  ([ADR 0137](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0137-a-client-for-the-service-api.md)).
- A refusal through a remote raises the error the local call would have
  raised, with the remote's message: a service route's refusal now names
  the kinds its error descends from, in `kinds`, and a `ModelInUseError`'s
  carries its `dependents`
  ([ADR 0137](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0137-a-client-for-the-service-api.md)).
- `RemoteRefusedError` gains `status` and `refusal`, the status and code
  of a refusal of no kind this Azathoth knows, and `RemoteUnavailableError`,
  `remote_unavailable`, is such a refusal with 503, which may be tried
  again later
  ([ADR 0137](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0137-a-client-for-the-service-api.md)).
- A connected instance calls the eight jobs as a local instance does: it
  submits one, hands its events to `on_event`, asks the remote to stop it
  when its `cancel` is cancelled, and returns its result or raises its
  refusal. A stream that drops is followed again from the last event seen,
  up to 5 more times
  ([ADR 0137](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0137-a-client-for-the-service-api.md),
  [ADR 0138](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0138-jobs-on-a-remote.md)).
- A connected instance's `jobs` submits a job without waiting, follows,
  reads, lists and stops one
  ([ADR 0138](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0138-jobs-on-a-remote.md)).

### Jobs on a Remote

- A remote runs the eight calls that take a callback for their events,
  such as `runs.run` and `benchmarks.run`, as jobs. Each is asked of the
  policy and told to the audit as its call is, queued in the database, and
  answered `202` with a `JobAccepted` and its path in `Location`
  ([ADR 0138](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0138-jobs-on-a-remote.md)).
- `azathoth remote serve` runs 2 jobs at once on its own threads, each as
  its caller, and `--jobs` runs another number; `--jobs 0` runs none, and
  queues them for another server over the same PostgreSQL database
  ([ADR 0138](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0138-jobs-on-a-remote.md)).
- A job outlives the request that submitted it. When its server stops, or
  stops beating for 90 seconds, a run, a resumed run or an invocation is
  queued again and goes on from its journal; any other job is refused 409
  `interrupted`, saying how to go on
  ([ADR 0138](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0138-jobs-on-a-remote.md),
  [ADR 0139](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0139-a-run-job-names-its-run.md)).
- `RunStarted` names its run in `run_id` before the run starts, here and on
  a remote, so a `runs.run` job a stopped server left is resumed from the
  run's journal, and a runner is taken for stopped only once a run it held
  has let its lease go
  ([ADR 0139](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0139-a-run-job-names-its-run.md)).
- A job's event stream reads its events once more when it sees the job
  has finished, so its last event, such as `invocation_finished`, is never
  lost
  ([ADR 0139](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0139-a-run-job-names-its-run.md)).
- `GET /v1/jobs` lists the caller's own jobs, `GET /v1/jobs/{job_id}`
  returns one with its result, `POST /v1/jobs/{job_id}/cancel` stops one,
  and `GET /v1/jobs/{job_id}/events` streams its events as server-sent
  events, from `Last-Event-ID` when a client reconnects. Another caller's
  job is read with `read_runs` and stopped with its call's actions, and a
  restricted job's result is sent only with `read_restricted`
  ([ADR 0138](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0138-jobs-on-a-remote.md)).
- `AuditEventKind.JOB_CANCELLED`, `job_cancelled`, is told before a job is
  asked to stop
  ([ADR 0138](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0138-jobs-on-a-remote.md)).
- `GET /v1/service` says in `jobs` how many jobs wait and run, and how many
  runners beat in the last 60 seconds
  ([ADR 0138](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0138-jobs-on-a-remote.md)).

### The Command Line on a Remote

- Every command takes `--remote <NAME>`, a remote this instance named, or
  its URL, and runs on that remote, printing exactly what it prints here:
  the same lines, records and exit status. Without `--remote`, a command
  runs as it always has
  ([ADR 0140](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0140-the-command-line-on-a-remote.md)).
- Fourteen commands never run on a remote, such as `init`, `remote push`
  and `tool verify`, and say why in one line, with status 2
  ([ADR 0140](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0140-the-command-line-on-a-remote.md)).
- A run, an invocation, a job request, a resume, a benchmark run or
  comparison and an optimization run as jobs on the remote and are shown
  as they go; Ctrl-C or SIGTERM stops the job there. A file given as input
  is read here, as only `file:` references are, and sent
  ([ADR 0140](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0140-the-command-line-on-a-remote.md)).
- A command a step of another run started takes no `--remote`, since it
  runs where its parent does
  ([ADR 0140](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0140-the-command-line-on-a-remote.md)).
- A remote with no such name, or no token, is refused in one line, with
  status 1, before a command does anything; so is a remote that cannot be
  reached, or one whose policy refuses the caller
  ([ADR 0140](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0140-the-command-line-on-a-remote.md)).
- The service API's views hold all a command prints: a run's `source`,
  `lineage` and `evaluations`, a step's `resources` and `emits_values`, an
  invocation's `error_code`, `request_digest`, `lineage`, `input_provenance`
  and `citations`, a production's `emissions`, a benchmark's `cited_cases`
  and `comparisons`, an execution's totals, and an optimization's
  experiments with their winners
  ([ADR 0140](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0140-the-command-line-on-a-remote.md)).
- `tools.definition`, `tools.implementations`, `tools.implementation`,
  `tools.test_cases` and `tools.test_case` read a tool's current
  artifacts, each the `read_catalog` action, and the tool commands read
  through them
  ([ADR 0140](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0140-the-command-line-on-a-remote.md)).
- An argument that is a model or a JSON value, such as `runs.invoke`'s
  input, is read over HTTP as the model first, so a file arrives as a file
  ([ADR 0140](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0140-the-command-line-on-a-remote.md)).
- `tool from-mcp` no longer sends a remote what only tests give it
  ([ADR 0140](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0140-the-command-line-on-a-remote.md)).

### Tokens Printed by a Command

- `azathoth remote add <NAME> <URL> --token-command "<COMMAND>"`, or
  `instance.remotes.add(..., token_command=[...])`, names a remote whose
  token a command prints, such as `gcloud auth print-identity-token`,
  instead of one read from a variable; a name keeps one or the other,
  never both, and `remote list` shows the command quoted
  ([ADR 0141](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0141-tokens-printed-by-a-command.md)).
- The command is run without a shell, given no input, and has 30 seconds
  to print the token alone; one that does not is refused before anything
  is sent, saying what it said on standard error
  ([ADR 0141](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0141-tokens-printed-by-a-command.md)).
- Its token is kept in the process, never on disk, until 30 seconds before
  a JWT's expiry, or for 5 minutes. Pushes, pulls, statuses and `--remote`
  reach a named remote with it, and a connected instance asks for it
  before each request
  ([ADR 0141](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0141-tokens-printed-by-a-command.md)).
- `NamedRemote.token_command` holds a name's command, and `token_variable`
  is `None` for such a name. `api.token_of(remote, environ=None)` returns
  the token a named remote is reached with now
  ([ADR 0141](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0141-tokens-printed-by-a-command.md)).

### Serving on Windows

- Serving a remote and running the queue worker are tested on Linux and
  macOS. On Windows `azathoth remote serve` and `azathoth worker run` still
  run, at their operator's own risk, after one line saying so
  ([ADR 0142](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0142-remotes-are-served-from-linux-and-macos.md)).
- Their tests are skipped on Windows, each saying why; every other test,
  reaching a remote included, runs on every platform
  ([ADR 0142](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0142-remotes-are-served-from-linux-and-macos.md)).
- A server's runners claim no job once it is stopping, so a job one runner
  hands back as the server stops is not taken by another, only to be
  handed back again.

### Examples

- `examples/model-watch/` is a workflow to run every night: Discover New
  Models, Add to Local Portfolio, Benchmark Against New Models, Compare Cost
  & Quality, and Propose Winner. A ledger remembers every model it has
  considered, so a rejected model never comes back; new models are
  authorized on the local instance only, tried on each target's own
  benchmark, and any winner that keeps its accuracy on a new model is
  proposed with its promote command, never promoted. It is built on what
  1.5 already does, optimizing and promoting an experiment's winner, and
  needs no decision of its own.

### Plugins

- A remote calls a plugin's seams from several threads at once; Writing a
  Plugin says what that asks of one
  ([ADR 0135](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0135-a-remote-serves-requests-concurrently.md)).
- The remote's README names, under Writing a Plugin, everything a plugin
  may rely on within 1.x, and a test fails if any of it goes missing
  ([ADR 0134](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0134-the-action-catalog-in-code.md)).
- `azathoth.persistence.database_location` finds the database
  `AZATHOTH_DATABASE` names, or `azathoth.db`, as the command line does, so a
  plugin finds the database `azathoth remote serve` does; `run_backfills` is
  exported beside it
  ([ADR 0134](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0134-the-action-catalog-in-code.md)).
- `PersistenceError` is among what a plugin may rely on, so a plugin may
  catch every error the database raises
  ([ADR 0136](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0136-the-service-api-over-http.md)).
- A policy may say more of its edition with an `edition_detail`, such as who
  it is licensed to. Nothing in Azathoth acts on an edition or its detail,
  and a test reads every shipped module to keep it so
  ([ADR 0134](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0134-the-action-catalog-in-code.md)).

### Upgrading From 1.5

Upgrade, and run `azathoth init` as after every upgrade:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows: 1.6 of it requires 1.6 of
`azathoth-ai`.

The database schema moves from version 7 to version 9, which adds the
tables a remote keeps its jobs in
([ADR 0138](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0138-jobs-on-a-remote.md))
and the table of the commands named remotes' tokens are printed by
([ADR 0141](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0141-tokens-printed-by-a-command.md)).
An SQLite file is upgraded the first time it is used. A PostgreSQL
database refuses every command until `azathoth init` has run once, from
any one machine, and 1.5 refuses it after that, so upgrade Azathoth on
every machine first; a database 1.6.0b1 made, at version 8, is upgraded
the same way. `init` keeps everything the database holds.

`azathoth remote serve` now runs jobs, 2 at once by default, and says so
on a second line when it starts.

A few refusals now say what the service API says
([ADR 0140](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0140-the-command-line-on-a-remote.md)):

- `benchmark run` and `benchmark compare` refuse a benchmark with no
  cases before any case runs, rather than ending in a traceback or saying
  no case was recorded.
- `benchmark compare` refuses fewer than two distinct workflows with
  `A comparison needs at least two distinct workflows.`, and `workflow
  optimize` no generations with `An optimization session needs at least
  one generation.`; both refuse a target not above zero with `Input
  should be greater than 0`, rather than the whole validation error.
- An error of the service API that a command does not report itself is
  reported in one line, with status 1, rather than as a traceback.

## 1.5.0

Azathoth 1.5 brings everything the command line does to the service API.
Production and its rollback; the judge rotation, a person's judgment of a
run, what its steps cited, the runs it started and the runs that never
finished; benchmarks, their cases and their runs; optimization, its
experiments and a winner set beside what it would replace; and the rest of
the catalog, a tool's versions, exports, where a model or a tool is used,
and goals: each is a call of `azathoth.api`, which the command line now
makes with its output unchanged, and which the local editor,
[azathoth-ui](https://github.com/EldritchInc/azathoth-ui), calls to do all
of it. Two things are new everywhere: `azathoth spend` says what an
instance spent, billed and estimated dollars always apart, and `workflow
diff`, `tool diff` and `benchmark diff` say what changed between two
revisions. The database schema does not change, as Upgrading From 1.4
below says.

This release changes what the image runs on AWS only by what it adds: the
stack's one-off `init` task finds its database at schema version 7 and
leaves it there, and its workers run jobs as 1.4's did, each model call's
cost now saying how it is known. Release validation requires a release
that changes what the stack runs to be deployed to an AWS sandbox before it
ships, and no sandbox was available, so this release was not deployed. The
template was read, the worker run against botocore's `Stubber` and the S3
tools against a stand-in for S3, as for every release; what only a real
deployment proves, that the stack's workers run jobs on real SQS and S3, is
unproven for 1.5.0, as what 1.4.0 and 1.3.0 left unproven still is
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

### Production

- `azathoth workflow rollback <WORKFLOW_ID>` returns a workflow's production
  to an earlier production revision, the one before the active revision by
  default, or the one `--to` names. It saves a new revision with the earlier
  one's state, exactly as it ran, and refuses, changing nothing, when there
  is nothing earlier, the revision is already active, or a step has neither
  its fixed model nor an approved substitute still authorized
  ([ADR 0128](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0128-production-through-the-service-api.md)).
- Every production revision records who made it, told as an import's author
  is, and what a rollback restored. `workflow promote`, `workflow
  production` and `workflow revisions` show both; a malformed
  `AZATHOTH_AUTHOR` stops a promotion before anything is written. Revisions
  saved before 1.5 name nobody, and the database schema does not change
  ([ADR 0128](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0128-production-through-the-service-api.md)).
- `azathoth.api` reaches production: `instance.production` reads what a
  workflow's production runs and its revisions, newest first, and promotes
  and rolls back as the command line does. `invocations.list` lists a
  workflow's invocations newest first, and `invocations.resume` continues an
  incomplete one from its journal. Six new errors carry codes of their own:
  `workflow_result_missing`, `experiment_not_found`,
  `candidate_unavailable`, `candidate_rebuild`, `nothing_to_roll_back_to`
  and `model_not_authorized`
  ([ADR 0128](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0128-production-through-the-service-api.md)).

### Judges and a Run's Evidence

- `azathoth.api` keeps the judge rotation: `instance.judges` lists it in
  order, and adds and removes a judge, which must be served now and
  authorized. `judge add`, `judge list` and `judge remove` call it, and
  listing and removing still reach no provider
  ([ADR 0129](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0129-judges-and-a-runs-evidence-through-the-service-api.md)).
- `azathoth.api` takes and reads a person's judgment of a run:
  `runs.record_feedback` records one immutable good or bad judgment, a bad
  one needing a reason and only it taking a corrected output, and
  `runs.feedback` lists a run's judgments newest first. Every `RunSummary`
  and `RunDetail` carries the run's latest judgment as `feedback`, and `run
  feedback` calls the API
  ([ADR 0129](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0129-judges-and-a-runs-evidence-through-the-service-api.md)).
- `runs.annotations` and `invocations.annotations` return the W3C Web
  Annotation collection of every citation a run's steps verified, exactly
  as `run annotations` and `invocation annotations` print it, with its
  annotations
  ([ADR 0129](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0129-judges-and-a-runs-evidence-through-the-service-api.md)).
- `runs.children` lists the runs a run's steps started, oldest first, with
  the step and attempt that started each and how it ended, judged as
  `runs.get` judges it. `run children` renders what it returns, so a child
  whose declared result is missing now shows `failed`, as `run show` does
  ([ADR 0129](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0129-judges-and-a-runs-evidence-through-the-service-api.md)).
- `azathoth run interrupted <WORKFLOW_ID>` lists a workflow's runs that
  started and never finished, newest first, with how often each was
  resumed and the command that resumes it, its invocation's for a run that
  executes one. `runs.interrupted` returns the same list, and `runs.resume`
  continues an interrupted configured run from its journal under its own
  ID, through the same call `run resume` makes
  ([ADR 0129](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0129-judges-and-a-runs-evidence-through-the-service-api.md)).
- Two new errors carry codes of their own: `content_unavailable`, for a
  record of citation checks the content store no longer holds, and
  `run_not_resumable`, for a run that finished, executes an invocation, is
  still held by another process, or whose journal cannot be resumed
  ([ADR 0129](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0129-judges-and-a-runs-evidence-through-the-service-api.md)).

### Benchmarks

- `azathoth benchmark create --name <NAME> --description <TEXT>` creates a
  benchmark with no cases. `azathoth benchmark edit-case <BENCHMARK_ID>
  <CASE_ID>` changes a case's comparison, expected value, description,
  citations or label, keeping its input and where it came from, and
  `azathoth benchmark remove-case` removes one. Each saves the benchmark's
  next revision; a label may be raised but never lowered, and an edit that
  makes a case another's twin is refused
  ([ADR 0130](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0130-benchmarks-through-the-service-api.md)).
- `azathoth.api` reads and changes a benchmark's cases: `benchmarks.cases`
  and `benchmarks.case` read them with where each came from, and
  `benchmarks.create`, `add_case`, `update_case` and `remove_case` change
  them as the command line does. `add_case` turns a run into a case,
  expecting its latest correction when no value is given, or makes one
  from JSON or a file. `benchmark cases`, `case-show` and `add-case` call
  the API, their output unchanged
  ([ADR 0130](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0130-benchmarks-through-the-service-api.md)).
- `azathoth.api` runs benchmarks: `benchmarks.run` and `benchmarks.compare`
  check everything before any case runs, tell each case as it starts and
  finishes, stop between cases when cancelled, keeping the case runs that
  finished and recording no execution, and return what they saved.
  `benchmarks.executions` and `benchmarks.execution` read saved runs and
  comparisons, with the revision each ran, and `benchmark executions` and
  `execution-show` read through them. `benchmark run` and `compare` execute
  through the same calls. A new error, `judge_unavailable`, refuses
  semantic cases no judge may judge
  ([ADR 0130](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0130-benchmarks-through-the-service-api.md)).

### Optimization

- `azathoth experiment compare <EXPERIMENT_ID>` sets an experiment's winner
  beside what promoting it would replace: what production runs now, when
  the experiment holds it, or else the workflow's configured candidate. It
  names each step whose model changes and how each case went on both
  sides, and says what a run cost and took on each, measured from the case
  runs the experiment kept. It says what the winner saves per run, in
  dollars and seconds and as a share of the baseline, a negative saving
  being a cost; projects that over production's invocations of the
  workflow in the last 30 days, labelled as a projection; and ends with the
  command that promotes the winner
  ([ADR 0131](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0131-optimization-through-the-service-api.md)).
- `azathoth.api` reads experiments: `experiments.list` and
  `experiments.get` read a workflow's experiments, every candidate ranked
  with its scorecard, each case's run and evaluation, and the model each
  step ran on. `workflow experiments` and `experiment show` read through
  them, their output unchanged
  ([ADR 0131](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0131-optimization-through-the-service-api.md)).
- `azathoth.api` optimizes: `optimization.optimize` checks everything
  before any candidate runs, tells each generation as it starts and
  finishes and each candidate as it finishes, stops between candidates
  when cancelled, keeping every experiment it finished, and records every
  experiment it names. `workflow optimize` optimizes through the same
  function
  ([ADR 0131](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0131-optimization-through-the-service-api.md)).
- `azathoth.api` compares and checks before promoting:
  `experiments.compare` returns the comparison `experiment compare`
  prints, with its savings and projection, and `experiments.promotable`
  says whether the winner can still be rebuilt from the workflow's latest
  revision with the models authorized now, and why not, saving nothing
  ([ADR 0131](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0131-optimization-through-the-service-api.md)).

### Spend

- `azathoth spend` shows what an instance spent, from `--since` up to
  `--until`, by day, ISO week or month (`--by`) as the clock reads in a
  time zone (`--time-zone`, this computer's by default), so a day the
  clocks change is as long as it was. Each period's spend is grouped by
  workflow, model, provider or source (`--group`), and `--workflow` keeps
  to one. Billed and estimated dollars are said apart, never added, and
  unpriced calls are counted, never taken as free. It covers the last 30
  days through today unless told otherwise, and `--output json` or
  `--output csv` writes the service API's report or a spreadsheet's rows,
  to `--output-file` if named
  ([ADR 0132](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0132-spend-and-reports.md)).
- Every model call's cost says how it is known, as `cost_basis` on its
  reply and its step's metrics: `billed` when its provider reported the
  charge, as OpenRouter does, and `estimated` when Azathoth priced it, as
  Bedrock's are. A judge's call records it too. Costs recorded before 1.5
  read their basis from their provider, and the database schema does not
  change. An OpenRouter reply that names no cost is now unpriced, never
  free
  ([ADR 0132](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0132-spend-and-reports.md)).
- Spend counts each model call once: a step that started child runs is
  counted at its own cost, the children's taken back out, and each child
  run for itself, so a report by model puts every dollar on the model that
  spent it. Production invocations' runs are their own source, and each
  judge's call is judging, on the workflow of the run it judged
  ([ADR 0132](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0132-spend-and-reports.md)).
- `azathoth.api` reports spend: `spend.report` returns a `SpendReport`,
  every period of the range listed, spent in or not, each with its groups
  and totals, as `azathoth spend` prints it, and `api.spend_csv` writes it
  as CSV, RFC 4180, its times with their offsets and its amounts unrounded
  ([ADR 0132](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0132-spend-and-reports.md)).
- On Windows, which keeps no IANA time zone database, Azathoth installs
  `tzdata`, so `azathoth spend` and `spend.report` read any time zone there,
  UTC included; without it, 1.5.0a5 refused every report on Windows
  ([ADR 0132](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0132-spend-and-reports.md)).

### The Catalog

- The design of the rest of the catalog through the service API: a tool's
  versions, exports, where a model or a tool is used, comparing two
  revisions, goals, and making a tool from an MCP server, with
  `import_goal` added to the catalog of actions, and a warning when a
  remote token is made
  ([ADR 0133](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0133-the-catalog-through-the-service-api.md)).
- `azathoth.api` browses the rest of the catalog: `tools.versions` lists a
  tool's versions, and `workflows.export`, `tools.export` and
  `benchmarks.export` return a `DocumentExport`, the text the `export`
  commands print with a file name to suggest, and a benchmark's label.
  `models.usage` and `tools.usage` return where a model or a tool is
  configured, in production and executed, as `model usage` and `tool
  usage` print it. Each of those commands now calls the API, with
  unchanged output
  ([ADR 0133](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0133-the-catalog-through-the-service-api.md)).
- `azathoth workflow diff`, `tool diff` and `benchmark diff` print what
  differs between two revisions, a line per change by its JSON Pointer, or
  that the two are identical; `--output json` writes the service API's
  `RevisionComparison`, which each namespace's `compare_revisions` returns.
  Without `include_restricted`, a restricted case's values are withheld as
  `null`
  ([ADR 0133](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0133-the-catalog-through-the-service-api.md)).
- `azathoth.api` keeps goals: `instance.goals` lists, gets and imports
  them, the new `import_goal` action. Importing a goal already kept,
  unchanged, now keeps nothing and `goal import` says the goal is
  unchanged, where it was refused; another goal with a kept ID is still
  refused
  ([ADR 0133](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0133-the-catalog-through-the-service-api.md)).
- `tools.from_mcp` returns the document of a tool an MCP server serves,
  as `tool from-mcp` prints it, importing nothing; a server that cannot be
  reached or listed is the new `mcp_unavailable` error
  ([ADR 0133](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0133-the-catalog-through-the-service-api.md)).
- `remote token create` warns on standard error, when it makes a token,
  that whoever holds it can do anything the remote's owner can, and from
  1.6 through the whole service API
  ([ADR 0133](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0133-the-catalog-through-the-service-api.md)).

### Toward 1.6

- The design Azathoth 1.6 builds: a remote that serves the whole service
  API over HTTP, `api.connect` and `--remote` to reach it, and a catalog of
  named actions for a remote's policy to decide. Nothing in this release
  implements it yet; the editor's 1.5 pages are built to it
  ([ADR 0127](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0127-the-remote-serves-the-service-api.md)).

### Packaging

- Dependabot proposes new digests of the container image's base, and no
  longer new Python versions, which wait until CI tests them.

### Upgrading From 1.4

Upgrade, and run `azathoth init` as after every upgrade:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows: 1.5 of it requires 1.5 of
`azathoth-ai`.

The database schema does not change: it stays at version 7, and `init`
has nothing of it to migrate. Documents, commands and the service API keep
what 1.4 promised, growing only by additions, and every command that now
goes through the service API prints what it did, but for the few lines
below.

What an existing installation will notice:

- production revisions saved before 1.5 name nobody as their author, and a
  malformed `AZATHOTH_AUTHOR` now stops a promotion before anything is
  written, as it stops an import;
- `run children` shows a child whose declared result is missing as
  `failed`, as `run show` does;
- an OpenRouter reply that names no cost is unpriced, never free, and costs
  recorded before 1.5 read their basis from their provider;
- importing a goal already kept, unchanged, succeeds and says the goal is
  unchanged, where it was refused;
- `remote token create` warns on standard error what a token can do.

On Windows, Azathoth now installs `tzdata`, so spend is read in any time
zone there, UTC included.

## 1.4.0

Azathoth 1.4 is built to be shared. Its public service API, `azathoth.api`,
is what the command line, `azathoth-mcp` and the new local editor,
[azathoth-ui](https://github.com/EldritchInc/azathoth-ui), all call, and it
is stable from this release: within 1.x it grows only by additions. Every
revision records its lineage and who made it. Data can be labelled, and
restricted data reaches only the models declared to neither retain nor
train on it. And a remote lets a team push workflows, tools and benchmarks
from one instance and pull them into another, with their history, and see
where each instance stands against it. Upgrading moves the database schema
from version 2 to version 7, which `azathoth init` does, as Upgrading From
1.3 below says.

This release changes what the image runs on AWS: the stack's one-off
`init` task migrates its database from schema version 2 to version 7, and a
job's input can carry a sensitivity label that decides which models it
reaches. Release validation requires such a release to be deployed to an
AWS sandbox before it ships, and no sandbox was available, so this release
was not deployed. The template was read, the worker run against botocore's
`Stubber` and the S3 tools against a stand-in for S3, and the schema
migrated on SQLite and PostgreSQL, as for every release; what only a real
deployment proves, that the stack's `init` task migrates a real database to
version 7 and its workers run labelled jobs on real SQS and S3, is unproven
for 1.4.0, as what 1.3.0 left unproven still is
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

### The Service API

- **`azathoth.api` is Azathoth's public service API.** The command line,
  `azathoth-mcp` and the local editor all call it. It browses and imports
  workflows, tools and benchmarks, lists the models providers serve, keeps
  the model portfolio, initializes databases, and runs and invokes
  workflows, reporting each step and context change to a callback as it
  happens and stopping when cancelled. It returns its own frozen models,
  each with its equivalent `azathoth` command, and raises errors with
  stable codes. It is stable from this release, under the 1.x promise:
  within 1.x it grows only by additions, and anything removed waits for
  2.0, after a minor release that warns of it
  ([ADR 0120](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0120-public-service-api.md)).
- **`azathoth-mcp` runs each tool call through the service API.** A call
  now asks the providers what they serve, as `azathoth job run` does,
  rather than once while production stays the same, so a model authorized
  or a tool imported reaches a running server at once. A call the client
  cancels cancels its invocation, which the same call under its key resumes
  ([ADR 0120](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0120-public-service-api.md)).
- **The API runs and invokes a workflow on a file.** `RunFile` holds a
  document or an image, JSON or text, checked and kept as `--input-file`
  keeps one, and refused before anything runs when it is not its media type
  ([ADR 0121](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0121-service-api-second-round.md)).
- **The API checks a workflow document without saving it.** It names every
  problem with where it is and its step; says, step by step, whether a
  document could run here now and on which models; and lists the
  portfolio's models that meet a step's requirements, by the rules a run
  uses
  ([ADR 0121](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0121-service-api-second-round.md)).
- **The API reads back the runs an instance kept:** a workflow's runs
  newest first, and one run with its input, its result, and each step's
  output, values, measurements and failed attempts
  ([ADR 0121](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0121-service-api-second-round.md)).
- **The API tries one step of a workflow document alone,** on the inputs
  given, a file among them, reporting its events as a run does and keeping
  no run
  ([ADR 0121](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0121-service-api-second-round.md)).

### Lineage and Authorship

- **Every revision records its lineage.** Each workflow, tool and benchmark
  revision holds a revision digest that covers its content and every
  revision before it, the revision it was built on, and who imported it.
  Every portfolio entry records its digest, who authorized it and when.
  Upgrading records the lineage a database already holds
  ([ADR 0122](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0122-lineage-and-digests.md)).
- **Importing a document identical to the latest revision appends
  nothing,** and says so: `Workflow <WORKFLOW_ID> is unchanged at revision
  <NUMBER>.`, and likewise for tools and benchmarks. Before, it appended a
  duplicate revision. Importing an earlier revision's document still
  appends a revert
  ([ADR 0122](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0122-lineage-and-digests.md)).
- **Who imports is `AZATHOTH_AUTHOR`,** as `Name <email>` or `Name`, or
  else the operating system's username. A malformed `AZATHOTH_AUTHOR` stops
  the import, authorizing a model, and adding a benchmark case. The
  standard tools are recorded as Azathoth's
  ([ADR 0122](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0122-lineage-and-digests.md)).
- **`workflow show` and `benchmark show` name each revision's digest,
  parent and author,** and history lines end with who imported each
  revision when that is known
  ([ADR 0122](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0122-lineage-and-digests.md)).
- **The API reports each revision's digest, parent and author,** and each
  portfolio entry's digest, author and time. Imports take `based_on`,
  building on an earlier revision to fork, and return `WorkflowImport`,
  `ToolImport` and `BenchmarkImport`, which say whether a revision was
  created; `api.open` takes the `author` to record
  ([ADR 0122](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0122-lineage-and-digests.md)).

### Sensitivity Labels

- **A run's input, a job's input and a benchmark case may be labelled**
  `public`, `internal` or `restricted`, with `--sensitivity`, an input
  source's `sensitivity` or the service API's `sensitivity=`. Unlabelled
  data is internal and unchanged. A child workflow and a case made from a
  run are never less sensitive than their source, and a benchmark is as
  sensitive as its most sensitive case
  ([ADR 0123](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0123-sensitivity-labels.md)).
- **Each portfolio model declares what its provider does with data:**
  `model authorize --no-retention --no-training`, or `model policy` at any
  time, which also shows who declared it and when
  ([ADR 0123](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0123-sensitivity-labels.md)).
- **Restricted input reaches only models declared to neither retain nor
  train on data.** A context prompt step that would send it anywhere else
  sends nothing and says which model and what to declare, and a production
  invocation's caller is told the same. Steps that choose a model, and
  production with approved substitutes, choose a private one first;
  semantic judges and the optimizer's substitutes of restricted cases must
  be private; readiness and model matching take a label
  ([ADR 0123](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0123-sensitivity-labels.md)).
- **`azathoth-mcp`: an exposure document's tool may take `"sensitivity":
  "restricted"`,** the operator's declaration that its client may hold
  restricted data. Its calls are restricted, and `get_invocation` returns no
  restricted invocation through a tool not so exposed
  ([ADR 0123](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0123-sensitivity-labels.md)).
- **Labels are shown wherever data is:** the API's run, invocation and
  benchmark views, a `Sensitivity:` line in show commands for data that is
  not internal, a warning on standard error from every command that prints
  restricted data, and the `azathoth.sensitivity` span attribute. Tools are
  not gated by labels in 1.4
  ([ADR 0123](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0123-sensitivity-labels.md)).

### Remotes

- **`azathoth remote serve` serves an instance's workflows, tools and
  benchmarks over HTTP,** for other instances to push to and pull from,
  with the new `remote` extra, which the container image includes.
  `azathoth remote push` and `pull`, and the service API's
  `instance.remote(...)`, send each document's latest revision, the
  revisions it was reached by, and the tool versions, child workflows and
  benchmark content it needs, sending only what the other side lacks.
  Production state, the portfolio and runs never travel
  ([ADR 0124](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0124-remote.md)).
- **Revision digests are a revision's identity everywhere;** each instance
  numbers what it saves. A remote moves only forward: a push whose lineage
  diverged there is refused, and a pull forks a lineage that diverged here
  on the revision its pulled revisions build on, so nothing is lost
  ([ADR 0124](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0124-remote.md)).
- **A remote's owner issues bearer tokens** with `azathoth remote token
  create`, shown once and kept only as digests; `list` and `revoke` manage
  them
  ([ADR 0124](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0124-remote.md)).
- **A remote refuses restricted data unless it is served with
  `--accept-restricted`,** and a pull brings restricted benchmarks only with
  `--include-restricted`
  ([ADR 0124](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0124-remote.md)).
- **A remote's authentication, policy and audit are seams a plugin
  fills,** through the `azathoth.remote` entry-point group; the core's let
  only the owner in and audit nothing. A remote's capabilities name its
  protocol, versions, edition and plugins, and a client refuses another
  protocol before sending anything
  ([ADR 0124](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0124-remote.md)).
- **`models.matching(..., scope="catalog")` matches every model the
  providers serve,** marked authorized or not, for a pulled workflow's steps
  ([ADR 0124](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0124-remote.md)).
- **The API's `remote.status()` compares this instance with a remote:**
  each workflow, tool version and benchmark is in sync, ahead, behind,
  diverged, or held by one side only, a workflow names the revision in
  production at the remote, and each model says whether it is authorized
  here and there. A remote that cannot be reached is no error: its side is
  unknown, and its models are read from the portfolio last read from it,
  which each instance keeps
  ([ADR 0125](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0125-remote-status.md)).
- **A remote answers `/v1/heads`, `/v1/portfolio` and `/v1/credentials`,**
  read-only, under a new `read_portfolio` action and `portfolio_read` audit
  event. The credential check is asked by name, and never returns a value
  ([ADR 0125](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0125-remote-status.md)).
- **`azathoth remote push` warns, after its report,** of a credential its
  tools need that the remote does not set, a child workflow the remote runs
  at another revision or not at all, and a model its steps fix that the
  remote has not authorized; a warning never refuses the push
  ([ADR 0125](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0125-remote-status.md)).
- **`azathoth remote add <NAME> <URL>` names a remote,** with the
  environment variable its token is read from, `AZATHOTH_REMOTE_TOKEN`
  unless `--token-variable` names another; the token itself is never kept.
  `remote list` lists the names and `remote remove` forgets one, with the
  last portfolio read from it. The API's `instance.remotes` does the same
  ([ADR 0126](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0126-named-remotes.md)).
- **`azathoth remote push`, `pull` and `status`, and `instance.remote`,
  take a remote's name or its URL;** anything holding `:`, `/` or `.` is
  read as a URL, so a host given without its scheme is refused as one
  ([ADR 0126](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0126-named-remotes.md)).
- **`azathoth remote status <REMOTE>` reports how each workflow, tool
  version and benchmark relates to the remote's,** which revision is in
  production there, and where each model is authorized; a remote that
  cannot be reached is no failure, its models read from the last portfolio
  kept. `--output json` writes the service API's `RemoteStatus`
  ([ADR 0126](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0126-named-remotes.md)).

### Upgrading From 1.3

Upgrade, and run `azathoth init` as after every upgrade:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows: 1.4 of it requires 1.4 of
`azathoth-ai`.

The database schema moves from version 2 to version 7. An SQLite file is
upgraded the first time it is used. A PostgreSQL database refuses every
command until `azathoth init` has run once, from any one machine, and 1.3
refuses it after that, so upgrade Azathoth on every machine first. `init`
keeps everything the database holds and records the lineage of the
revisions in it; revisions imported before 1.4 name nobody as their author.

Three things an existing installation will notice:

- importing a document identical to the latest revision appends nothing,
  and prints `Workflow <WORKFLOW_ID> is unchanged at revision <NUMBER>.`
  rather than appending a duplicate;
- imports, authorizations and new benchmark cases record
  `AZATHOTH_AUTHOR`, or else your username, and a malformed
  `AZATHOTH_AUTHOR` stops them; history lines end with who imported each
  revision;
- `azathoth-mcp` asks the providers what they serve on every call.

Unlabelled data is internal and runs as it did, so nothing changes until
you label something. Serving a remote needs an extra, installed only by
those who serve one: `azathoth-ai[remote]`.

## 1.3.0

Azathoth 1.3 reads documents and keeps the evidence of where each answer
came from. A workflow can be given a PDF or an image; a prompt step can show
it to a model or cite the passages of it the answer rests on, and every
citation is checked against the text before it is kept. Citations are
scored in benchmarks and optimization, and export as W3C Web Annotations
that link back into the documents, S3 objects among them. A workflow can
declare the schemas of its input and its result, and every production
invocation is held to them; and a step can call a tool another MCP server
serves, pinned to that tool's schemas. Documents, commands, the output of
every command that succeeds, and the database schema are as 1.2 left them.

This release changes what the image runs on AWS: the worker records the
version of every S3 object it reads, and the image now reads PDFs. Release
validation requires such a release to be deployed to an AWS sandbox before
it ships, and no sandbox was available, so this release was not deployed.
The template was read, the worker run against botocore's `Stubber` and the
S3 tools against a stand-in for S3, as for every release; what only a real
deployment proves, that the stack still runs the changed worker and image
on real SQS and S3, is unproven for 1.3.0
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

### Documents In

- **A workflow's input can be a PDF or an image.** `application/pdf`,
  `image/png`, `image/jpeg` and `image/webp` join JSON and `text/*`, by
  reference from the CLI or a worker. The content is checked against its
  media type's signature, kept in the content store, and given to the
  workflow as a content handle naming its digest, media type and size
  ([ADR 0112](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0112-accept-binary-inputs.md)).
- **A job's inline input can hold a document as base64, and name its
  origin.** Any inline input may name where its content durably lives, such
  as an S3 object with its version ID and ETag; the origin is recorded with
  the input's digest in the run's `workflow.input.resolved` event. A request
  that names no origin digests exactly as before
  ([ADR 0112](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0112-accept-binary-inputs.md)).
- **An `s3://` input records the object version it was read from.** A
  worker records the `VersionId` and `ETag` of the response that held the
  bytes as the input's origin, so evidence names the exact object even after
  the key is overwritten
  ([ADR 0112](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0112-accept-binary-inputs.md)).
- **`invocation show` prints an input's provenance.** Its URI or inline
  origin, version, media type, size and digest follow the input under
  `Input Provenance`. A run given a PDF or image cannot become a benchmark
  case yet, and `benchmark add-case --from-run` says so
  ([ADR 0112](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0112-accept-binary-inputs.md)).
- **A tool can read a document its run received.** A process
  implementation's `content_inputs` are given as files of the content their
  handles name, written and removed by the engine, so a tool needs no access
  to the content store. A handle naming content the run, or a run above it,
  never received is refused before the tool runs
  ([ADR 0114](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0114-read-documents-with-tools.md)).
- **A document tool's extraction is checked, kept and recorded by the
  engine.** An implementation's `extraction_output` must be a segmented
  text of content the tool was given. The engine keeps it in the content
  store, records it as a resource of the step, and outputs an extraction
  handle in its place
  ([ADR 0114](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0114-read-documents-with-tools.md)).
- **The standard `segment_pdf` tool divides a PDF into citable segments.**
  Each text box is a segment, `p<PAGE>.s<N>`, with its page and its box in
  points from the crop box's top-left corner, and every page is listed with
  its size and whether it has text. It refuses a PDF of more than
  `max_pages`, 300 by default, or one that needs a password. It reads PDFs
  with pdfminer.six, which the new `documents` extra installs, and the
  container image includes
  ([ADR 0114](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0114-read-documents-with-tools.md)).
- **A model step can be shown the documents and images its run received.**
  A template variable bound to a content handle shows the model that content
  where the variable stands, beside the template's text, as a prompt of
  parts. The engine reads the bytes from the content store as the prompt is
  sent, only for content the run, or a run above it, received, and no event
  or run holds them. A prompt of text is unchanged
  ([ADR 0115](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0115-multimodal-prompts.md)).
- **OpenRouter models are shown images and PDFs in OpenRouter's own
  parts.** An image is sent as an `image_url` and a PDF as a `file`, in the
  prompt's order, and a PDF is read by the model itself: the request pins
  OpenRouter's PDF engine to `native`, so no paid OCR service reads it in
  the model's place
  ([ADR 0115](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0115-multimodal-prompts.md)).
- **Bedrock models are shown images and PDFs as Converse blocks.** An image
  is an `image` block and a PDF a `document` block named neutrally, in the
  prompt's order. Converse's limits, 20 images of 3.75 MB and 5 documents of
  4.5 MB, with text beside any document, are checked before anything is
  sent. Bedrock does not say which models read documents, so the pricing
  document may add `file` to a model's input modalities under
  `input_modalities`
  ([ADR 0115](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0115-multimodal-prompts.md)).
- **A model is shown only what its catalog says it reads.** A step that
  shows content declares `image` or `file` among its required input
  modalities, and portfolio selection chooses only models that take them.
  Whatever model a step is bound to, its rendered prompt is checked against
  the model's catalog entry before the model is called
  ([ADR 0115](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0115-multimodal-prompts.md)).
- **An example PDF to try it on.** `examples/documents` holds a two-page
  claim, written by a script byte for byte, a workflow that divides it with
  `segment_pdf` into the segments a model can cite, and one that answers
  from it, citing it. The new
  [Reading Documents and Citing Them](https://github.com/EldritchInc/azathoth/blob/main/docs/documents.md)
  guide walks through both and exports the citations
  ([ADR 0114](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0114-read-documents-with-tools.md);
  [ADR 0116](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0116-cited-prompt-steps.md)).

### Evidence Out

- **Source anchors say where in exactly which content something is.**
  `azathoth.citations` writes a place in content as W3C Web Annotation
  selectors, under their own names: a quote with its context, a span in
  Unicode code points, and a PDF page or image region. An anchor names the
  content's digest and origin, and the extraction whose text its selectors
  count
  ([ADR 0113](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0113-anchor-and-verify-citations.md)).
- **An extraction is the text a tool took from a source, and its
  segments.** Each segment has an ID a model can cite, its span of the text,
  and, on a PDF, its page and bounding box. The whole output is stored as
  canonical JSON, so its digest names it, and an anchor can be checked again
  from the content store alone
  ([ADR 0113](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0113-anchor-and-verify-citations.md)).
- **A citation is checked against the segment it names, with no model
  involved.** A quote found exactly is `verified`; one found only after
  normalizing whitespace, quotes and dashes is `verified_normalized`; and
  otherwise the check says `quote_not_found` or `unknown_segment`. A found
  quote is anchored by the source's own text, its position, and on a PDF its
  page and box
  ([ADR 0113](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0113-anchor-and-verify-citations.md)).
- **Text can be segmented and cited with no document tool.**
  `segment_text` makes one segment per paragraph, deterministically, under
  a version of its own that changes only when its output does
  ([ADR 0113](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0113-anchor-and-verify-citations.md)).
- **A model step is shown an extraction's segments by the IDs it may
  cite.** A template variable bound to an extraction handle renders its
  segments as `[p1.s2] text` inside a `source` named by the variable. Only
  an extraction a step of the run, or of a run above it, kept is shown
  ([ADR 0116](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0116-cited-prompt-steps.md)).
- **A cited step's citations are checked before anything relies on them.**
  A JSON prompt step naming a `citations` policy has every
  `{"source", "segment", "quote"}` in its reply checked against the
  extraction it names and replaced by its check, with an anchor naming the
  source's origin. A citation not verified fails the attempt, so the step
  asks again, unless the policy keeps it, and every check is kept in the
  content store and recorded as the step's `citations` resource
  ([ADR 0116](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0116-cited-prompt-steps.md)).
- **A Bedrock model's own citations of a PDF are checked the same way.** A
  text prompt step whose policy is `{"native": true}` has Bedrock cite the
  PDFs it shows; each citation is checked against the segments, on the pages
  it names, of the extraction the step also shows, and the step outputs its
  text with the checks, kept and recorded as any cited step's
  ([ADR 0116](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0116-cited-prompt-steps.md)).
- **`invocation show` prints every check a cited step kept.** After the
  result, each cited step of the invocation's run names its record and
  lists its checks, one line each: the status, the source, the segment and
  the quote. A record is read back with `stored_citation_checks`, and each
  check can be verified again from the content store alone
  ([ADR 0116](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0116-cited-prompt-steps.md)).

### Evidence in Benchmarks

- **A benchmark case can hold a document.** A case names its input's
  provenance, as a run records it, and a case given a PDF or an image holds
  its handle, with the content kept in the content store by digest.
  `benchmark add-case --from-run` takes a run given a document, and
  `benchmark add-case --input-file` makes a case straight from a file
  ([ADR 0117](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0117-citations-as-evidence.md)).
- **Benchmark, comparison and optimization runs read documents.** Every case
  runs with the database's journal and content, as `workflow run` does, so
  `segment_pdf` reads a case's PDF and a cited step keeps its checks. A case
  whose content the store no longer holds is judged as a failed run
  ([ADR 0117](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0117-citations-as-evidence.md)).
- **A case can require its run to cite the right segments.** An expected
  outcome names the segments its run must cite and whether an unverified
  citation fails it; `benchmark add-case --require-citation claim:p1.s2`
  and `--on-unverified` name them. Each is judged from the checks the run's
  cited steps kept, never from the result, and the case's evaluation
  records how many were met
  ([ADR 0117](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0117-citations-as-evidence.md)).
- **Cited runs are scored on their citations.** A scorecard gains a
  citation score, the fraction of a run's checked citations that verified,
  and a cited run's overall score is the mean of five dimensions, so
  comparisons, experiments and optimization prefer candidates whose
  citations verify. Runs with no cited step score as they always did
  ([ADR 0117](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0117-citations-as-evidence.md)).
- **What a run cited exports as W3C Web Annotations.** `azathoth run
  annotations <RUN_ID>` and `azathoth invocation annotations
  <INVOCATION_ID>` print every verified check as an annotation highlighting
  its anchor's place, in exactly the document version it came from, ready
  for a reviewer's annotation tools; the same checks always export to the
  same bytes
  ([ADR 0117](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0117-citations-as-evidence.md)).
- **A citation links to its page.** `azathoth invocation show --links`
  follows each verified citation with a link to its document at its page:
  the origin for `https` and `file` documents, and a presigned GET of the
  exact object version for `s3://` ones, valid for
  `AZATHOTH_LINK_EXPIRY_SECONDS`, an hour by default
  ([ADR 0117](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0117-citations-as-evidence.md)).
- **Results that cite compare by what they cite.** Before an exact,
  normalized or semantic comparison, every citation and check compares as
  `{source, segment}`, so an expected answer names its citations by segment
  however the model words its quote
  ([ADR 0117](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0117-citations-as-evidence.md)).

### Workflow Contracts

- **A workflow declares the JSON Schemas of its input and its result.**
  `input_schema` describes what the workflow receives, a document as its
  content handle, and `output_schema` its declared result. Both travel into
  production with the promoted workflow, and `workflow show` and `workflow
  production` print them; a workflow without them reads and digests as
  before
  ([ADR 0118](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0118-workflow-input-and-output-schemas.md)).
- **Every production invocation is checked against its workflow's
  contract.** `workflow invoke`, jobs, workers, MCP calls and child
  workflows share one check against the promoted schemas: an input that
  breaks the input schema fails with `invalid_input` before any run starts,
  and a result that breaks the output schema fails with the new
  `invalid_output`, its run kept. Each names every violation by its JSON
  path, and lists them in its metadata
  ([ADR 0118](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0118-workflow-input-and-output-schemas.md)).
- **`workflow import` says why a document is refused** when the workflow
  states a reason, such as a schema that is not a JSON Schema
  ([ADR 0118](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0118-workflow-input-and-output-schemas.md)).
- **MCP tools take their workflow's schemas.** A workflow exposed without
  an operator's `input_schema` takes the promoted workflow's input schema,
  and every workflow tool names an `outputSchema`, the outcome it returns,
  its `result` held to the workflow's output schema
  ([ADR 0118](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0118-workflow-input-and-output-schemas.md)).

### Calling MCP Tools

- **A tool implementation can bind a tool an MCP server serves.** An `mcp`
  implementation names its server, by the command of a stdio server or the
  URL of an HTTP one, the remote tool, the digest of that tool's schemas
  when it was pinned, and the variable holding an HTTP server's bearer
  token; it runs no source. `tool implementation show` prints the binding,
  and every other implementation reads and digests as before
  ([ADR 0119](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0119-call-mcp-served-tools.md)).
- **A tool step calls the MCP tool it is bound to.** Each call connects
  anew, over stdio or streamable HTTP, and calls the tool only while its
  schemas match the pin; its output is the tool's structured content, or
  its text. A stdio server gets only the variables its implementation
  grants, and an HTTP server the bearer token its authorization variable
  holds, with the step's trace context. Install `azathoth-ai[mcp]` to call
  MCP tools
  ([ADR 0119](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0119-call-mcp-served-tools.md)).
- **`azathoth tool from-mcp` writes an MCP tool's document.** It lists a
  server's tools and prints the named tool's document, its definition
  taking the tool's name, description and schemas and its implementation
  pinned to them, ready for `tool import`; writing it again for a tool
  whose schemas changed shows a new implementation
  ([ADR 0119](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0119-call-mcp-served-tools.md)).
  The new [Calling MCP Tools](https://github.com/EldritchInc/azathoth/blob/main/docs/mcp-tools.md)
  guide walks through one, with an example server in `examples/mcp`.

### Fixes

- **Workflows with tool steps can be compared and optimized.** A tool step
  stated no cost, so a run with one could not be scored; it now states
  that its own work costs nothing, and a step that starts child runs, such
  as `run_workflow`, costs what its children did, read from their journals
  ([ADR 0117](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0117-citations-as-evidence.md)).
- **A command stopped as a process tool starts no longer hangs.** A tool
  cancelled before it was given its inputs is killed, its stdin closed, and
  only then waited for. On a Python without CPython's gh-119710 fix, waiting
  for it with its stdin still open never returned, so a run stopped by
  SIGTERM could keep its lease and never exit.

### Upgrading From 1.2

Nothing changes for an existing installation. Upgrade, and run `azathoth init`
as after every upgrade; it installs `segment_pdf`, the one new standard tool:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

If you serve workflows with `azathoth-mcp`, upgrade it in the same command,
as [Installing Azathoth](https://github.com/EldritchInc/azathoth/blob/main/docs/install.md#upgrading-leaving-and-uninstalling) shows: 1.3 of it requires 1.3 of
`azathoth-ai`.

Reading PDFs and calling MCP tools each need an extra, installed only by
those who use them: `azathoth-ai[documents]` and `azathoth-ai[mcp]`.
`azathoth-mcp` brings the MCP SDK with it.

Three refusals the 1.2 documentation quoted now read differently, for anyone
who matches on their text:

- a tool implementation that is not a process one and declares a command,
  or a timeout, is refused with `Only process tool implementations may
  declare a command.` or `Only process and MCP tool implementations may
  declare a timeout.`, where one message named both;
- the refusal of an unsupported runtime lists `mcp, process, python`;
- `workflow import` adds the reason a document is not a valid workflow, when
  the workflow states one, after `Workflow document is not a valid
  WorkflowSpecification.`

## 1.2.0

Azathoth 1.2 serves workflows to AI clients. `azathoth-mcp`, a new package
released with Azathoth at the same version, offers the promoted workflows an
operator lists as Model Context Protocol tools, to Claude Desktop, IDEs and
agents, locally over stdio or to a team over HTTP behind the organization's
identity provider. Everything 1.1 promised is unchanged: documents, commands,
documented output and the database schema are as they were.

The AWS stack, the worker and the S3 tools are unchanged, and the image only
gained `azathoth-mcp`, which the stack does not run, so this release was not
deployed to the AWS sandbox again
([Release Validation](https://github.com/EldritchInc/azathoth/blob/main/docs/release-validation.md#9-the-aws-deployment)).

### Serving Workflows to AI Clients

- **`azathoth-mcp` serves promoted workflows as MCP tools.** It is a separate
  distribution, released with Azathoth at the same version and requiring its
  minor release. Only the workflows an operator lists in an exposure document
  are offered, each as one tool, under the name and description written for
  it; nothing that changes a workflow is ever offered ([ADR 0111](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0111-serve-promoted-workflows-over-mcp.md)).
- **Every call is a recorded, idempotent invocation** of the workflow's
  active production revision, run as `job run` runs a job request: a repeated
  key replays, an interrupted invocation resumes, and the caller is recorded
  with it. `get_invocation` returns an invocation's input, outcome, caller and
  run, step by step ([ADR 0111](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0111-serve-promoted-workflows-over-mcp.md)).
- **Over HTTP it is an OAuth 2.1 resource server.** It accepts only signed
  tokens from the organization's identity provider, issued for its own URL,
  and grants each tool by its own scope; it advertises them in its Protected
  Resource Metadata, and never logs a token. Without authorization it listens
  only on a loopback address ([ADR 0111](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0111-serve-promoted-workflows-over-mcp.md)).
- **It ships in the container image**, and the release publishes both
  packages together. [Serving Workflows Over MCP](https://github.com/EldritchInc/azathoth/blob/main/docs/mcp.md) covers Claude Desktop, teams and the container
  ([ADR 0111](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0111-serve-promoted-workflows-over-mcp.md)).

### Upgrading From 1.1

Nothing changes for an existing installation. Upgrade, and run `azathoth init`
as after every upgrade:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

To serve workflows over MCP, install `azathoth-mcp` into the same venv. From
then on, upgrade both in one command: each release of it requires its own
minor release of `azathoth-ai`.

## 1.1.0

Azathoth 1.1 runs in production. Programs send it jobs through a queue,
workers on AWS run them against one PostgreSQL database, and a run cut short
by a deploy or a lost machine resumes where it stopped. Workflows compose from
a standard tool library that ships in the package, map a child over a list,
take their inputs by reference, and process data of any size from S3. Models
run on OpenRouter or Amazon Bedrock, and every run can be traced.

### Composing Workflows

- **A standard tool library ships in the package**, installed by
  `azathoth init` ([ADR 0095](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0095-ship-a-standard-tool-library.md)).
  Composing workflows needs no checkout of the repository.
- **Data-shaping tools** pick, build, merge and validate JSON and split, join
  and fill in text: `json_select`, `json_object`, `json_merge`,
  `validate_json`, `chunk_text`, `join_text` and `render_template`.
- **A step input may be a constant**, written in the workflow document
  ([ADR 0094](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0094-constant-step-inputs.md)).
- **Loops are budgeted from their settings**: `loop_workflow` 1.1.0 takes a
  `budget_seconds`, and every process tool is told its own timeout
  ([ADR 0093](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0093-budget-loops-from-their-settings.md)).
- **`map_workflow` runs a child once per item of a list**, several at a
  time, and returns the results in order
  ([ADR 0106](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0106-map-a-child-workflow-over-a-list.md)).
- **A child records where it came from**: the step and run that started it,
  and its root, with nesting bounded by the engine
  ([ADR 0104](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0104-record-lineage-in-a-childs-initial-context.md)).

### Inputs and Jobs

- **An input is a value or a reference**, a `file://` or `s3://` URI with a
  media type, resolved before the run starts and kept by its digest
  ([ADR 0096](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0096-accept-inputs-as-values-or-references.md),
  [ADR 0108](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0108-read-inputs-from-s3.md)).
- **A versioned job envelope** requests an invocation and reports its result,
  with an idempotency key that makes a repeated request replay
  (`azathoth job run`,
  [ADR 0097](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0097-carry-invocations-in-a-versioned-job-envelope.md)).
- **Data larger than an input may be** stays in S3: `split_s3_object` streams
  an object into chunk objects, and `read_s3_object` reads one back
  ([ADR 0110](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0110-split-and-read-s3-objects.md)).

### Running in Production

- **PostgreSQL** keeps durable state for many processes at once, selected by
  a `postgresql://` `AZATHOTH_DATABASE`
  ([ADR 0102](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0102-keep-durable-state-in-postgresql.md)).
- **Interrupted runs resume from their journal**, under a lease one process
  holds at a time (`azathoth run resume`,
  [ADR 0105](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0105-resume-interrupted-runs-from-a-journal.md)).
- **A container image** for amd64 and arm64, with an SBOM and provenance,
  signed by the release workflow
  ([ADR 0101](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0101-ship-azathoth-as-a-container-image.md)).
- **Queue workers** take job requests from SQS, settle each message by its
  result, keep a running job's message hidden, and drain on SIGTERM
  (`azathoth worker run`,
  [ADR 0107](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0107-run-jobs-from-a-queue.md)).
- **One CloudFormation template deploys a fleet** of workers on Fargate, with
  least-privilege IAM, secrets from Secrets Manager and scaling on the queue
  ([ADR 0109](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0109-deploy-on-aws.md)).

### Models and Evidence

- **Amazon Bedrock** runs models beside OpenRouter, with its own discovery,
  IAM policy and prices
  ([ADR 0103](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0103-run-models-on-amazon-bedrock.md)).
- **OpenTelemetry tracing** of every run, step and model call, as an optional
  extra ([ADR 0100](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0100-trace-workflows-with-opentelemetry.md)).
- **A step can report its confidence**, recorded with its outputs
  ([ADR 0098](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0098-record-step-confidence.md)).
- **The optimizer evaluates its final generation**, so a candidate proposed
  last is measured before the winner is chosen
  ([ADR 0091](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0091-evaluate-the-final-generations-proposals.md)),
  and **`workflow promote --experiment` deploys an experiment's winner**
  directly ([ADR 0092](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0092-promote-an-optimization-experiments-winner.md)).

### Security

- **Process tools see only the environment they declare**, beside a small
  base set, so a tool never receives a key it did not ask for
  ([ADR 0099](https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0099-give-process-tools-only-the-environment-they-declare.md)).

### Upgrading From 1.0

Upgrade the package, then run `init` once against each database:

```bash
python -m pip install --upgrade azathoth-ai
azathoth init
```

```powershell
python -m pip install --upgrade azathoth-ai
azathoth init
```

1.1 upgrades a 1.0 database in place the first time it opens it, adding the
tables that record a run as it executes. `init`, which is new in 1.1, then
installs the standard tools, which ship in the package from 1.1 on. A
database holding the composition tools 1.0 shipped as examples gets:

```text
Database: /path/to/azathoth.db (existing)
Installed tool run_workflow@1.0.0 revision 2.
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

Two changes can stop a workflow that ran on 1.0:

- Process tools no longer inherit Azathoth's environment. The standard tools
  grant themselves what they need; a process tool of your own that relied
  on an inherited variable, such as a provider key, must grant it (see
  [Process Environment](https://github.com/EldritchInc/azathoth/blob/main/src/azathoth/tools/README.md#process-environment)).
- A workflow that requires `loop_workflow` 1.0.0, the example 1.0 shipped,
  must name 1.1.0. The 1.0.0 implementation grants itself nothing, so its
  children no longer see `AZATHOTH_DATABASE`, and open `azathoth.db` in
  whatever directory they run in instead of yours. `run_workflow` 1.0.0
  needs no change: `init` gives it its grants as its next revision.

## 1.0.0

The first release: workflows composed from prompt, tool and child-workflow
steps, run and recorded as evidence; benchmarks with exact, normalized,
schema and model-judged cases; an optimizer that searches for cheaper
authorized models; and deliberate promotion to production. Models ran on
OpenRouter, and state was kept in SQLite. Its decisions are ADR 0001 to
ADR 0090.
