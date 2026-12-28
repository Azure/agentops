"""Resolve which model backs the evaluator deployment.

AI-assisted evaluators need to know whether the evaluator model is a
reasoning model (``gpt-5``, ``o1``, ``o3``, ``o4``) so the SDK sends
``max_completion_tokens`` instead of ``max_tokens``. A deployment name is an
alias and does not reliably describe the model behind it, so the model is
resolved in this order:

1. ``AZURE_OPENAI_MODEL_NAME`` (or ``AZURE_AI_MODEL_NAME``) when set. No
   metadata lookup happens in that case.
2. A read-only lookup of the deployment in the Foundry project.
3. The deployment name itself, as a heuristic, with one warning.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple

REASONING_MODEL_PREFIXES = ("gpt-5", "o1", "o3", "o4")

SOURCE_ENV = "env"
SOURCE_METADATA = "metadata"
SOURCE_DEPLOYMENT_NAME = "deployment-name"

DeploymentLookup = Callable[[Optional[str], Optional[str]], Tuple[Optional[str], Optional[str]]]


@dataclass(frozen=True)
class EvaluatorModelResolution:
    """Outcome of resolving the evaluator model for one deployment."""

    deployment: Optional[str]
    model: Optional[str]
    source: str
    warning: Optional[str] = None

    @property
    def is_reasoning_model(self) -> bool:
        return is_reasoning_model_name(self.model)


def is_reasoning_model_name(name: Optional[str]) -> bool:
    """Return whether a model or deployment name looks like a reasoning model."""
    if not name:
        return False
    normalized = name.strip().lower()
    return any(normalized.startswith(prefix) for prefix in REASONING_MODEL_PREFIXES)


def explicit_model_name() -> Optional[str]:
    value = os.getenv("AZURE_OPENAI_MODEL_NAME") or os.getenv("AZURE_AI_MODEL_NAME")
    return value.strip() if value and value.strip() else None


_cache_lock = threading.Lock()
_cache: Dict[Tuple[Optional[str], Optional[str]], EvaluatorModelResolution] = {}
_warned: set = set()


def reset_cache() -> None:
    """Clear the per-process resolution cache (test helper)."""
    with _cache_lock:
        _cache.clear()
        _warned.clear()


def consume_warning(resolution: EvaluatorModelResolution) -> Optional[str]:
    """Return the resolution warning the first time only, so it prints once."""
    if not resolution.warning:
        return None
    with _cache_lock:
        if resolution.warning in _warned:
            return None
        _warned.add(resolution.warning)
    return resolution.warning


def _default_lookup(
    project_endpoint: Optional[str], deployment: Optional[str]
) -> Tuple[Optional[str], Optional[str]]:
    from agentops.utils.foundry_discovery import lookup_deployment_model_name

    return lookup_deployment_model_name(project_endpoint, deployment)


def fallback_warning(deployment: Optional[str], reason: Optional[str]) -> str:
    because = f" ({reason})" if reason else ""
    return (
        f"Could not resolve the evaluator model behind deployment "
        f"{deployment!r}{because}. Using the deployment name as a heuristic "
        "to choose evaluator parameters. Set AZURE_OPENAI_MODEL_NAME to the "
        "model behind this deployment (for example AZURE_OPENAI_MODEL_NAME="
        "gpt-5-mini) to remove this guess."
    )


def resolve_evaluator_model(
    deployment: Optional[str],
    *,
    project_endpoint: Optional[str] = None,
    lookup: Optional[DeploymentLookup] = None,
) -> EvaluatorModelResolution:
    """Resolve the evaluator model. Never raises.

    The explicit environment override always wins. Metadata lookups are
    cached per process for each ``(project_endpoint, deployment)`` pair.
    """
    explicit = explicit_model_name()
    if explicit:
        return EvaluatorModelResolution(
            deployment=deployment, model=explicit, source=SOURCE_ENV
        )

    endpoint = project_endpoint or os.getenv("AZURE_AI_FOUNDRY_PROJECT_ENDPOINT")
    key = (endpoint, deployment)
    with _cache_lock:
        cached = _cache.get(key)
    if cached is not None:
        return cached

    resolver = lookup or _default_lookup
    try:
        model, reason = resolver(endpoint, deployment)
    except Exception as exc:  # noqa: BLE001 - lookup is best-effort
        model, reason = None, f"deployment lookup failed ({type(exc).__name__}: {exc})"

    if model:
        resolution = EvaluatorModelResolution(
            deployment=deployment, model=model, source=SOURCE_METADATA
        )
    else:
        resolution = EvaluatorModelResolution(
            deployment=deployment,
            model=deployment,
            source=SOURCE_DEPLOYMENT_NAME,
            warning=fallback_warning(deployment, reason),
        )
    with _cache_lock:
        _cache[key] = resolution
    return resolution


_TOKEN_PARAMS = ("max_tokens", "max_completion_tokens")


def is_token_parameter_error(exc: BaseException) -> bool:
    """Return whether an evaluator error is a token-limit parameter mismatch.

    Reasoning models reject ``max_tokens`` and ask for
    ``max_completion_tokens``. That error is an evaluator configuration
    problem, not a low quality score.
    """
    text = str(exc).lower()
    if not any(param in text for param in _TOKEN_PARAMS):
        return False
    return "unsupported parameter" in text or (
        "max_tokens" in text and "max_completion_tokens" in text
    )


def token_parameter_error_message(
    evaluator_name: str, deployment: Optional[str], exc: BaseException
) -> str:
    return (
        f"Evaluator configuration error in {evaluator_name!r}. The evaluator "
        f"model behind deployment {deployment!r} rejected the token-limit "
        "parameter AgentOps sent, which happens when AgentOps cannot tell "
        "whether the deployment hosts a reasoning model (gpt-5, o1, o3, o4). "
        "Set AZURE_OPENAI_MODEL_NAME to the model behind the deployment "
        "(for example AZURE_OPENAI_MODEL_NAME=gpt-5-mini) and re-run. This is "
        f"not a quality regression. Original error: {exc}"
    )
