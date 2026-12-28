"""Tests for :func:`agentops.pipeline.runtime._model_config`.

The covered behavior:

* ``AZURE_OPENAI_ENDPOINT`` is preferred when explicitly set.
* When absent, the endpoint is auto-derived from
  ``AZURE_AI_FOUNDRY_PROJECT_ENDPOINT`` — the CONTRIBUTING-stated promise
  that ``agentops init`` already satisfies for the project endpoint.
* When neither is available the error mentions both missing variables and
  hints the ``execution: cloud`` escape hatch for the deployment-only case.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Iterator

import pytest

from agentops.core.evaluators import EvaluatorPreset
from agentops.pipeline import evaluator_model, runtime
from agentops.pipeline.runtime import _is_reasoning_model_deployment, _model_config
from agentops.utils import foundry_discovery


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for key in (
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_DEPLOYMENT",
        "AZURE_AI_MODEL_DEPLOYMENT_NAME",
        "AZURE_OPENAI_MODEL_NAME",
        "AZURE_AI_MODEL_NAME",
        "AZURE_AI_FOUNDRY_PROJECT_ENDPOINT",
        "AZURE_OPENAI_API_VERSION",
    ):
        monkeypatch.delenv(key, raising=False)
    evaluator_model.reset_cache()
    yield
    evaluator_model.reset_cache()


def test_explicit_openai_endpoint_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://explicit.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    monkeypatch.setenv(
        "AZURE_AI_FOUNDRY_PROJECT_ENDPOINT",
        "https://different.services.ai.azure.com/api/projects/p1",
    )

    cfg = _model_config()

    assert cfg["azure_endpoint"] == "https://explicit.openai.azure.com"
    assert cfg["azure_deployment"] == "gpt-4o-mini"


def test_endpoint_auto_derived_from_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "AZURE_AI_FOUNDRY_PROJECT_ENDPOINT",
        "https://ai-account-xyz.services.ai.azure.com/api/projects/proj-default",
    )
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")

    cfg = _model_config()

    assert cfg["azure_endpoint"] == "https://ai-account-xyz.services.ai.azure.com"
    assert cfg["azure_deployment"] == "gpt-4o-mini"


def test_missing_deployment_still_raises_with_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "AZURE_AI_FOUNDRY_PROJECT_ENDPOINT",
        "https://acct.services.ai.azure.com/api/projects/p1",
    )

    with pytest.raises(RuntimeError) as excinfo:
        _model_config()

    message = str(excinfo.value)
    assert "AZURE_OPENAI_DEPLOYMENT" in message
    assert "AZURE_OPENAI_ENDPOINT" not in message
    # The hint nudges the user toward the cloud-execution escape hatch.
    assert "execution: cloud" in message


def test_missing_both_lists_endpoint_and_deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(RuntimeError) as excinfo:
        _model_config()

    message = str(excinfo.value)
    assert "AZURE_OPENAI_ENDPOINT" in message
    assert "AZURE_OPENAI_DEPLOYMENT" in message


def test_default_api_version_pinned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://x.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")

    cfg = _model_config()

    assert cfg["api_version"] == "2025-04-01-preview"


def test_api_version_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://x.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    monkeypatch.setenv("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")

    cfg = _model_config()

    assert cfg["api_version"] == "2024-12-01-preview"


@pytest.mark.parametrize("deployment", ["gpt-5", "gpt-5.4-mini", "o1-preview", "o3-mini", "o4-mini"])
def test_reasoning_model_deployment_detection(deployment: str) -> None:
    assert _is_reasoning_model_deployment(deployment) is True


@pytest.mark.parametrize("deployment", ["gpt-4o-mini", "gpt-4.1", "my-chat-grader", ""])
def test_non_reasoning_model_deployment_detection(deployment: str) -> None:
    assert _is_reasoning_model_deployment(deployment) is False


def test_ai_assisted_evaluator_marks_reasoning_deployments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://x.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "gpt-5.4-mini")
    captured: dict[str, object] = {}

    class FakeCoherenceEvaluator:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(
        runtime.importlib,
        "import_module",
        lambda _name: SimpleNamespace(CoherenceEvaluator=FakeCoherenceEvaluator),
    )

    preset = EvaluatorPreset(
        name="coherence",
        class_name="CoherenceEvaluator",
        score_key="coherence",
        input_mapping={},
    )
    runtime.load_evaluator(preset)

    assert captured["model_config"]["azure_deployment"] == "gpt-5.4-mini"
    assert captured["is_reasoning_model"] is True


def test_ai_assisted_evaluator_marks_reasoning_model_name_when_deployment_is_generic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://x.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "chat")
    monkeypatch.setenv("AZURE_OPENAI_MODEL_NAME", "gpt-5-nano")
    captured: dict[str, object] = {}

    class FakeCoherenceEvaluator:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(
        runtime.importlib,
        "import_module",
        lambda _name: SimpleNamespace(CoherenceEvaluator=FakeCoherenceEvaluator),
    )

    preset = EvaluatorPreset(
        name="coherence",
        class_name="CoherenceEvaluator",
        score_key="coherence",
        input_mapping={},
    )
    runtime.load_evaluator(preset)

    assert captured["model_config"]["azure_deployment"] == "chat"
    assert captured["is_reasoning_model"] is True


def test_ai_assisted_evaluator_leaves_chat_deployments_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://x.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    captured: dict[str, object] = {}

    class FakeCoherenceEvaluator:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(
        runtime.importlib,
        "import_module",
        lambda _name: SimpleNamespace(CoherenceEvaluator=FakeCoherenceEvaluator),
    )

    preset = EvaluatorPreset(
        name="coherence",
        class_name="CoherenceEvaluator",
        score_key="coherence",
        input_mapping={},
    )
    runtime.load_evaluator(preset)

    assert captured["model_config"]["azure_deployment"] == "gpt-4o-mini"
    assert "is_reasoning_model" not in captured


# ---------------------------------------------------------------------------
# Evaluator model resolution from deployment metadata (#565)
# ---------------------------------------------------------------------------

_PROJECT = "https://acct.services.ai.azure.com/api/projects/p1"


def _install_fake_evaluator(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    calls: list[dict[str, object]] = []

    class FakeCoherenceEvaluator:
        def __init__(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr(
        runtime.importlib,
        "import_module",
        lambda _name: SimpleNamespace(CoherenceEvaluator=FakeCoherenceEvaluator),
    )
    return calls


def _install_fake_deployments(monkeypatch: pytest.MonkeyPatch, get) -> list[str]:
    requested: list[str] = []

    def _get(name: str):
        requested.append(name)
        return get(name)

    client = SimpleNamespace(deployments=SimpleNamespace(get=_get))
    monkeypatch.setattr(
        foundry_discovery, "_build_project_client", lambda _endpoint: (client, None)
    )
    return requested


def _coherence() -> EvaluatorPreset:
    return EvaluatorPreset(
        name="coherence",
        class_name="CoherenceEvaluator",
        score_key="coherence",
        input_mapping={},
    )


def _set_alias(monkeypatch: pytest.MonkeyPatch, deployment: str) -> None:
    monkeypatch.setenv("AZURE_AI_FOUNDRY_PROJECT_ENDPOINT", _PROJECT)
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", deployment)


@pytest.mark.parametrize(
    ("deployment", "model", "expected_reasoning"),
    [
        ("agentops-eval", "gpt-5-mini", True),
        ("agentops-eval", "gpt-4o", False),
        # A misleading alias prefix loses to the authoritative metadata.
        ("o1-legacy-alias", "gpt-4o", False),
    ],
)
def test_alias_resolved_from_deployment_metadata(
    monkeypatch: pytest.MonkeyPatch,
    deployment: str,
    model: str,
    expected_reasoning: bool,
) -> None:
    _set_alias(monkeypatch, deployment)
    calls = _install_fake_evaluator(monkeypatch)
    requested = _install_fake_deployments(
        monkeypatch, lambda _name: SimpleNamespace(name=deployment, model_name=model)
    )
    warnings: list[str] = []

    runtime.load_evaluator(_coherence(), warn=warnings.append)
    runtime.load_evaluator(_coherence(), warn=warnings.append)

    assert requested == [deployment]  # cached per process
    assert warnings == []
    for kwargs in calls:
        assert kwargs.get("is_reasoning_model", False) is expected_reasoning


def test_explicit_model_name_skips_metadata_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_alias(monkeypatch, "agentops-eval")
    monkeypatch.setenv("AZURE_OPENAI_MODEL_NAME", "gpt-5-mini")
    calls = _install_fake_evaluator(monkeypatch)

    def _no_lookup(_endpoint):
        raise AssertionError("metadata lookup must not run when the model is explicit")

    monkeypatch.setattr(foundry_discovery, "_build_project_client", _no_lookup)
    warnings: list[str] = []

    runtime.load_evaluator(_coherence(), warn=warnings.append)

    assert calls[0]["is_reasoning_model"] is True
    assert warnings == []


def _forbidden(_name: str):
    from azure.core.exceptions import HttpResponseError

    exc = HttpResponseError(message="Forbidden")
    exc.status_code = 403
    raise exc


def _auth_failed(_name: str):
    from azure.core.exceptions import ClientAuthenticationError

    raise ClientAuthenticationError(message="DefaultAzureCredential failed to retrieve a token")


def _not_found(_name: str):
    from azure.core.exceptions import ResourceNotFoundError

    raise ResourceNotFoundError(message="Deployment not found")


@pytest.mark.parametrize(
    ("get", "reason_fragment"),
    [
        (_forbidden, "Azure AI User"),
        (_auth_failed, "authentication"),
        (_not_found, "was not found"),
    ],
)
def test_lookup_failure_falls_back_to_prefix_with_one_warning(
    monkeypatch: pytest.MonkeyPatch, get, reason_fragment: str
) -> None:
    _set_alias(monkeypatch, "o3-mini-alias")
    calls = _install_fake_evaluator(monkeypatch)
    _install_fake_deployments(monkeypatch, get)
    warnings: list[str] = []

    runtime.load_evaluator(_coherence(), warn=warnings.append)
    runtime.load_evaluator(_coherence(), warn=warnings.append)

    assert all(kwargs["is_reasoning_model"] is True for kwargs in calls)
    assert len(warnings) == 1
    assert reason_fragment in warnings[0]
    assert "AZURE_OPENAI_MODEL_NAME" in warnings[0]
    assert "'o3-mini-alias'" in warnings[0]


def test_no_project_endpoint_falls_back_to_prefix_with_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://x.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "agentops-eval")
    calls = _install_fake_evaluator(monkeypatch)
    warnings: list[str] = []

    runtime.load_evaluator(_coherence(), warn=warnings.append)

    assert "is_reasoning_model" not in calls[0]
    assert len(warnings) == 1
    assert "no Foundry project endpoint" in warnings[0]


def test_max_tokens_error_is_an_evaluator_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "agentops-eval")

    def _reject(**_kwargs):
        raise RuntimeError(
            "Error code: 400 - Unsupported parameter: 'max_tokens' is not supported "
            "with this model. Use 'max_completion_tokens' instead."
        )

    evaluator = runtime.EvaluatorRuntime(preset=_coherence(), callable=_reject)

    with pytest.raises(runtime.EvaluatorConfigurationError) as excinfo:
        runtime.run_evaluator(evaluator, row={"input": "q"}, response="a", latency_seconds=0.1)

    message = str(excinfo.value)
    assert "Evaluator configuration error" in message
    assert "AZURE_OPENAI_MODEL_NAME" in message
    assert "'agentops-eval'" in message
    assert "not a quality regression" in message


def test_other_evaluator_errors_stay_row_metric_errors() -> None:
    def _boom(**_kwargs):
        raise RuntimeError("rate limited")

    evaluator = runtime.EvaluatorRuntime(preset=_coherence(), callable=_boom)

    metric = runtime.run_evaluator(evaluator, row={"input": "q"}, response="a", latency_seconds=0.1)

    assert metric.error == "rate limited"
    assert metric.value is None
