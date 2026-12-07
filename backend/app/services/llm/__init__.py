"""Provider selection. ``get_provider()`` returns None when the offline (mock) mode is active."""
from __future__ import annotations

import os

from ...config import settings
from .base import JSONProvider, ProviderError

_provider: JSONProvider | None = None
_error: str | None = None


def get_provider() -> JSONProvider | None:
    global _provider, _error
    if settings.llm_provider != "anthropic":
        return None
    if _provider is None and _error is None:
        try:
            from .anthropic_provider import AnthropicProvider
            from .limits import LimitedProvider

            _provider = LimitedProvider(AnthropicProvider())
        except ProviderError as exc:
            _error = str(exc)
    return _provider


def provider_info() -> dict:
    """Safe to show in the UI: never includes keys."""
    if settings.llm_provider == "anthropic":
        get_provider()
        has_key = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
        return {
            "name": "anthropic", "model": settings.anthropic_model, "mode": "language-model",
            "ready": _provider is not None and _error is None,
            "note": _error or ("" if has_key else "No ANTHROPIC_API_KEY in the environment; the SDK will try other "
                                                  "credential sources."),
            "data_sent": "Paper text, supplementary text you upload, and dataset column names/summary statistics "
                         "are sent to the Anthropic API when you use features that call the model. Raw data rows "
                         "are not sent.",
            "limits": _limits(),
        }
    return {
        "name": "mock", "model": "offline-heuristics-v1", "mode": "offline", "ready": True,
        "note": "Offline mode: walkthroughs, guides and question assessments are produced by deterministic rules "
                "that quote the paper directly. No data leaves this machine.",
        "data_sent": "Nothing is sent to any external service.",
    }


def _limits() -> dict:
    from .limits import budget

    return budget.describe()


def provider_stamp(used_model: bool, fallback_reason: str | None = None) -> dict:
    info = provider_info()
    stamp = {"name": info["name"] if used_model else "mock",
             "model": info["model"] if used_model else "offline-heuristics-v1"}
    if fallback_reason:
        stamp["fallback_reason"] = fallback_reason
    return stamp


__all__ = ["get_provider", "provider_info", "provider_stamp", "ProviderError"]
