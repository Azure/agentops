"""Unit tests for the cloud (New Foundry) publisher."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from agentops.core.results import (
    RowMetric,
    RowResult,
    RunResult,
    RunSummary,
    TargetInfo,
)
from agentops.core.agentops_config import DatasetSyncConfig
from agentops.pipeline import cloud_runner


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_result(*, kind: str = "foundry_prompt", name: str = "support-bot",
                 version: str = "1") -> RunResult:
    return RunResult(
        started_at="2026-05-06T10:00:00+00:00",
        finished_at="2026-05-06T10:00:05+00:00",
        duration_seconds=5.0,
        target=TargetInfo(
            kind=kind, raw=f"{name}:{version}", name=name, version=version,
        ),
        dataset_path="dataset.jsonl",
        evaluators=["CoherenceEvaluator", "FluencyEvaluator"],
        rows=[
            RowResult(
                row_index=0,
                input="hi",
                expected="hello",
                response="hello",
                metrics=[
                    RowMetric(name="coherence", value=4.0),
                    RowMetric(name="fluency", value=4.0),
                    RowMetric(name="avg_latency_seconds", value=1.2),
                ],
            ),
        ],
        aggregate_metrics={
            "coherence": 4.0,
            "fluency": 4.0,
            "avg_latency_seconds": 1.2,
        },
        summary=RunSummary(
            items_total=1,
            items_passed_all=1,
            items_pass_rate=1.0,
            thresholds_total=0,
            thresholds_passed=0,
            threshold_pass_rate=1.0,
            overall_passed=True,
        ),
    )


@pytest.fixture
def dataset_file(tmp_path: Path) -> Path:
    """A two-row JSONL dataset on disk."""
    path = tmp_path / "dataset.jsonl"
    path.write_text(
        "\n".join([
            json.dumps({"input": "hi", "expected": "hello"}),
            json.dumps({"input": "bye", "expected": "goodbye"}),
        ]) + "\n",
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# _build_testing_criteria
# ---------------------------------------------------------------------------


def test_build_testing_criteria_maps_quality_evaluators(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    result = _make_result()
    criteria = cloud_runner._build_testing_criteria(result)

    azure_names = {c["evaluator_name"] for c in criteria}
    assert "builtin.coherence" in azure_names
    assert "builtin.fluency" in azure_names
    # Every criterion is an azure_ai_evaluator entry with a stable name.
    for c in criteria:
        assert c["type"] == "azure_ai_evaluator"
        assert c["name"] in {"coherence", "fluency"}
        assert c["initialization_parameters"] == {"deployment_name": "gpt-4o-mini"}
        assert c["data_mapping"]["response"] == "{{sample.output_text}}"


def test_build_testing_criteria_skips_latency(monkeypatch):
    """avg_latency_seconds is a runtime-only metric and must NOT become an
    azure_ai_evaluator (Foundry has its own server-side latency view)."""
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    result = _make_result()
    criteria = cloud_runner._build_testing_criteria(result)
    names = {c["name"] for c in criteria}
    assert "avg_latency_seconds" not in names


def test_build_testing_criteria_uses_selected_evaluators_when_metrics_empty(monkeypatch):
    """Cloud publish should still know what to evaluate if local invocation
    failed before any row metrics were produced."""
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    result = _make_result()
    result.aggregate_metrics.clear()

    criteria = cloud_runner._build_testing_criteria(result)

    azure_names = {c["evaluator_name"] for c in criteria}
    assert "builtin.coherence" in azure_names
    assert "builtin.fluency" in azure_names


def test_build_testing_criteria_requires_deployment_for_ai_evaluators(monkeypatch):
    monkeypatch.delenv("AZURE_OPENAI_DEPLOYMENT", raising=False)
    monkeypatch.delenv("AZURE_AI_MODEL_DEPLOYMENT_NAME", raising=False)

    with pytest.raises(ValueError, match="AZURE_OPENAI_DEPLOYMENT"):
        cloud_runner._build_testing_criteria(_make_result())


def test_build_testing_criteria_warns_on_unknown_evaluator(caplog):
    """Metrics whose preset has no azure_ai_evaluator mapping are logged
    and skipped, never raised — local results.json remains canonical."""
    result = _make_result()
    # Drop into an unknown evaluator class via monkey-patch-style override:
    # we add a synthetic preset to CATALOG so the lookup hits, but with a
    # class_name that is not in _AZURE_AI_EVALUATOR_NAMES.
    from agentops.core import evaluators as _ev

    fake = _ev.EvaluatorPreset(
        name="MyCustomEvaluator",
        class_name="MyCustomEvaluator",
        score_key="my_custom",
        input_mapping={"query": "$prompt"},
        default_threshold=None,
        categories=frozenset({"agent"}),
    )
    result.evaluators = ["MyCustomEvaluator"]
    result.aggregate_metrics.clear()
    with mock.patch.dict(_ev.CATALOG, {"MyCustomEvaluator": fake}):
        with caplog.at_level("WARNING"):
            criteria = cloud_runner._build_testing_criteria(result)
    assert all(c["name"] != "my_custom" for c in criteria)
    assert any("no azure_ai_evaluator mapping" in rec.message for rec in caplog.records)


# ---------------------------------------------------------------------------
# _build_item_schema
# ---------------------------------------------------------------------------


def test_build_item_schema_uses_first_row_keys(dataset_file: Path):
    schema = cloud_runner._build_item_schema(dataset_file)
    assert schema["type"] == "object"
    assert set(schema["properties"].keys()) == {"input", "expected"}
    assert set(schema["required"]) == {"input", "expected"}


def test_build_item_schema_empty_file_falls_back(tmp_path: Path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    schema = cloud_runner._build_item_schema(empty)
    assert "input" in schema["properties"]


def test_remote_snapshot_upload_keeps_source_uri_out_of_local_lineage(
    tmp_path: Path,
) -> None:
    snapshot = tmp_path / "agentops-dataset-private.jsonl"
    snapshot.write_text('{"input":"hi","expected":"hello"}\n', encoding="utf-8")
    source_uri = (
        "https://examplestorage.blob.core.windows.net/evals/customer-support.jsonl"
    )

    source, lineage = cloud_runner._build_dataset_source(
        snapshot,
        DatasetSyncConfig(mode="inline"),
        project_client=SimpleNamespace(),
        progress=lambda _message: None,
        source_uri=source_uri,
        display_name="customer-support.jsonl",
    )

    assert source["type"] == "file_content"
    assert lineage["source_uri"] == source_uri
    assert "local_path" not in lineage
    assert str(snapshot) not in json.dumps(lineage)


def test_foundry_dataset_name_is_derived_from_remote_object_name(
    tmp_path: Path,
    monkeypatch,
) -> None:
    snapshot = tmp_path / "agentops-dataset-private.jsonl"
    snapshot.write_text('{"input":"hi"}\n', encoding="utf-8")
    uploaded: dict[str, str] = {}

    def fake_upload(_client, *, name, version, dataset_path, progress):
        uploaded.update(name=name, version=version, path=str(dataset_path))
        return SimpleNamespace(id="dataset-id", dataUri="azureai://dataset")

    monkeypatch.setattr(cloud_runner, "_get_or_upload_foundry_dataset", fake_upload)

    _, lineage = cloud_runner._build_dataset_source(
        snapshot,
        DatasetSyncConfig(mode="foundry"),
        project_client=SimpleNamespace(),
        progress=lambda _message: None,
        source_uri=(
            "https://examplestorage.dfs.core.windows.net/evals/"
            "golden-customer-support.jsonl"
        ),
        display_name="golden-customer-support.jsonl",
    )

    assert uploaded["name"] == "agentops-golden-customer-support"
    assert uploaded["path"] == str(snapshot)
    assert lineage["source_uri"].endswith("/golden-customer-support.jsonl")
    assert "local_path" not in lineage


# ---------------------------------------------------------------------------
# Validation guards
# ---------------------------------------------------------------------------


def test_publish_rejects_non_foundry_targets(dataset_file: Path):
    result = _make_result(kind="http_json")
    with pytest.raises(
        ValueError, match="execution: cloud supports Foundry targets only"
    ) as excinfo:
        cloud_runner.run_on_foundry_cloud(
            result,
            dataset_path=dataset_file,
            project_endpoint="https://x.example/api/projects/p",
        )
    assert "model:<deployment>" in str(excinfo.value)
    assert "execution: local" in str(excinfo.value)


def test_publish_accepts_hosted_agent_with_resolved_reference(dataset_file: Path):
    """A hosted agent endpoint carries the same name/version a prompt agent
    spells as 'name:version', so cloud execution must accept it."""
    result = _make_result(kind="foundry_hosted")
    result.target = TargetInfo(
        kind="foundry_hosted",
        raw=(
            "https://acct.services.ai.azure.com/api/projects/p"
            "/agents/support-bot/versions/1"
        ),
        name="support-bot",
        version="1",
    )
    # Guard passes; failure comes later from the absent azure SDK/network,
    # never from the target-kind check itself.
    with pytest.raises(Exception) as excinfo:  # noqa: PT011
        cloud_runner.run_on_foundry_cloud(
            result,
            dataset_path=dataset_file,
            project_endpoint="https://x.example/api/projects/p",
        )
    assert "supports Foundry targets only" not in str(excinfo.value)


def test_publish_rejects_hosted_agent_without_version(dataset_file: Path):
    """A hosted URL with no /versions/ segment cannot be resolved to an
    azure_ai_agent target; the error must say how to fix it."""
    result = _make_result(kind="foundry_hosted")
    result.target = TargetInfo(
        kind="foundry_hosted",
        raw="https://acct.services.ai.azure.com/api/projects/p/agents/bot",
        name=None,
        version=None,
    )
    with pytest.raises(ValueError, match="could not derive an agent name"):
        cloud_runner.run_on_foundry_cloud(
            result,
            dataset_path=dataset_file,
            project_endpoint="https://x.example/api/projects/p",
        )


def test_publish_requires_dataset_to_exist(tmp_path: Path):
    result = _make_result()
    missing = tmp_path / "does_not_exist.jsonl"
    with pytest.raises(ValueError, match="dataset file not found"):
        cloud_runner.run_on_foundry_cloud(
            result,
            dataset_path=missing,
            project_endpoint="https://x.example/api/projects/p",
        )


def test_publish_requires_name_and_version(dataset_file: Path):
    """Even if target.kind is foundry_prompt, missing name/version (could
    happen with a mistakenly hand-built TargetInfo) is rejected."""
    result = _make_result()
    # Bypass model validation by reconstructing the info directly.
    result.target = TargetInfo(
        kind="foundry_prompt", raw="bot:1", name=None, version="1",
    )
    with pytest.raises(ValueError, match="fully qualified"):
        cloud_runner.run_on_foundry_cloud(
            result,
            dataset_path=dataset_file,
            project_endpoint="https://x.example/api/projects/p",
        )


# ---------------------------------------------------------------------------
# _poll_until_terminal
# ---------------------------------------------------------------------------


def test_poll_returns_when_status_completed():
    """Polling stops as soon as the run hits a terminal status."""
    statuses = iter(["queued", "in_progress", "completed"])

    def _retrieve(eval_id: str, run_id: str):
        return SimpleNamespace(status=next(statuses))

    fake_runs = SimpleNamespace(retrieve=_retrieve)
    fake_evals = SimpleNamespace(runs=fake_runs)
    fake_client = SimpleNamespace(evals=fake_evals)

    with mock.patch("agentops.pipeline.cloud_runner.time.sleep") as sleep:
        run = cloud_runner._poll_until_terminal(
            fake_client,
            eval_id="e1", run_id="r1",
            interval_seconds=0.0, max_attempts=10,
            progress=lambda _msg: None,
        )
    assert run.status == "completed"
    # We slept after each non-terminal poll (queued + in_progress).
    assert sleep.call_count == 2


def test_poll_emits_elapsed_heartbeat_when_status_does_not_change():
    """Long cloud runs should not look stuck when Foundry keeps one status."""
    statuses = iter(["queued", "queued", "completed"])

    def _retrieve(eval_id: str, run_id: str):
        return SimpleNamespace(status=next(statuses))

    fake_runs = SimpleNamespace(retrieve=_retrieve)
    fake_evals = SimpleNamespace(runs=fake_runs)
    fake_client = SimpleNamespace(evals=fake_evals)
    progress_messages: list[str] = []

    with mock.patch("agentops.pipeline.cloud_runner.time.sleep"):
        with mock.patch(
            "agentops.pipeline.cloud_runner.time.monotonic",
            side_effect=[0.0, 0.0, 11.0, 12.0],
        ):
            run = cloud_runner._poll_until_terminal(
                fake_client,
                eval_id="e1", run_id="r1",
                interval_seconds=0.0, max_attempts=10,
                progress=progress_messages.append,
            )

    assert run.status == "completed"
    assert any("run status -> queued" in msg for msg in progress_messages)
    assert any("still queued" in msg and "elapsed 11s" in msg for msg in progress_messages)
    assert any("run status -> completed" in msg for msg in progress_messages)


def test_poll_times_out_when_never_terminal():
    """Hitting max_attempts raises a clear RuntimeError."""

    def _retrieve(eval_id: str, run_id: str):
        return SimpleNamespace(status="queued")

    fake_runs = SimpleNamespace(retrieve=_retrieve)
    fake_evals = SimpleNamespace(runs=fake_runs)
    fake_client = SimpleNamespace(evals=fake_evals)

    with mock.patch("agentops.pipeline.cloud_runner.time.sleep"):
        with pytest.raises(RuntimeError, match="did not finish"):
            cloud_runner._poll_until_terminal(
                fake_client,
                eval_id="e1", run_id="r1",
                interval_seconds=0.0, max_attempts=3,
                progress=lambda _msg: None,
            )


# ---------------------------------------------------------------------------
# _extract_report_url
# ---------------------------------------------------------------------------


def test_extract_report_url_from_attribute():
    run = SimpleNamespace(report_url="https://portal/x", status="completed")
    assert cloud_runner._extract_report_url(run) == "https://portal/x"


def test_extract_report_url_from_metadata():
    run = SimpleNamespace(
        status="completed",
        metadata={"report_url": "https://portal/y"},
    )
    assert cloud_runner._extract_report_url(run) == "https://portal/y"


def test_extract_report_url_returns_none_when_absent():
    run = SimpleNamespace(status="completed")
    assert cloud_runner._extract_report_url(run) is None


# ---------------------------------------------------------------------------
# End-to-end happy path with a fully mocked OpenAI/Foundry client
# ---------------------------------------------------------------------------


class _FakeFiles:
    def __init__(self) -> None:
        self.uploaded: list = []

    def create(self, *, file, purpose):
        self.uploaded.append((file.name if hasattr(file, "name") else None, purpose))
        return SimpleNamespace(id="file-abc")


class _FakeRuns:
    def __init__(self, statuses):
        self._statuses = list(statuses)
        self.created_with: dict = {}

    def create(self, *, eval_id, name, data_source):
        self.created_with = {
            "eval_id": eval_id, "name": name, "data_source": data_source,
        }
        return SimpleNamespace(id="run-xyz")

    def retrieve(self, *, eval_id, run_id):
        status = self._statuses.pop(0) if self._statuses else "completed"
        return SimpleNamespace(
            id=run_id,
            status=status,
            report_url="https://ai.azure.com/foundry/runs/run-xyz",
        )


class _FakeEvals:
    def __init__(self, statuses):
        self.runs = _FakeRuns(statuses)
        self.created_with: dict = {}

    def create(self, *, name, data_source_config, testing_criteria):
        self.created_with = {
            "name": name,
            "data_source_config": data_source_config,
            "testing_criteria": testing_criteria,
        }
        return SimpleNamespace(id="eval-123")


class _FakeOpenAIClient:
    def __init__(self, statuses):
        self.files = _FakeFiles()
        self.evals = _FakeEvals(statuses)


class _FakeDatasets:
    def __init__(self, *, fail_upload: bool = False, existing: dict | None = None):
        self.fail_upload = fail_upload
        self.existing = existing
        self.get_calls: list = []
        self.upload_calls: list = []

    def get(self, *, name, version):
        self.get_calls.append((name, version))
        if self.existing is not None:
            return self.existing
        raise RuntimeError("not found")

    def upload_file(self, *, name, version, file_path):
        self.upload_calls.append((name, version, file_path))
        if self.fail_upload:
            raise RuntimeError("upload denied")
        return {
            "id": f"azureai://datasets/{name}/versions/{version}",
            "name": name,
            "version": version,
            "dataUri": "https://storage.example/dataset.jsonl",
        }


class _FakeProjectClient:
    def __init__(self, openai_client, *, datasets: _FakeDatasets | None = None):
        self._openai = openai_client
        self.datasets = datasets or _FakeDatasets()

    def get_openai_client(self):
        # NB: must be callable with NO arguments — we never want callers
        # to pass api_version (regression guard).
        return self._openai


def test_run_on_foundry_cloud_happy_path(dataset_file: Path):
    """End-to-end happy path with all Azure SDKs mocked.

    Verifies:
        - dataset rows are synced to Foundry and referenced as file_id
    - testing_criteria contain only mappable evaluators (coherence + fluency)
    - data_source carries an azure_ai_agent target with name + version
    - target is built from result.target (not the raw string)
    - polling runs to completion and the result captures the portal URL
    """
    fake_openai = _FakeOpenAIClient(statuses=["queued", "completed"])
    fake_project = _FakeProjectClient(fake_openai)

    fake_projects_module = mock.MagicMock()
    fake_projects_module.AIProjectClient = mock.MagicMock(return_value=fake_project)
    fake_identity_module = mock.MagicMock()

    progress_messages: list = []

    with mock.patch.dict(
        "sys.modules",
        {
            "azure.ai.projects": fake_projects_module,
            "azure.identity": fake_identity_module,
        },
    ):
        with mock.patch.dict(
            "os.environ", {"AZURE_OPENAI_DEPLOYMENT": "gpt-4o-mini"}
        ):
            with mock.patch("agentops.pipeline.cloud_runner.time.sleep"):
                published = cloud_runner.run_on_foundry_cloud(
                    _make_result(),
                dataset_path=dataset_file,
                project_endpoint="https://contoso.services.ai.azure.com/api/projects/p",
                poll_interval_seconds=0.0,
                max_poll_attempts=5,
                progress=progress_messages.append,
            )


    # The SDK was called with the right project endpoint.
    fake_projects_module.AIProjectClient.assert_called_once()
    _, kwargs = fake_projects_module.AIProjectClient.call_args
    assert kwargs["endpoint"].endswith("/api/projects/p")

    # Testing criteria contain only the mappable evaluators.
    criteria = fake_openai.evals.created_with["testing_criteria"]
    azure_names = {c["evaluator_name"] for c in criteria}
    assert "builtin.coherence" in azure_names
    assert "builtin.fluency" in azure_names
    assert all(c["initialization_parameters"]["deployment_name"] == "gpt-4o-mini" for c in criteria)
    assert all("data_mapping" in c for c in criteria)

    # The data_source uses azure_ai_target_completions with the right agent.
    data_source = fake_openai.evals.runs.created_with["data_source"]
    assert data_source["type"] == "azure_ai_target_completions"
    target = data_source["target"]
    assert target["type"] == "azure_ai_agent"
    assert target["name"] == "support-bot"
    assert target["version"] == "1"
    assert data_source["input_messages"]["template"][0]["content"]["text"] == "{{item.input}}"
    assert data_source["source"]["type"] == "file_id"
    assert data_source["source"]["id"].startswith(
        "azureai://datasets/agentops-dataset/versions/sha256-"
    )

    # Result captures status + portal URL.
    assert published.status == "completed"
    assert published.eval_id == "eval-123"
    assert published.run_id == "run-xyz"
    assert published.report_url == "https://ai.azure.com/foundry/runs/run-xyz"
    assert published.dataset["mode"] == "foundry"
    assert published.dataset["requested_mode"] == "auto"
    assert published.dataset["source_type"] == "file_id"
    assert published.dataset["foundry_name"] == "agentops-dataset"
    assert published.dataset["foundry_id"].startswith("azureai://datasets/")
    assert published.dataset["sha256"]

    # Progress messages went through.
    assert any("syncing dataset to Foundry" in m for m in progress_messages)
    assert any("status -> completed" in m for m in progress_messages)


def test_run_on_foundry_cloud_inline_mode_uses_file_content(dataset_file: Path):
    fake_openai = _FakeOpenAIClient(statuses=["queued", "completed"])
    fake_project = _FakeProjectClient(fake_openai)
    fake_projects_module = mock.MagicMock()
    fake_projects_module.AIProjectClient = mock.MagicMock(return_value=fake_project)
    fake_identity_module = mock.MagicMock()

    with mock.patch.dict(
        "sys.modules",
        {
            "azure.ai.projects": fake_projects_module,
            "azure.identity": fake_identity_module,
        },
    ):
        with mock.patch.dict(
            "os.environ", {"AZURE_OPENAI_DEPLOYMENT": "gpt-4o-mini"}
        ):
            with mock.patch("agentops.pipeline.cloud_runner.time.sleep"):
                published = cloud_runner.run_on_foundry_cloud(
                    _make_result(),
                    dataset_path=dataset_file,
                    project_endpoint="https://contoso.services.ai.azure.com/api/projects/p",
                    dataset_sync=DatasetSyncConfig(mode="inline"),
                    poll_interval_seconds=0.0,
                    max_poll_attempts=5,
                )

    data_source = fake_openai.evals.runs.created_with["data_source"]
    assert data_source["source"]["type"] == "file_content"
    assert data_source["source"]["content"][0]["item"] == {
        "input": "hi",
        "expected": "hello",
    }
    assert published.dataset["mode"] == "inline"
    assert published.dataset["requested_mode"] == "inline"
    assert "eval-data-*" in published.dataset["foundry_behavior"]


def test_run_on_foundry_cloud_required_foundry_mode_does_not_fallback(
    dataset_file: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")
    fake_openai = _FakeOpenAIClient(statuses=["queued", "completed"])
    fake_project = _FakeProjectClient(
        fake_openai,
        datasets=_FakeDatasets(fail_upload=True),
    )
    fake_projects_module = mock.MagicMock()
    fake_projects_module.AIProjectClient = mock.MagicMock(return_value=fake_project)
    fake_identity_module = mock.MagicMock()

    with mock.patch.dict(
        "sys.modules",
        {
            "azure.ai.projects": fake_projects_module,
            "azure.identity": fake_identity_module,
        },
    ):
        with pytest.raises(RuntimeError, match="upload denied"):
            cloud_runner.run_on_foundry_cloud(
                _make_result(),
                dataset_path=dataset_file,
                project_endpoint="https://contoso.services.ai.azure.com/api/projects/p",
                dataset_sync=DatasetSyncConfig(mode="foundry"),
            )


def test_run_on_foundry_cloud_auto_falls_back_to_inline(dataset_file: Path):
    fake_openai = _FakeOpenAIClient(statuses=["queued", "completed"])
    fake_project = _FakeProjectClient(
        fake_openai,
        datasets=_FakeDatasets(fail_upload=True),
    )
    fake_projects_module = mock.MagicMock()
    fake_projects_module.AIProjectClient = mock.MagicMock(return_value=fake_project)
    fake_identity_module = mock.MagicMock()
    progress_messages: list[str] = []

    with mock.patch.dict(
        "sys.modules",
        {
            "azure.ai.projects": fake_projects_module,
            "azure.identity": fake_identity_module,
        },
    ):
        with mock.patch.dict(
            "os.environ", {"AZURE_OPENAI_DEPLOYMENT": "gpt-4o-mini"}
        ):
            with mock.patch("agentops.pipeline.cloud_runner.time.sleep"):
                published = cloud_runner.run_on_foundry_cloud(
                    _make_result(),
                    dataset_path=dataset_file,
                    project_endpoint="https://contoso.services.ai.azure.com/api/projects/p",
                    poll_interval_seconds=0.0,
                    max_poll_attempts=5,
                    progress=progress_messages.append,
                )

    data_source = fake_openai.evals.runs.created_with["data_source"]
    assert data_source["source"]["type"] == "file_content"
    assert published.dataset["status"] == "auto_fallback_inline"
    assert "upload denied" in published.dataset["sync_error"]
    assert any("using inline rows" in m for m in progress_messages)


def test_run_on_foundry_cloud_auto_fallback_summarizes_auth_noise(dataset_file: Path):
    fake_openai = _FakeOpenAIClient(statuses=["completed"])
    fake_project = _FakeProjectClient(
        fake_openai,
        datasets=_FakeDatasets(fail_upload=True),
    )
    noisy_auth_error = RuntimeError(
        "DefaultAzureCredential failed to retrieve a token from the included credentials.\n"
        "Attempted credentials:\n"
        "\tEnvironmentCredential: unavailable.\n"
        "\tAzureCliCredential: Failed to invoke the Azure CLI\n"
        "\tAzurePowerShellCredential: Failed to invoke PowerShell."
    )
    fake_project.datasets.get = mock.MagicMock(side_effect=noisy_auth_error)
    fake_projects_module = mock.MagicMock()
    fake_projects_module.AIProjectClient = mock.MagicMock(return_value=fake_project)
    fake_identity_module = mock.MagicMock()
    progress_messages: list[str] = []

    with mock.patch.dict(
        "sys.modules",
        {
            "azure.ai.projects": fake_projects_module,
            "azure.identity": fake_identity_module,
        },
    ):
        with mock.patch.dict(
            "os.environ", {"AZURE_OPENAI_DEPLOYMENT": "gpt-4o-mini"}
        ):
            with mock.patch("agentops.pipeline.cloud_runner.time.sleep"):
                published = cloud_runner.run_on_foundry_cloud(
                    _make_result(),
                    dataset_path=dataset_file,
                    project_endpoint="https://contoso.services.ai.azure.com/api/projects/p",
                    poll_interval_seconds=0.0,
                    max_poll_attempts=5,
                    progress=progress_messages.append,
                )

    assert published.dataset["status"] == "auto_fallback_inline"
    assert "DefaultAzureCredential" not in published.dataset["sync_error"]
    assert "EnvironmentCredential" not in published.dataset["sync_error"]
    assert "Azure authentication was unavailable" in published.dataset["sync_error"]
    fallback_messages = [m for m in progress_messages if "dataset sync unavailable" in m]
    assert fallback_messages
    assert "EnvironmentCredential" not in fallback_messages[0]
    assert "using inline rows" in fallback_messages[0]


def test_run_on_foundry_cloud_raises_when_run_fails(dataset_file: Path):
    """A non-completed terminal status surfaces as a RuntimeError so the
    orchestrator can downgrade it to a warning + best-effort log."""
    fake_openai = _FakeOpenAIClient(statuses=["failed"])
    fake_project = _FakeProjectClient(fake_openai)

    fake_projects_module = mock.MagicMock()
    fake_projects_module.AIProjectClient = mock.MagicMock(return_value=fake_project)
    fake_identity_module = mock.MagicMock()

    with mock.patch.dict(
        "sys.modules",
        {
            "azure.ai.projects": fake_projects_module,
            "azure.identity": fake_identity_module,
        },
    ):
        with mock.patch.dict(
            "os.environ", {"AZURE_OPENAI_DEPLOYMENT": "gpt-4o-mini"}
        ):
            with mock.patch("agentops.pipeline.cloud_runner.time.sleep"):
                with pytest.raises(RuntimeError, match="status 'failed'"):
                    cloud_runner.run_on_foundry_cloud(
                        _make_result(),
                        dataset_path=dataset_file,
                        project_endpoint="https://x.example/api/projects/p",
                        poll_interval_seconds=0.0,
                        max_poll_attempts=2,
                    )


# ---------------------------------------------------------------------------
# Model deployment targets (azure_ai_model)
# ---------------------------------------------------------------------------


def _make_model_result(deployment: str = "gpt-4o") -> RunResult:
    result = _make_result()
    result.target = TargetInfo(
        kind="model_direct", raw=f"model:{deployment}", deployment=deployment,
    )
    return result


def _run_with_fakes(
    result: RunResult,
    dataset_path: Path,
    *,
    statuses=("completed",),
    judge: str = "gpt-4o-mini",
    openai_client=None,
):
    fake_openai = openai_client or _FakeOpenAIClient(statuses=list(statuses))
    fake_project = _FakeProjectClient(fake_openai)
    fake_projects_module = mock.MagicMock()
    fake_projects_module.AIProjectClient = mock.MagicMock(return_value=fake_project)
    progress_messages: list = []
    with mock.patch.dict(
        "sys.modules",
        {
            "azure.ai.projects": fake_projects_module,
            "azure.identity": mock.MagicMock(),
        },
    ):
        with mock.patch.dict("os.environ", {"AZURE_OPENAI_DEPLOYMENT": judge}):
            with mock.patch("agentops.pipeline.cloud_runner.time.sleep"):
                published = cloud_runner.run_on_foundry_cloud(
                    result,
                    dataset_path=dataset_path,
                    project_endpoint="https://x.example/api/projects/p",
                    poll_interval_seconds=0.0,
                    max_poll_attempts=3,
                    progress=progress_messages.append,
                )
    return published, fake_openai, progress_messages


def test_model_target_builds_azure_ai_model_payload(dataset_file: Path):
    published, fake_openai, progress = _run_with_fakes(
        _make_model_result("gpt-4o"), dataset_file, judge="gpt-4o-mini",
    )

    data_source = fake_openai.evals.runs.created_with["data_source"]
    assert data_source["type"] == "azure_ai_target_completions"
    assert data_source["target"] == {"type": "azure_ai_model", "model": "gpt-4o"}
    template = data_source["input_messages"]["template"]
    assert template[0]["role"] == "user"
    assert template[0]["content"]["text"] == "{{item.input}}"

    # The judge stays independent from the model under test.
    criteria = fake_openai.evals.created_with["testing_criteria"]
    assert {c["evaluator_name"] for c in criteria} == {
        "builtin.coherence", "builtin.fluency",
    }
    assert all(
        c["initialization_parameters"]["deployment_name"] == "gpt-4o-mini"
        for c in criteria
    )
    item_schema = fake_openai.evals.created_with["data_source_config"]["item_schema"]
    assert {"input", "expected"} <= set(item_schema["properties"])

    assert published.target == {
        "kind": "model", "type": "azure_ai_model", "deployment": "gpt-4o",
    }
    assert published.judge_deployment == "gpt-4o-mini"
    assert any("model deployment 'gpt-4o'" in m for m in progress)
    assert any("judge deployment" in m and "gpt-4o-mini" in m for m in progress)
    assert not any("grades its own answers" in m for m in progress)


def test_agent_target_payload_is_unchanged(dataset_file: Path):
    published, fake_openai, _ = _run_with_fakes(_make_result(), dataset_file)

    data_source = fake_openai.evals.runs.created_with["data_source"]
    assert data_source["target"] == {
        "type": "azure_ai_agent", "name": "support-bot", "version": "1",
    }
    assert published.target["kind"] == "agent"
    assert published.judge_deployment == "gpt-4o-mini"


def test_model_target_notes_when_judge_equals_target(dataset_file: Path):
    _, _, progress = _run_with_fakes(
        _make_model_result("gpt-4o"), dataset_file, judge="gpt-4o",
    )
    assert any("grades its own answers" in m for m in progress)


def test_model_target_requires_deployment_name(dataset_file: Path):
    with pytest.raises(ValueError, match="needs a deployment name"):
        cloud_runner.run_on_foundry_cloud(
            _make_model_result(""),
            dataset_path=dataset_file,
            project_endpoint="https://x.example/api/projects/p",
        )


def test_model_target_requires_input_field(tmp_path: Path):
    dataset = tmp_path / "no_input.jsonl"
    dataset.write_text(
        json.dumps({"input": "hi"}) + "\n" + json.dumps({"question": "bye"}) + "\n",
        encoding="utf-8",
    )
    with mock.patch.dict("sys.modules", {"azure.ai.projects": None}):
        with pytest.raises(ValueError, match="dataset row 2 has no 'input' text"):
            cloud_runner.run_on_foundry_cloud(
                _make_model_result(),
                dataset_path=dataset,
                project_endpoint="https://x.example/api/projects/p",
            )


@pytest.mark.parametrize("status", ["failed", "canceled"])
def test_model_target_terminal_failure_includes_report_url(
    dataset_file: Path, status: str,
):
    with pytest.raises(RuntimeError) as excinfo:
        _run_with_fakes(_make_model_result(), dataset_file, statuses=[status])
    message = str(excinfo.value)
    assert f"status '{status}'" in message
    assert "model deployment gpt-4o" in message
    assert "https://ai.azure.com/foundry/runs/run-xyz" in message


def test_model_target_failure_without_report_url_shows_ids(dataset_file: Path):
    with mock.patch.object(cloud_runner, "_extract_report_url", return_value=None):
        with pytest.raises(RuntimeError) as excinfo:
            _run_with_fakes(_make_model_result(), dataset_file, statuses=["canceled"])
    message = str(excinfo.value)
    assert "status 'canceled'" in message
    assert "eval_id=eval-123" in message
    assert "run_id=run-xyz" in message


def test_model_target_completed_without_report_url_keeps_ids(dataset_file: Path):
    with mock.patch.object(cloud_runner, "_extract_report_url", return_value=None):
        published, _, _ = _run_with_fakes(_make_model_result(), dataset_file)
    assert published.report_url is None
    assert published.eval_id == "eval-123"
    assert published.run_id == "run-xyz"


def test_model_target_friendly_error_when_deployment_missing(dataset_file: Path):
    fake_openai = _FakeOpenAIClient(statuses=["completed"])

    def _fail(**_kwargs):
        raise Exception("DeploymentNotFound: the deployment does not exist")

    fake_openai.evals.runs.create = _fail
    with pytest.raises(RuntimeError, match="Model deployment 'gpt-4o' was not found"):
        _run_with_fakes(_make_model_result(), dataset_file, openai_client=fake_openai)
