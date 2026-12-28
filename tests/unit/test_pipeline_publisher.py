"""Unit tests for the optional Foundry publisher."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest

from agentops.core.results import (
    CommitInfo,
    ComparisonInfo,
    RegressedMetric,
    RegressionInsight,
    RowMetric,
    RowResult,
    RunResult,
    RunSummary,
    TargetInfo,
)
from agentops.pipeline import publisher


def _build_run_result() -> RunResult:
    return RunResult(
        started_at="2026-04-27T14:00:00+00:00",
        finished_at="2026-04-27T14:00:01+00:00",
        duration_seconds=1.0,
        target=TargetInfo(kind="foundry_prompt", raw="my-agent:1"),
        dataset_path="dataset.jsonl",
        evaluators=["F1ScoreEvaluator"],
        rows=[
            RowResult(
                row_index=0,
                input="hi",
                expected="hello",
                response="hello",
                metrics=[RowMetric(name="f1_score", value=1.0, reason="exact match")],
            ),
            RowResult(
                row_index=1,
                input="bye",
                expected="goodbye",
                response="goodbye",
                metrics=[RowMetric(name="f1_score", value=0.5)],
            ),
        ],
        aggregate_metrics={"f1_score": 0.75},
        summary=RunSummary(
            items_total=2,
            items_passed_all=2,
            items_pass_rate=1.0,
            thresholds_total=0,
            thresholds_passed=0,
            threshold_pass_rate=1.0,
            overall_passed=True,
        ),
    )


def test_build_instance_rows_projects_metrics():
    rows = publisher._build_instance_rows(_build_run_result())
    assert rows == [
        {
            "line_number": 0,
            "inputs.input": "hi",
            "inputs.response": "hello",
            "inputs.ground_truth": "hello",
            "outputs.f1_score.score": 1.0,
            "outputs.f1_score.reason": "exact match",
            "metric.f1_score": 1.0,
        },
        {
            "line_number": 1,
            "inputs.input": "bye",
            "inputs.response": "goodbye",
            "inputs.ground_truth": "goodbye",
            "outputs.f1_score.score": 0.5,
            "metric.f1_score": 0.5,
        },
    ]


def test_publish_requires_endpoint(monkeypatch):
    monkeypatch.delenv("AZURE_AI_FOUNDRY_PROJECT_ENDPOINT", raising=False)
    with pytest.raises(ValueError, match="project_endpoint"):
        publisher.publish_to_foundry(_build_run_result())


def _install_fake_azure_modules(captured: Dict[str, Any]) -> None:
    """Inject lightweight stand-ins for azure-ai-evaluation and pandas."""

    fake_pandas = types.ModuleType("pandas")

    class _DataFrame:
        def __init__(self, rows: List[Dict[str, Any]]):
            self.rows = rows

    fake_pandas.DataFrame = _DataFrame  # type: ignore[attr-defined]
    sys.modules["pandas"] = fake_pandas

    fake_azure = types.ModuleType("azure")
    fake_evaluation = types.ModuleType("azure.ai.evaluation")
    fake_evaluate = types.ModuleType("azure.ai.evaluation._evaluate")
    fake_utils = types.ModuleType("azure.ai.evaluation._evaluate._utils")

    def _log_metrics_and_instance_results_onedp(**kwargs):
        captured.update(kwargs)
        return "https://ai.azure.com/projects/foo/evaluations/bar"

    fake_utils._log_metrics_and_instance_results_onedp = (  # type: ignore[attr-defined]
        _log_metrics_and_instance_results_onedp
    )
    fake_ai = types.ModuleType("azure.ai")

    sys.modules["azure"] = fake_azure
    sys.modules["azure.ai"] = fake_ai
    sys.modules["azure.ai.evaluation"] = fake_evaluation
    sys.modules["azure.ai.evaluation._evaluate"] = fake_evaluate
    sys.modules["azure.ai.evaluation._evaluate._utils"] = fake_utils


def test_publish_calls_onedp_with_expected_payload(monkeypatch):
    captured: Dict[str, Any] = {}
    _install_fake_azure_modules(captured)
    monkeypatch.delenv("AZURE_AI_FOUNDRY_PROJECT_ENDPOINT", raising=False)

    result = publisher.publish_to_foundry(
        _build_run_result(),
        project_endpoint="https://contoso.services.ai.azure.com/api/projects/p",
        evaluation_name="agentops-eval-test",
    )

    assert result.studio_url.startswith("https://ai.azure.com/")
    assert result.evaluation_name == "agentops-eval-test"
    assert captured["project_url"].endswith("/projects/p")
    assert captured["evaluation_name"] == "agentops-eval-test"
    assert captured["metrics"] == {"f1_score": 0.75}
    assert captured["name_map"] == {"f1_score": "f1_score"}
    assert len(captured["instance_results"].rows) == 2


def test_publish_falls_back_to_env_var(monkeypatch):
    captured: Dict[str, Any] = {}
    _install_fake_azure_modules(captured)
    monkeypatch.setenv(
        "AZURE_AI_FOUNDRY_PROJECT_ENDPOINT",
        "https://contoso.services.ai.azure.com/api/projects/from-env",
    )

    publisher.publish_to_foundry(_build_run_result())
    assert captured["project_url"].endswith("/projects/from-env")


def test_orchestrator_skips_publish_when_disabled(tmp_path: Path):
    from agentops.core.agentops_config import AgentOpsConfig
    from agentops.pipeline import orchestrator

    config = AgentOpsConfig(
        version=1,
        agent="model:gpt-4o-mini",
        dataset=Path("dataset.jsonl"),
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    result = _build_run_result()

    with mock.patch.object(publisher, "publish_to_foundry") as fake:
        orchestrator._publish_to_foundry_safely(result, config, output_dir, workspace=tmp_path)

    fake.assert_not_called()  # never reached because publish is None
    # The helper itself only runs when publish == "foundry"; we verify the
    # orchestrator branch by emulating that contract.


def test_orchestrator_swallows_publish_errors(tmp_path: Path):
    from agentops.core.agentops_config import AgentOpsConfig
    from agentops.pipeline import orchestrator

    config = AgentOpsConfig(
        version=1,
        agent="model:gpt-4o-mini",
        dataset=Path("dataset.jsonl"),
        publish=True,
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    result = _build_run_result()

    with mock.patch.object(
        publisher, "publish_to_foundry", side_effect=ImportError("no SDK")
    ):
        # Must not raise.
        orchestrator._publish_to_foundry_safely(result, config, output_dir, workspace=tmp_path)

    assert not (output_dir / "cloud_evaluation.json").exists()


def test_orchestrator_writes_cloud_evaluation_metadata(tmp_path: Path):
    from agentops.core.agentops_config import AgentOpsConfig
    from agentops.pipeline import orchestrator

    config = AgentOpsConfig(
        version=1,
        agent="model:gpt-4o-mini",
        dataset=Path("dataset.jsonl"),
        publish=True,
        project_endpoint="https://contoso.services.ai.azure.com/api/projects/p",
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    result = _build_run_result()

    fake_publish = publisher.PublishResult(
        studio_url="https://ai.azure.com/projects/p/evaluations/abc",
        evaluation_name="agentops-eval-abc",
    )
    with mock.patch.object(publisher, "publish_to_foundry", return_value=fake_publish):
        orchestrator._publish_to_foundry_safely(result, config, output_dir, workspace=tmp_path)

    meta_path = output_dir / "cloud_evaluation.json"
    assert meta_path.exists()
    import json
    payload = json.loads(meta_path.read_text(encoding="utf-8"))
    assert payload["report_url"].endswith("/abc")
    assert payload["evaluation_name"] == "agentops-eval-abc"


def _commit(sha: str) -> CommitInfo:
    return CommitInfo(
        sha=sha,
        short_sha=sha[:7],
        subject="A commit",
        author="Dev",
        authored_at="2026-09-01T10:00:00+00:00",
        source="ci",
    )


def test_orchestrator_patches_to_report_url_after_publish_completes(tmp_path: Path):
    """``build_comparison`` can only leave ``to_report_url=None`` for the
    run it's building - that run's own publish (if any) hasn't happened
    yet. Once this publish step completes, the already-persisted
    results.json/report.md must be patched with the real link rather than
    permanently missing it."""
    from agentops.core.agentops_config import AgentOpsConfig
    from agentops.pipeline import orchestrator, reporter

    config = AgentOpsConfig(
        version=1,
        agent="model:gpt-4o-mini",
        dataset=Path("dataset.jsonl"),
        publish=True,
        project_endpoint="https://contoso.services.ai.azure.com/api/projects/p",
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    result = _build_run_result()
    result.comparison = ComparisonInfo(
        baseline_path=".agentops/baseline/results.json",
        metrics=[],
        insight=RegressionInsight(
            from_run_id="2026-09-01T10:00:00+00:00",
            to_run_id="2026-09-10T14:03:00+00:00",
            from_commit=_commit("a" * 40),
            to_commit=_commit("b" * 40),
            regressed_metrics=[
                RegressedMetric(metric="f1_score", from_value=0.91, to_value=0.75)
            ],
            changed_inputs=[],
            explanation="Run aaaaaaa -> bbbbbbb: f1_score dropped from 0.91 to 0.75.",
            commits_available_locally=False,
            from_report_url="https://ai.azure.com/foundry/baseline",
            to_report_url=None,
        ),
    )
    # Simulate _persist already having run before this publish step, with
    # to_report_url still None at that point.
    (output_dir / "results.json").write_text(
        json.dumps(result.model_dump(mode="json"), indent=2), encoding="utf-8"
    )
    (output_dir / "report.md").write_text(reporter.render(result), encoding="utf-8")

    fake_publish = publisher.PublishResult(
        studio_url="https://ai.azure.com/projects/p/evaluations/current",
        evaluation_name="agentops-eval-current",
    )
    with mock.patch.object(publisher, "publish_to_foundry", return_value=fake_publish):
        orchestrator._publish_to_foundry_safely(result, config, output_dir, workspace=tmp_path)

    assert result.comparison.insight.to_report_url == (
        "https://ai.azure.com/projects/p/evaluations/current"
    )
    persisted = json.loads((output_dir / "results.json").read_text(encoding="utf-8"))
    assert persisted["comparison"]["insight"]["to_report_url"] == (
        "https://ai.azure.com/projects/p/evaluations/current"
    )
    report_text = (output_dir / "report.md").read_text(encoding="utf-8")
    assert "https://ai.azure.com/projects/p/evaluations/current" in report_text


def test_run_evaluation_cloud_uses_cloud_runner_and_does_not_invoke_locally(
    tmp_path: Path,
):
    """execution: cloud must route through cloud_runner and skip the
    local row-by-row invocation entirely. Per-row results come from the
    Foundry output_items download."""
    from agentops.core.agentops_config import AgentOpsConfig
    from agentops.pipeline import cloud_runner as _cp
    from agentops.pipeline import orchestrator

    dataset_path = tmp_path / "dataset.jsonl"
    dataset_path.write_text(
        '{"input": "hi", "expected": "hello"}\n'
        '{"input": "ping", "expected": "pong"}\n',
        encoding="utf-8",
    )

    config = AgentOpsConfig(
        version=1,
        agent="support-bot:1",
        dataset=dataset_path,
        execution="cloud",
        project_endpoint="https://contoso.services.ai.azure.com/api/projects/p",
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    fake_published = _cp.CloudRunResult(
        eval_id="eval-1",
        run_id="run-1",
        status="completed",
        report_url="https://ai.azure.com/foundry/runs/run-1",
        evaluation_name="agentops-cloud-abc",
        dataset={
            "mode": "foundry",
            "id": "azureai://accounts/a/projects/p/data/d/versions/v",
        },
        output_items=[
            {
                "datasource_item": {"input": "hi", "expected": "hello"},
                "sample": {"output_text": "hello"},
                "results": [
                    {"name": "similarity", "score": 4.5},
                    {"name": "coherence", "score": 5.0},
                ],
            },
            {
                "datasource_item": {"input": "ping", "expected": "pong"},
                "sample": {"output_text": "pong"},
                "results": [
                    {"name": "similarity", "score": 4.0},
                    {"name": "coherence", "score": 4.5},
                ],
            },
        ],
    )
    span = mock.Mock()
    span_cm = mock.MagicMock()
    span_cm.__enter__.return_value = span
    span_cm.__exit__.return_value = False

    with mock.patch.object(
        _cp, "run_on_foundry_cloud", return_value=fake_published,
    ) as cloud_mock, mock.patch.object(
        publisher, "publish_to_foundry",
    ) as classic_mock, mock.patch.object(
        orchestrator, "_evaluate_row",
    ) as evaluate_row_mock, mock.patch.object(
        orchestrator.telemetry, "eval_run_span", return_value=span_cm,
    ) as eval_span_mock, mock.patch.object(
        orchestrator.telemetry, "set_eval_run_result",
    ) as set_eval_result_mock:
        options = orchestrator.RunOptions(
            config_path=tmp_path / "agentops.yaml",
            output_dir=output_dir,
        )
        result = orchestrator._run_evaluation_cloud(config, options=options)

    # Agent was never invoked locally.
    evaluate_row_mock.assert_not_called()
    classic_mock.assert_not_called()
    cloud_mock.assert_called_once()
    eval_span_mock.assert_called_once()
    assert eval_span_mock.call_args.kwargs["backend_type"] == "foundry_cloud"
    set_eval_result_mock.assert_called_once()
    assert set_eval_result_mock.call_args.kwargs["items_total"] == 2
    span.set_attribute.assert_any_call("agentops.eval.execution", "cloud")
    span.set_attribute.assert_any_call("agentops.eval.cloud.eval_id", "eval-1")
    span.set_attribute.assert_any_call("agentops.eval.cloud.run_id", "run-1")
    span.set_attribute.assert_any_call("agentops.eval.cloud.dataset.mode", "foundry")

    # Per-row results came from the cloud output_items.
    assert len(result.rows) == 2
    assert result.rows[0].input == "hi"
    assert result.rows[0].response == "hello"
    assert {m.name for m in result.rows[0].metrics} == {"similarity", "coherence"}

    # Runtime (client-side) evaluators must be excluded from the cloud
    # path — otherwise their missing aggregates would fail the run.
    assert "avg_latency_seconds" not in result.evaluators
    threshold_metrics = {t.metric for t in result.thresholds}
    assert "avg_latency_seconds" not in threshold_metrics

    # cloud_evaluation.json was written.
    meta_path = output_dir / "cloud_evaluation.json"
    assert meta_path.exists()
    import json
    payload = json.loads(meta_path.read_text(encoding="utf-8"))
    assert payload["mode"] == "cloud"
    assert payload["eval_id"] == "eval-1"
    assert payload["run_id"] == "run-1"


def test_run_evaluation_cloud_requires_project_endpoint(tmp_path: Path, monkeypatch):
    """Cloud execution requires either project_endpoint in the config or
    the AZURE_AI_FOUNDRY_PROJECT_ENDPOINT env var."""
    from agentops.core.agentops_config import AgentOpsConfig
    from agentops.pipeline import orchestrator

    monkeypatch.delenv("AZURE_AI_FOUNDRY_PROJECT_ENDPOINT", raising=False)

    dataset_path = tmp_path / "dataset.jsonl"
    dataset_path.write_text('{"input": "hi"}\n', encoding="utf-8")

    config = AgentOpsConfig(
        version=1,
        agent="support-bot:1",
        dataset=dataset_path,
        execution="cloud",
        project_endpoint=None,
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    options = orchestrator.RunOptions(
        config_path=tmp_path / "agentops.yaml",
        output_dir=output_dir,
    )
    with pytest.raises(ValueError, match="project_endpoint"):
        orchestrator._run_evaluation_cloud(config, options=options)


def test_run_evaluation_cloud_rejects_non_foundry_target(tmp_path: Path):
    """execution: cloud still rejects plain HTTP targets."""
    from agentops.core.agentops_config import AgentOpsConfig
    from agentops.pipeline import orchestrator

    dataset_path = tmp_path / "dataset.jsonl"
    dataset_path.write_text('{"input": "hi"}\n', encoding="utf-8")

    config = AgentOpsConfig(
        version=1,
        agent="https://api.example.com/chat",
        dataset=dataset_path,
        execution="cloud",
        project_endpoint="https://x.example/api/projects/p",
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    options = orchestrator.RunOptions(
        config_path=tmp_path / "agentops.yaml",
        output_dir=output_dir,
    )
    with pytest.raises(
        ValueError, match="execution: cloud supports Foundry targets only"
    ) as excinfo:
        orchestrator._run_evaluation_cloud(config, options=options)
    assert "model:<deployment>" in str(excinfo.value)


def test_run_evaluation_cloud_accepts_model_deployment_target(tmp_path: Path):
    """agent: model:<deployment> with execution: cloud routes through the
    cloud runner and records target and judge separately."""
    from agentops.core.agentops_config import AgentOpsConfig
    from agentops.pipeline import cloud_runner as _cp
    from agentops.pipeline import orchestrator

    dataset_path = tmp_path / "dataset.jsonl"
    dataset_path.write_text(
        '{"input": "hi", "expected": "hello"}\n', encoding="utf-8",
    )
    config = AgentOpsConfig(
        version=1,
        agent="model:gpt-4o",
        dataset=dataset_path,
        execution="cloud",
        project_endpoint="https://contoso.services.ai.azure.com/api/projects/p",
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    fake_published = _cp.CloudRunResult(
        eval_id="eval-9",
        run_id="run-9",
        status="completed",
        report_url=None,
        evaluation_name="agentops-cloud-model",
        output_items=[
            {
                "datasource_item": {"input": "hi", "expected": "hello"},
                "sample": {
                    "output": [{"role": "assistant", "content": "hello there"}],
                },
                "results": [{"name": "coherence", "score": 4.0}],
            },
        ],
        target={"kind": "model", "type": "azure_ai_model", "deployment": "gpt-4o"},
        judge_deployment="gpt-4o-mini",
    )
    span_cm = mock.MagicMock()
    span_cm.__enter__.return_value = mock.Mock()
    span_cm.__exit__.return_value = False
    messages: List[str] = []

    with mock.patch.object(
        _cp, "run_on_foundry_cloud", return_value=fake_published,
    ) as cloud_mock, mock.patch.object(
        orchestrator, "_evaluate_row",
    ) as evaluate_row_mock, mock.patch.object(
        orchestrator.telemetry, "eval_run_span", return_value=span_cm,
    ), mock.patch.object(orchestrator.telemetry, "set_eval_run_result"):
        options = orchestrator.RunOptions(
            config_path=tmp_path / "agentops.yaml",
            output_dir=output_dir,
            progress=messages.append,
        )
        result = orchestrator._run_evaluation_cloud(config, options=options)

    evaluate_row_mock.assert_not_called()
    cloud_mock.assert_called_once()
    submitted = cloud_mock.call_args.args[0]
    assert submitted.target.kind == "model_direct"
    assert submitted.target.deployment == "gpt-4o"

    assert result.rows[0].response == "hello there"
    assert result.rows[0].metrics[0].name == "coherence"

    payload = json.loads(
        (output_dir / "cloud_evaluation.json").read_text(encoding="utf-8")
    )
    assert payload["eval_id"] == "eval-9"
    assert payload["run_id"] == "run-9"
    assert payload["target"]["kind"] == "model"
    assert payload["target"]["deployment"] == "gpt-4o"
    assert payload["judge_deployment"] == "gpt-4o-mini"

    report_text = (output_dir / "report.md").read_text(encoding="utf-8")
    assert "Target (model under test):** `gpt-4o`" in report_text
    assert "Judge deployment:** `gpt-4o-mini`" in report_text

    joined = "\n".join(messages)
    assert "eval_id" in joined and "run_id" in joined
    assert "target=model:gpt-4o judge=gpt-4o-mini" in joined


def test_run_evaluation_cloud_rejects_hosted_agent_without_version(tmp_path: Path):
    """A hosted URL without /versions/ cannot name an azure_ai_agent target,
    so the guard must reject it with an actionable message instead of
    failing deep inside the Foundry SDK call."""
    from agentops.core.agentops_config import AgentOpsConfig
    from agentops.pipeline import orchestrator

    dataset_path = tmp_path / "dataset.jsonl"
    dataset_path.write_text('{"input": "hi"}\n', encoding="utf-8")

    config = AgentOpsConfig(
        version=1,
        agent="https://acct.services.ai.azure.com/api/projects/p/agents/bot",
        dataset=dataset_path,
        execution="cloud",
        project_endpoint="https://x.example/api/projects/p",
    )
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    options = orchestrator.RunOptions(
        config_path=tmp_path / "agentops.yaml",
        output_dir=output_dir,
    )
    with pytest.raises(ValueError, match="could not derive an agent name"):
        orchestrator._run_evaluation_cloud(config, options=options)
