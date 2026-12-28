# Stability and versioning

AgentOps Accelerator 1.0.0 is the first stable release. This page lists what
the 1.x releases keep compatible, what can change, and what is experimental.

## Versioning

AgentOps follows [Semantic Versioning](https://semver.org/).

| Release | What it can contain |
|---|---|
| Patch (`1.0.x`) | Bug fixes, dependency refreshes, and documentation. No change to the stable surface. |
| Minor (`1.x.0`) | New commands, flags, config fields, evaluators, and Doctor findings. Deprecations. Existing stable behavior keeps working. |
| Major (`2.0.0`) | Removal or incompatible change of anything on the stable surface. |

Every release lists its changes in the [changelog](https://github.com/Azure/agentops/blob/main/CHANGELOG.md).

## Stable surface

### CLI commands and flags

These commands and flags keep their names and meaning in all 1.x releases.

| Command | Flags |
|---|---|
| `agentops` | `--version`, `--verbose` |
| `agentops init` | `--force`, `--dir`, `--no-prompt`, `--reconfigure`, `--no-appinsights`, `--project-endpoint`, `--agent`, `--dataset`, `--appinsights-connection-string`, `--azd-env` |
| `agentops init show` | `--dir`, `--reveal-secrets` |
| `agentops eval analyze` | `--dir`, `--format`, `--out` |
| `agentops eval init` | `--config`, `--dir`, `--dataset`, `--force` |
| `agentops eval run` | `--config`, `--output`, `--baseline`, `--format`, `--agent` |
| `agentops eval promote-traces` | `--source`, `--out`, `--max-rows`, `--label-mode`, `--apply` |
| `agentops report generate` | `--in`, `--out`, `--format` |
| `agentops prompt pull` | `--config`, `--out`, `--project-endpoint`, `--force`, `--update-config` / `--no-update-config` |
| `agentops workflow analyze` | `--dir`, `--format`, `--out` |
| `agentops workflow generate` | `--force`, `--dir`, `--kinds`, `--platform`, `--deploy-mode`, `--doctor-gate` |
| `agentops skills install` | `--platform`, `--from`, `--force`, `--prompt`, `--dir` |
| `agentops doctor` | `--workspace`, `--config`, `--out`, `--lookback-days`, `--severity-fail`, `--categories`, `--exclude-rules`, `--no-preflight`, `--strict-preflight`, `--evidence-pack`, `--evidence-out` |
| `agentops assert run` | `--config`, `--assert-config`, `--results-dir`, `--suite`, `--run-id`, `--no-gate`, `--cached` |
| `agentops redteam run` | `--config`, `--target`, `--num-objectives`, `--output`, `--no-gate` |
| `agentops explain` and every `... explain` | `--no-pager`, `--format`, `--out`, `--open` |

### Exit codes

| Code | Meaning |
|---|---|
| `0` | The command ran and every threshold or configured gate passed. |
| `2` | The command ran and at least one threshold or configured gate failed. |
| `1` | Runtime or configuration error. |

### Configuration files

- `agentops.yaml` with `version: 1`. Existing fields keep their meaning. New
  optional fields can appear in minor releases.
- `.agentops/agent.yaml` (Doctor configuration) with `version: 1`, with the
  same rule.
- The environment variables documented in [How it works](how-it-works.md),
  such as `AZURE_AI_FOUNDRY_PROJECT_ENDPOINT` and `AZURE_OPENAI_DEPLOYMENT`.

### Output files

- `results.json` (`version: 1`) and `cloud_evaluation.json`. Existing fields
  keep their names, types, and meaning. New fields can appear in minor
  releases, so parsers must ignore fields they do not know.
- Release evidence `evidence.json` (`version: 1`), written by
  `agentops doctor --evidence-pack`, with the same rule.
- Doctor finding ids. An existing id keeps its meaning, so `--exclude-rules`
  lists keep working.

## What can change in a minor release

- The text of `report.md`, `evidence.md`, Doctor reports, terminal output,
  `--help`, and `explain` pages. Use the JSON files for automation.
- New Doctor findings and new auto-selected evaluators. A new finding can
  make a gate that uses `--severity-fail` fail where it passed before. Pin
  the AgentOps version in CI if you need the same gate on every run.
- Generated workflow and pipeline templates. Files you already generated do
  not change. Run `agentops workflow generate --force` to get the new version.
- Coding-agent skills installed by `agentops skills install`.
- Python modules inside the `agentops` package. They are not a public API.
  Use the CLI.
- Supported ranges of Azure SDK dependencies.

## Experimental

| Feature | Why it is experimental |
|---|---|
| `agentops mcp serve` | MCP clients and the protocol still change often. Tool names and arguments can change in any release. |

## Deprecation policy

Before a stable feature is removed, a minor release marks it as deprecated in
the changelog and, where possible, prints a warning when you use it. The
removal happens in the next major release at the earliest.

## Supported platforms

- Python 3.11 or newer.
- Windows and Linux. CI tests both. macOS is expected to work but is not
  tested in CI.
- Microsoft Foundry projects (prompt agents, hosted agents, and model
  deployments) and any HTTP agent that returns JSON, server-sent events, or
  text.
