<h1 align="center">AgentOps Accelerator</h1>

<p align="center">
<b>Evaluate. Ship. Operate.</b>
<br/>
Continuous evaluation, safety testing, observability, and release readiness for Microsoft Foundry agents.
</p>

<p align="center">
<a href="https://aka.ms/agentops-accelerator"><b>Documentation</b></a> |
<a href="https://pypi.org/project/agentops-accelerator/">PyPI</a> |
<a href="https://marketplace.visualstudio.com/items?itemName=AgentOpsAccelerator.agentops-accelerator">VS Code Extension</a> |
<a href="https://github.com/Azure/agentops/releases/latest">Latest release</a>
</p>

<p align="center">
<a href="https://pypi.org/project/agentops-accelerator/"><img alt="PyPI" src="https://img.shields.io/pypi/v/agentops-accelerator.svg?label=PyPI&color=blue"/></a>
<a href="https://marketplace.visualstudio.com/items?itemName=AgentOpsAccelerator.agentops-accelerator"><img alt="VS Code Extension" src="https://img.shields.io/badge/VS%20Code-Extension-007ACC.svg?logo=visualstudiocode"/></a>
<a href="https://github.com/Azure/agentops/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/Azure/agentops/ci.yml?branch=develop&label=CI"/></a>
<a href="https://github.com/Azure/agentops/actions/workflows/release.yml"><img alt="Release" src="https://img.shields.io/github/actions/workflow/status/Azure/agentops/release.yml?label=Release"/></a>
<a href="https://github.com/Azure/agentops/blob/main/LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-green.svg"/></a>
</p>

AgentOps Accelerator helps Microsoft Foundry agent teams evaluate quality, prepare releases, monitor behavior, and operate reliably after launch. It gives you a practical starting point for agent operations, with Foundry integration as the default path and deeper setup guidance in the full docs.

## Get started

Install with [uv](https://docs.astral.sh/uv/). It downloads packages in
parallel and is usually several times faster than pip for this package.

```powershell
python -m pip install uv
uv tool install agentops-accelerator
agentops init
```

`uv tool install` puts the `agentops` command on your PATH in its own
environment. To install into the active virtual environment instead, run
`uv pip install agentops-accelerator`.

pip also works:

```powershell
python -m pip install agentops-accelerator
```

To install a specific release directly from GitHub:

```powershell
uv tool install "agentops-accelerator @ git+https://github.com/Azure/agentops.git@vX.Y.Z"
```

Replace `vX.Y.Z` with the desired release tag.

`agentops init` starts a guided setup that creates your `agentops.yaml` and
`.agentops/` workspace.

Next, follow the tutorial that matches your agent type:

- Open the documentation entry point:
  [https://aka.ms/agentops-accelerator](https://aka.ms/agentops-accelerator)
- Choose the Prompt Agent or Hosted/HTTP Agent tutorial from **Tutorials**.

## What it helps you do

Use AgentOps Accelerator when you need to:

- Evaluate an agent before release
- Compare changes across versions
- Capture release evidence
- Monitor agent quality and regressions
- Give teams a repeatable way to operate agents responsibly in production

The accelerator keeps the local workflow simple, then points you to the full
docs when you are ready to configure pipelines, dashboards, and release
practices.

## Learn more

For setup guides, tutorials, architecture, CI/CD guidance, Doctor checks, and
evaluator reference, start with the documentation site:

<p align="center">
<a href="https://aka.ms/agentops-accelerator"><b>https://aka.ms/agentops-accelerator</b></a>
</p>

## Run a first evaluation

```powershell
az login
$env:AZURE_AI_FOUNDRY_PROJECT_ENDPOINT = "https://<resource>.services.ai.azure.com/api/projects/<project>"
$env:AZURE_OPENAI_ENDPOINT = "https://<openai-resource>.openai.azure.com"
$env:AZURE_OPENAI_DEPLOYMENT = "gpt-4o-mini"
agentops eval analyze
agentops eval run
agentops doctor --evidence-pack
```

For Foundry targets, use either `project_endpoint:` in `agentops.yaml` or
`AZURE_AI_FOUNDRY_PROJECT_ENDPOINT`. Config wins when both are set.

Outputs land in `.agentops/results/latest/`:

- `results.json` - machine-readable (versioned, stable schema)
- `report.md` - human-readable, PR-friendly

Release evidence lands in `.agentops/release/latest/`:

- `evidence.json` - machine-readable production-readiness projection
- `evidence.md` - PR/release summary

Capture the first successful run as a baseline:

```powershell
New-Item -ItemType Directory -Force .agentops\baseline | Out-Null
Copy-Item .agentops\results\latest\results.json .agentops\baseline\results.json
```

To see a visible comparison, publish a new agent version with a prompt
that paraphrases instead of copying exact-answer requests, update
`agentops.yaml` to that new `name:version`, and compare against the
baseline:

```powershell
agentops eval run --baseline .agentops/baseline/results.json
```

The report grows a `Comparison vs Baseline` section with per-metric deltas.

---

## Commands

Install the optional `[mcp]` extra when you want the MCP server.

- `agentops --version` - show installed version.
- `agentops init` - bootstrap config and seed data.
- `agentops eval analyze` - check eval readiness.
- `agentops eval init` - bootstrap an azd `eval.yaml` recipe and wire `execution: azd`.
- `agentops eval run [--baseline PATH]` - run an evaluation.
- `agentops eval promote-traces --source FILE [--apply]` - promote local trace export files.
- `agentops report generate` - regenerate `report.md`.
- `agentops workflow analyze` - recommend CI/CD shape.
- `agentops workflow generate` - generate CI/CD workflows.
- `agentops skills install` - install Copilot or Claude skills.
- `agentops mcp serve` - start the MCP server (experimental).
- `agentops doctor [--evidence-pack]` - run readiness checks.

For runtime views such as monitoring, evaluations, and traces, open the Foundry
portal or Azure Monitor directly.

## Documentation

- [Foundry Prompt Agent tutorial](docs/tutorial-prompt-agent.md) - use this when the Foundry target is `agent: name:version`. Walks the sandbox to dev journey with a PR gate.
- [Hosted Agent tutorial](docs/tutorial-hosted-agent.md) - use this when Foundry runs your agent code as a managed hosted runtime behind a stable endpoint.
- [HTTP Agent tutorial](docs/tutorial-http-agent.md) - use this when the target is an HTTP service you operate behind your own URL.
- [End-to-end tutorial](docs/tutorial-end-to-end.md) - extends either of the above with the full sandbox to dev to qa to prod promotion, Foundry red-team scans, and trace-to-regression promotion.
- [Evaluation paths](docs/evaluation.md) - create datasets and choose local or Foundry cloud execution.
- [Azure Storage datasets](docs/azure-storage-datasets.md) - optionally read private Blob or ADLS Gen2 datasets with Azure identity.
- [Core concepts](docs/concepts.md)
- [How it works](docs/how-it-works.md)
- [Doctor explained](docs/doctor-explained.md)
- [CI/CD with GitHub Actions](docs/ci-github-actions.md)
- [Built-in evaluator reference](docs/foundry-evaluation-sdk-built-in-evaluators.md)
- [Stability and versioning](docs/stability.md) - what 1.x keeps compatible, what can change, and what is experimental.
- [Release process](docs/release-process.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development, testing, and contribution guidance.