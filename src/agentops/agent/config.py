"""Pydantic configuration model for the watchdog agent."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class ResultsHistorySourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    path: str = ".agentops/results"
    lookback_runs: int = Field(10, ge=2)


class AzureMonitorSourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    app_insights_resource_id: Optional[str] = None
    log_analytics_workspace_id: Optional[str] = None


class FoundryControlSourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    project_endpoint: Optional[str] = None
    project_endpoint_env: str = "AZURE_AI_FOUNDRY_PROJECT_ENDPOINT"
    agent_ids: List[str] = Field(default_factory=list)


class AzureResourcesSourceConfig(BaseModel):
    """Read-only management-plane source for Azure resource posture audits.

    Requires ``Reader`` (or stronger) RBAC on the resource group.
    """

    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    subscription_id: Optional[str] = None
    subscription_id_env: str = "AZURE_SUBSCRIPTION_ID"
    resource_group: Optional[str] = None
    cognitive_services_account: Optional[str] = None


class SourcesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    results_history: ResultsHistorySourceConfig = Field(
        default_factory=ResultsHistorySourceConfig
    )
    azure_monitor: AzureMonitorSourceConfig = Field(
        default_factory=AzureMonitorSourceConfig
    )
    foundry_control: FoundryControlSourceConfig = Field(
        default_factory=FoundryControlSourceConfig
    )
    azure_resources: AzureResourcesSourceConfig = Field(
        default_factory=AzureResourcesSourceConfig
    )


class RegressionCheckConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metrics: List[str] = Field(
        default_factory=lambda: [
            "coherence",
            "fluency",
            "similarity",
            "f1_score",
            "groundedness",
            "tool_call_accuracy",
        ]
    )
    threshold_drop: float = Field(0.10, ge=0.0, le=1.0)
    min_runs: int = Field(3, ge=2)


class LatencyCheckConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    p95_threshold_seconds: float = Field(15.0, gt=0)
    # A p95 computed from a handful of requests is noise, not a signal:
    # two slow warm-up calls in a smoke test are enough to blow past the
    # threshold. Stay quiet until the window holds a usable sample.
    min_requests: int = Field(20, ge=1)


class ErrorsCheckConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rate_threshold: float = Field(0.05, ge=0.0, le=1.0)
    # Above `rate_threshold` the finding is a warning: something is worth
    # looking at. `critical` means "do not ship", so it needs a rate that
    # is unambiguously broken rather than merely twice the warning bar.
    critical_rate_threshold: float = Field(0.25, ge=0.0, le=1.0)
    # Same reasoning as LatencyCheckConfig.min_requests: 1 failure out of
    # 3 requests is a 33% "error rate" that means nothing.
    min_requests: int = Field(20, ge=1)


class SafetyCheckConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    severity_floor: str = "Medium"  # Low | Medium | High
    min_runtime_hits: int = Field(1, ge=1)
    runtime_critical_hits: int = Field(10, ge=1)


class PostureCheckConfig(BaseModel):
    """WAF-AI posture audit configuration.

    The MVP rule set targets the **Security** pillar of the
    Microsoft Well-Architected Framework for AI workloads.

    The check is enabled by default. If the Azure resources source cannot
    be discovered or read, it returns no findings and records an
    actionable source diagnostic instead of failing the whole Doctor run.
    """

    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    pillar: str = "security"
    exclude_rules: List[str] = Field(default_factory=list)


class OpexCheckConfig(BaseModel):
    """Operational-excellence (time-based) check configuration."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    stale_after_days: int = Field(14, ge=1)
    min_runs_for_flaky: int = Field(5, ge=3)
    flaky_cv_threshold: float = Field(0.30, gt=0.0, le=1.0)


class SpecConformanceCheckConfig(BaseModel):
    """Spec-conformance sub-check under Operational Excellence.

    The check inspects the workspace for spec-driven-development
    artifacts (spec-kit ``.specify/``, ``AGENTS.md``, Copilot
    instructions) and flags drift between the spec and the
    implementation.
    """

    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    detectors: List[str] = Field(
        default_factory=lambda: ["spec-kit", "agents-md"]
    )
    stale_after_days: int = Field(30, ge=1)
    skip: List[str] = Field(default_factory=list)


class OperationalExcellenceCheckConfig(BaseModel):
    """Container for Operational Excellence sub-checks."""

    model_config = ConfigDict(extra="forbid")
    spec_conformance: SpecConformanceCheckConfig = Field(
        default_factory=SpecConformanceCheckConfig
    )


class ChecksConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    regression: RegressionCheckConfig = Field(default_factory=RegressionCheckConfig)
    latency: LatencyCheckConfig = Field(default_factory=LatencyCheckConfig)
    errors: ErrorsCheckConfig = Field(default_factory=ErrorsCheckConfig)
    safety: SafetyCheckConfig = Field(default_factory=SafetyCheckConfig)
    posture: PostureCheckConfig = Field(default_factory=PostureCheckConfig)
    opex: OpexCheckConfig = Field(default_factory=OpexCheckConfig)
    operational_excellence: OperationalExcellenceCheckConfig = Field(
        default_factory=OperationalExcellenceCheckConfig
    )


class AgentConfig(BaseModel):
    """Root config for ``.agentops/agent.yaml``."""

    model_config = ConfigDict(extra="forbid")
    version: int = 1
    sources: SourcesConfig = Field(default_factory=SourcesConfig)
    checks: ChecksConfig = Field(default_factory=ChecksConfig)
    lookback_days: int = Field(7, ge=1)


def load_agent_config(path: Optional[Path]) -> AgentConfig:
    """Load an :class:`AgentConfig` from a YAML file (or return defaults)."""
    if path is None or not path.exists():
        return AgentConfig()

    from agentops.utils.yaml import load_yaml

    raw = load_yaml(path)
    return AgentConfig.model_validate(raw)
