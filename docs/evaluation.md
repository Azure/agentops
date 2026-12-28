# Evaluation

An evaluation runs a dataset against a target agent, scores the responses, and
gates the result against thresholds. Foundry operates the agent at runtime;
AgentOps turns that run into repo-side release proof.

If you want a hands-on walkthrough instead of a reference, pick a
[tutorial](tutorials.md) and follow it end to end.

## What an evaluation is

An evaluation is defined by one flat file, `agentops.yaml`. It connects three
things: the **agent** (the target to evaluate), the **dataset** (the rows to
send), and the **thresholds** (the quality gates that decide pass or fail).

The minimum config is three lines:

```yaml
version: 1
agent: "travel-agent:1"
dataset: .agentops/data/smoke.jsonl
```

The AgentOps runner reads that config, sends each dataset row to the target,
collects responses, scores them with evaluators, and checks the scores against
your thresholds. It writes two outputs every run: `results.json` for automation
and `report.md` for human review.

## Where evaluations run

By default, `agentops eval run` is a local runner. It runs wherever you execute
the command: your laptop, a dev container, GitHub Actions, or another CI host.
The output is written to that workspace under `.agentops/results/latest/`.

Foundry visibility is opt-in:

| Config | What happens | Foundry surface |
|---|---|---|
| `execution: local` or omitted | AgentOps invokes the target and scores rows locally. | Local `results.json` and `report.md` only. |
| `execution: local` plus `publish: true` | AgentOps keeps the local run as source of truth, then uploads metrics and row results. | Classic Foundry Evaluations. |
| `execution: cloud` | Foundry runs the agent or model deployment and the evaluators server-side. | New Foundry Evaluations. |

`execution: cloud` needs a target Foundry can resolve on its own: a prompt agent
declared as `name:version`, a hosted agent endpoint whose URL contains
`/agents/<name>/versions/<version>`, or a model deployment declared as
`model:<deployment>` (see
[Evaluate a model deployment in Foundry cloud](#evaluate-a-model-deployment-in-foundry-cloud)). AgentOps parses the name and version out of
that URL and builds the server-side target from it, so you do not have to
duplicate the reference. Only the name and version are used. The run is
submitted against the project in `AZURE_AI_FOUNDRY_PROJECT_ENDPOINT`, so that
endpoint must point at the project that holds the agent version. A hosted
endpoint without the versioned path is rejected with a message telling you to
add it or set `agent: <name>:<version>`.

Generic HTTP endpoints always use the local runner. To make those results
visible in Foundry, use `publish: true`, which targets the Classic Foundry
Evaluations upload path.

If you configure Application Insights, AgentOps also emits telemetry spans so
the run can be inspected through Foundry tracing or Azure Monitor Logs. That is
separate from the Evaluations page.

!!! info "Exit codes are the CI contract"
    The runner returns `0` when every threshold passes, `2` when the run
    succeeded but one or more thresholds failed, and `1` for a runtime or
    configuration error. These three codes are the public gate contract. CI
    treats `2` as a hard fail so a deploy never runs on a regression.

!!! note "The azd dataset remains recipe-owned"
    When `execution: azd` is selected, azd continues to read the dataset declared
    in the azd recipe. AgentOps does not rewrite that external recipe from the
    `dataset` value in `agentops.yaml`.

```mermaid
graph TD
    A[agentops.yaml target dataset thresholds]
    B[JSONL dataset rows]
    C[AgentOps runner]
    D[Foundry target]
    E[HTTP target]
    F[Model target]
    G[Evaluators and thresholds]
    H[results.json]
    I[report.md]

    A --> C
    B --> C
    C --> D
    C --> E
    C --> F
    D --> G
    E --> G
    F --> G
    G --> H
    G --> I
```

## Target kinds

AgentOps resolves the `agent:` value into one of four target kinds by its shape.
You do not choose a backend by hand; the shape of `agent:` selects both the kind
and the fields that make sense for it.

| `agent:` value | Target kind | Use case |
|---|---|---|
| `"travel-agent:1"` (`name:version`) | Foundry prompt agent | Foundry Agent Service agents |
| `"https://...services.ai.azure.com/.../agents/<id>"` | Foundry hosted agent | A deployed agent endpoint on a Foundry domain |
| `"https://api.example.com/chat"` | HTTP/JSON endpoint | LangGraph, Agent Framework, ACA, AKS, custom REST |
| `"model:gpt-4o-mini"` | Model-direct | Raw model deployment checks |

!!! note "HTTP targets need request and response mapping"
    A custom HTTP endpoint rarely matches AgentOps defaults exactly, so you map
    its request and response shape with top-level fields. Use `request_field`
    and `response_field` (dot-paths) to point at the right JSON keys,
    `tool_calls_field` for tool output, `auth_header_env` to name an env var
    holding a Bearer token, and `extra_fields` for any static body fields.

```yaml
version: 1
agent: https://my-aca-app.eastus2.azurecontainerapps.io/chat
dataset: .agentops/data/qa.jsonl
request_field: message            # default is "message"
response_field: text              # dot-path; default is "text"
auth_header_env: APP_API_TOKEN    # value is sent as a Bearer token
```

## Configure an HTTP target

For HTTP agents, fill `agentops.yaml` from the shape of the request and response.
Start with the defaults, then add only the fields your endpoint needs.

```yaml
version: 1
agent: https://api.example.com/chat
dataset: .agentops/data/qa.jsonl
protocol: http-json
request_field: message
response_field: text
```

| If the endpoint response is... | Use this config |
|---|---|
| JSON, for example `{"text": "answer"}` | `response_mode: json` or omit it. Set `response_field: text` if needed. |
| Plain text, returned all at once | `response_mode: text`. Do not add `stream:`. |
| Plain text, streamed in chunks | `response_mode: text`. Do not add `stream:` unless the first chunk is not part of the answer. |
| Plain text stream with a leading id or token | `response_mode: text` plus `stream.strip_leading_token: true`. |
| Server-Sent Events with `data:` lines | `response_mode: sse`. |
| Server-Sent Events where each `data:` line is JSON | `response_mode: sse` plus `stream.text_field`, for example `stream.text_field: choices.0.delta.content`. |
| Server-Sent Events with a final marker | `response_mode: sse` plus `stream.done_marker`, for example `stream.done_marker: "[DONE]"`. |

Examples:

```yaml
# JSON response: {"answer": "..."}
response_mode: json
response_field: answer
```

```yaml
# Plain text response, streamed or not.
response_mode: text
```

```yaml
# GPT-RAG orchestrator: text stream where the first token is a conversation id.
response_mode: text
stream:
  strip_leading_token: true
```

```yaml
# SSE response with JSON data frames.
response_mode: sse
stream:
  text_field: choices.0.delta.content
  done_marker: "[DONE]"
```

### Grey-box: score the live retrieved context

`response_field` extracts the final answer. When the endpoint also returns the
chunks it retrieved, capture them with `response_fields` (plural) so RAG
evaluators can score what the agent actually grounded on for that request. Each
entry maps a name to a dot-path into the JSON body, and the captured value
becomes available to evaluator `input_mapping` as `$response.<name>`.

Given an endpoint that answers like this:

```json
{
  "answer": "Customers can request a refund within 30 days.",
  "context": ["Refunds are available for 30 days after purchase."],
  "citations": ["refund-policy.md"]
}
```

Capture the extra fields and point the evaluators at them:

```yaml
version: 1
agent: https://support-dev.example.com/chat
dataset: .agentops/data/rag-smoke.jsonl
protocol: http-json
request_field: message
response_field: answer

response_fields:
  context: context
  citations: citations

evaluators:
  - name: GroundednessEvaluator
    input_mapping:
      query: $prompt
      response: $prediction
      context: $response.context
  - name: RetrievalEvaluator
    input_mapping:
      query: $prompt
      context: $response.context
```

`response_fields` only applies when `response_mode` is `json`. The primary
answer still comes from `response_field`. `input_mapping` is merged onto the
preset defaults, so list only the keys you want to change.

This is the path to use when a groundedness or retrieval score moves and you
need to see whether the agent retrieved the wrong chunks or reasoned badly over
the right ones.

## Datasets and scenarios

A dataset is a plain JSONL file, one evaluation row per line. Each row has an
`input` prompt and usually an `expected` reference answer. Optional fields drive
which evaluators run.

```json
{"id": "1", "input": "What is the refund policy?", "expected": "Refunds within 30 days.", "context": "Our policy: refunds are available within 30 days."}
```

The presence of optional fields tells AgentOps which evaluation scenario you are
running. You do not declare the scenario; the row shape implies it.

| Scenario | Signal in the row | Purpose |
|---|---|---|
| Model quality | `model:<deployment>` target plus `expected` | Direct model checks |
| RAG | `context` | Grounding and retrieval checks |
| Conversational | `input` plus `expected` | Chatbot and Q&A quality |
| Agent workflow | `tool_calls` plus `tool_definitions` | Tool-use quality |
| Content safety | Safety evaluators | Responsible AI checks |

### Optional: keep datasets in Azure Storage

The default and simplest setup is a JSONL file in the repository workspace. If
your organization keeps evaluation data in Azure Blob Storage or ADLS Gen2,
AgentOps can read the object with the identity already running the command. See
[Azure Storage Datasets](azure-storage-datasets.md) for supported URLs, RBAC,
private networking, CI identities, cloud execution, and troubleshooting.

## Evaluators

An evaluator is a scoring function that measures one aspect of a response. They
come in two flavors. **AI-assisted** evaluators use a judge model to score
qualities like coherence, similarity, or groundedness. **Local metrics** are
computed without a judge, such as `avg_latency_seconds` or `F1ScoreEvaluator`
for exact-reference checks.

AgentOps auto-selects evaluators from the target kind and the dataset shape, so a
three-line config still scores the right things. Prompt and hosted agents get
answer-quality judges, `context` rows add the RAG set, and tool rows add the
tool-use set.

Run `agentops eval init` after you create the dataset to see the recommendation.
For HTTP, model, and other local targets, this is recommendation-only: AgentOps
does not call `azd` or create `eval.yaml`. For Foundry prompt agents, the same
command can also delegate to `azd ai agent eval init` to create Foundry-native
eval assets.

!!! note "Override only when you must"
    Set the `evaluators:` list in `agentops.yaml` only when you need to replace
    the auto-selection. It is an escape hatch, not the normal path. For the full
    catalog of evaluator names and their required inputs, see
    [Built-in Evaluators](foundry-evaluation-sdk-built-in-evaluators.md).

## Where the run executes

The `execution:` field decides where the evaluation actually runs. Local is the
default and works for every target. Cloud runs a Foundry agent or model
deployment server-side. The
azd recipe path delegates to an azd evaluation flow — either the current
`azd ai eval` surface or the legacy `azd ai agent eval` one, chosen by the
recipe. See [Delegating to azd](#delegating-to-azd) below.

| Target | Cloud (`execution: cloud`) | Local runner | Recommended default |
|---|---|---|---|
| Foundry prompt agent (`name:version`) | Yes | Yes | Cloud for official Foundry runs; local for fast feedback |
| Foundry hosted agent URL | Yes, when the URL contains `/agents/<name>/versions/<version>` | Yes | Cloud when the endpoint carries the versioned path; otherwise local, optionally `publish: true` |
| Generic HTTP/JSON endpoint | No | Yes | Local runner; optionally `publish: true` |
| Raw model deployment (`model:<name>`) | Yes | Yes | Cloud to review or compare deployments in Foundry. Local for fast feedback |

For prompt-agent CI pipelines that need a merge or deploy gate, prefer cloud
eval. Foundry executes the managed evaluation and AgentOps enforces thresholds,
baselines, Doctor readiness, and release evidence.

## Evaluate a model deployment in Foundry cloud

Use this path when you want Foundry to call a model deployment directly and
score its answers, with no agent in between. A common case is comparing two
deployed models on the same dataset and the same evaluators.

```yaml
version: 1
agent: model:gpt-4.1-mini        # the model deployment under test
dataset: .agentops/data/smoke.jsonl
execution: cloud
# project_endpoint: "https://<resource>.services.ai.azure.com/api/projects/<project>"
```

AgentOps creates a native Foundry evaluation and run. The run uses the
`azure_ai_target_completions` data source with this target:

```json
{"type": "azure_ai_model", "model": "gpt-4.1-mini"}
```

Each row's `input` field becomes the user message through the
`{{item.input}}` template. Foundry calls the deployment, then the evaluators
score the generated answer through `{{sample.output_text}}`. Other columns
such as `expected` and `context` map to evaluator inputs exactly as they do
for agent targets. AgentOps does not send `sampling_params`, so the
deployment's default sampling settings apply.

**Target and judge are separate.** The model under test comes from
`agent: model:<deployment>`. The judge deployment that AI-assisted evaluators
(coherence, fluency, similarity, and others) use to grade answers comes from
`AZURE_OPENAI_DEPLOYMENT` or `AZURE_AI_MODEL_DEPLOYMENT_NAME`. The CLI prints
both, and `cloud_evaluation.json` records them as `target` and
`judge_deployment`. If the two are the same deployment, the CLI warns that the
model grades its own answers.

**Prerequisites**

- The model deployment exists in the Foundry project that
  `AZURE_AI_FOUNDRY_PROJECT_ENDPOINT` (or `project_endpoint`) points to.
- A judge deployment is set in `AZURE_OPENAI_DEPLOYMENT` or
  `AZURE_AI_MODEL_DEPLOYMENT_NAME` when the run uses AI-assisted evaluators.
- Every dataset row has a non-empty string `input` field. AgentOps checks
  this before it submits the run.
- You are signed in (`az login`, managed identity, or a service principal)
  with access to the project.

**Costs.** Foundry bills tokens for both deployments. The target deployment
generates one answer per row, and the judge deployment runs once per row for
each AI-assisted evaluator.

**Compare two deployments.** Run the same config twice with a different
`agent: model:...` value each time. Keep the dataset, evaluators, and judge
deployment the same so only the model under test changes. Use `--baseline` to
diff the second run against the first.

```powershell
agentops eval run --output .agentops/results/gpt-4.1-mini
# edit agentops.yaml: agent: model:gpt-4.1
agentops eval run --output .agentops/results/gpt-4.1 --baseline .agentops/results/gpt-4.1-mini/results.json
```

**Results.** The CLI polls the run until it ends. A completed run writes
`results.json`, `report.md`, and `cloud_evaluation.json`. The CLI prints the
Foundry report URL when the service returns one. When it does not, the CLI
prints `eval_id` and `run_id`, which are also saved in `cloud_evaluation.json`
so you can find the run in the Foundry portal. A failed or canceled run is
reported as a runtime error with exit code `1`, along with the status and the
report URL or the IDs. AgentOps never imports local scores into a cloud run.

**Limitations**

- Scores can differ from local model evaluation. Foundry hosts the evaluator
  versions and prompts, and AgentOps does not control them.
- Latency is measured on the Foundry side, so `avg_latency_seconds` is not
  reported and its threshold is skipped.
- Only built-in evaluators that map to Foundry `azure_ai_evaluator` criteria
  run in the cloud. Custom evaluators are skipped with a warning.
- Plain HTTP/JSON endpoints still need `execution: local`.

## Delegating to azd

`execution: azd` hands the evaluation to the Azure Developer CLI and keeps the
AgentOps contract around it: normalized `results.json`, `report.md`, threshold
gating, baseline comparison, and the same exit codes. Foundry runs the
evaluation; AgentOps decides whether the release is ready.

Two azd evaluation surfaces are supported. **The recipe decides which one is
used** — there is no extra setting.

| Surface | Recipe location | azd commands | Extension | azd version |
|---|---|---|---|---|
| Current | `evals/azure.eval.yaml` | `azd ai eval` | `azure.ai.evaluations` | 1.27.1+ |
| Legacy | `eval.yaml`, or `src/<agent>/eval.yaml` | `azd ai agent eval` | `azure.ai.agents` | as previously documented |

Classification is by file content, not by filename: a recipe whose root has a
sequence-valued `evals:` key is current, while a mapping-valued `agent:` key or
a `dataset_reference:` key is legacy.

!!! warning "`azure.ai.evaluations` is preview and not yet published"
    As of this writing the extension exists only as an unmerged pull request
    against `Azure/azure-dev`. It is absent from the default azd extension
    registry, so `azd extension install azure.ai.evaluations` does not resolve
    yet. Until it ships, the current surface is only usable where the extension
    has been built and published into a local azd extension source.

    This affects nobody who does not opt in. The current surface activates only
    when `evals/azure.eval.yaml` exists. A workspace without it behaves exactly
    as it did before, and `agentops eval init` keeps generating a legacy recipe
    while the extension is unavailable.

### Discovery precedence

1. `eval_recipe:` in `agentops.yaml`, when set, wins outright.
2. If recipes from both surfaces are discoverable, the current surface wins and
   the run reports which recipe it skipped.
3. More than one recipe within a single surface is rejected as ambiguous; set
   `eval_recipe:` to choose.
4. No recipe is a configuration error naming both supported locations.

### Thresholds against an azd run

Threshold keys bind to the metric names the recipe declares — builtin evaluator
references such as `builtin.task_adherence` (the bare `task_adherence` alias
works), evaluator labels, and rubric dimension ids. Binding uses narrow aliases
only; nothing is fuzzy-matched, because a wrong match here would create a
false-green gate.

For the current surface, binding happens in two stages:

| Condition | When | Result | Exit code |
|---|---|---|---|
| Threshold names a metric no evaluator declares | before any azd command runs | configuration error | `1` |
| Threshold is ambiguous across declared metrics | before any azd command runs | configuration error | `1` |
| Declared metric produced no score in the run | after the run | threshold recorded as failed | `2` |
| Bound threshold not satisfied | after the run | gate failure | `2` |

Catching a typo before submission means a misconfigured threshold never consumes
a cloud evaluation.

### What the current surface adds

The current surface exposes per-sample output, so AgentOps populates
`results.json` rows with one entry per sample, including failed and errored
samples, and computes each aggregate metric as the mean of its per-sample
scores. The run object itself carries only counts. The legacy surface remains
aggregate-only.

A run that produced zero samples, no decodable metrics, or a non-`completed`
terminal status never reports a pass. Raw azd output is retained in the run's
artifact directory for successful and failed runs alike.

## Input mapping

Every evaluator receives a fixed set of named inputs. `input_mapping` decides
which part of the dataset row or the target response feeds each input. AgentOps
provides a preset per evaluator, so you only list the keys you want to override.

| Token | Resolves to |
|---|---|
| `$prompt` or `$row.input` | The `input` column of the dataset row |
| `$expected` or `$row.expected` | The `expected` column of the dataset row |
| `$prediction` or `$response.response` | The primary answer, read via `response_field` |
| `$response.<name>` | An extra field captured by the target's `response_fields` |
| `$retrieved_context` or `$response.context` | Live retrieved chunks returned by the same call |
| `$retrieved_context_items` | The same chunks as a list, for evaluators that expect items |
| `$context` or `$row.context` | Static context stored in the dataset row |
| `$telemetry.trace_id` | The trace ID of the invocation, when telemetry is available |

Use `$row.context` when the ground truth is fixed and lives in the dataset. Use
`$response.context` when you want to score what the agent retrieved at request
time. Mixing them silently is the most common reason a groundedness score looks
fine while retrieval is broken.

## Import production traces into a dataset

Real traffic is the best source of eval cases, because it contains the questions
users actually ask. `telemetry_imports` declares a named import that reads
Azure Monitor telemetry and writes an AgentOps JSONL dataset. AgentOps generates
the KQL, so you never pass raw query text.

```yaml
version: 1
agent: support-agent:3
dataset: .agentops/data/prod-candidates.jsonl

telemetry_imports:
  - name: prod-candidates
    source: azure-monitor
    target: application-insights
    resource_id: /subscriptions/<sub>/resourceGroups/<rg>/providers/microsoft.insights/components/<ai>
    time_range:
      lookback_days: 7
    filters:
      agent: support-agent
    fields:
      input: customDimensions.prompt
      response: customDimensions.completion
    privacy:
      redact_fields: [authorization, api_key, token, password, secret]
      max_field_length: 4000
    output:
      path: .agentops/data/prod-candidates.jsonl
      label_mode: pending
    max_rows: 200
```

Point `target` at `application-insights` (needs `resource_id`,
`application_id`, or `connection_string`) or `log-analytics` (needs
`workspace_id`). Use either `lookback_days` (1 to 90) or an explicit
`from`/`to` pair, never both.

`fields` overrides the auto-detection for a column. AgentOps already probes the
common shapes (`input`, `prompt`, `customDimensions.prompt`, and so on), so set
it only when your telemetry uses a name AgentOps cannot infer.

Then work the import in three steps, so nothing lands in your dataset unseen:

```bash
agentops telemetry validate prod-candidates        # check config and connectivity
agentops telemetry preview prod-candidates         # show the generated KQL and sample rows
agentops telemetry import prod-candidates --apply  # write the JSONL dataset and manifest
```

`agentops telemetry import` is a dry run without `--apply`. It prints what it
would write and touches nothing, which makes it safe to run on a shared machine.

### Choose a label mode

`output.label_mode` decides what goes into the `expected` column, and it changes
what the resulting dataset can be used for.

| Mode | `expected` is set to | Use it for |
|---|---|---|
| `self-similarity` (default) | The production response | Drift detection: catch when new behavior diverges from known production behavior |
| `pending` | Empty, every row flagged for review | Building human-verified ground truth before gating a release |

`self-similarity` is not human-verified ground truth. It answers "did the answer
change?", not "was the answer correct?". If production was already wrong, the
eval will happily certify the wrong answer. Use `pending` and fill the rows in
before you make the dataset a blocking gate.

Every imported row carries a `telemetry` block (trace ID, turn ID, timestamp,
source, target, and the import name) so you can jump from a failing eval row
back to the original production trace in Foundry or App Insights.

### Safety notes

- Do not treat production output as ground truth without review.
- Do not import payloads that contain personal or regulated data. `privacy.redact_fields`
  redacts on field-name fragments only, so it will not catch secrets embedded in
  free text. Read the `preview` output before you run with `--apply`.
- `privacy.include_raw` is `false` by default. Leave it off unless you have a
  specific reason, because it writes the untouched telemetry record.
- Keep credentials in environment variables. `agentops.yaml` is committed.
- `max_rows` caps the import (1 to 5000). Start small and inspect the result.
- Imported rows carry `metadata.needs_review: true`. Clear that flag deliberately, not in bulk.

## Mini-glossary
The tutorials defer to these definitions, so they live here once.

!!! note "Dimension"
    A dimension is a single named axis a rubric or evaluator scores. A Travel
    Agent rubric might score the dimensions `helpfulness`, `safety`, and
    `format_adherence` separately, so one response produces one score per
    dimension rather than a single blended number.

!!! note "Rubric"
    A rubric is an evaluator that scores responses against a written scoring
    guide, usually one score per dimension. For example, a rubric can define
    `helpfulness: 1 to 5` with a short description of what a 1 and a 5 look like,
    and the judge model applies that guide to each row. Rubric dimensions become
    metric names you can put thresholds on.

!!! note "smoke-core"
    A smoke-core is a small, fast smoke dataset plus the minimal evaluator set
    that gates it. It is the quick check you run on every change to catch obvious
    breakage in seconds, before the larger scenario datasets run. Think of it as
    the few rows and one or two evaluators that must always pass.

## Configuration model

`agentops.yaml` is the single source of truth. Keep it small and add only the
fields your target needs. For the complete schema, every top-level field, and
more examples, see [Built-in Evaluators](foundry-evaluation-sdk-built-in-evaluators.md)
for evaluator config and the tutorials for end-to-end setups.

```yaml
version: 1
agent: "https://api.example.com/chat"
dataset: .agentops/data/support.jsonl

request_field: message
response_field: text

thresholds:
  coherence: ">=3"
  avg_latency_seconds: "<=2"
```

## Try it

Run these five commands in order to go from an empty repo to a gated result.

1. Bootstrap the workspace and a starter `agentops.yaml` with the init wizard.

    ```bash
    agentops init
    ```

2. Inspect the repo and get an evaluator recommendation for your target and dataset.

    ```bash
    agentops eval analyze
    ```

3. Write the recommended eval assets once the plan looks right.

    ```bash
    agentops eval init
    ```

4. Send the dataset to the target, score the responses, and gate them against thresholds.

    ```bash
    agentops eval run
    ```

5. Regenerate the human-readable report from the latest results.

    ```bash
    agentops report generate
    ```

## Run from your coding agent

Install the AgentOps skills so your coding agent can run these steps for you.

```bash
agentops skills install --platform copilot
```

The skills that map to evaluation are:

| Skill | What it helps with |
|---|---|
| `agentops-config` | Generate and edit `agentops.yaml`. |
| `agentops-dataset` | Create JSONL datasets and pick the right scenario. |
| `agentops-eval` | Run evaluations, benchmark, and compare runs. |
| `agentops-report` | Interpret results and regenerate the report. |

## Next

Continue with the [Built-in Evaluators](foundry-evaluation-sdk-built-in-evaluators.md)
catalog, wire the gate into CI on the [Ship](ship.md) page, or pick a
[tutorial](tutorials.md) and follow it end to end.
