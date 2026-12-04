"""Anthropic (Claude) provider. Optional: enabled with ORS_LLM_PROVIDER=anthropic.

Credentials are resolved by the SDK from the server environment (ANTHROPIC_API_KEY, or an
`ant auth login` profile). They are never sent to the browser or written to run logs.
"""
from __future__ import annotations

import json

from ...config import settings
from .base import ProviderError


class AnthropicProvider:
    name = "anthropic"

    def __init__(self) -> None:
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - depends on optional extra
            raise ProviderError("The 'anthropic' package is not installed (uv sync --extra anthropic).") from exc
        self._anthropic = anthropic
        self.model = settings.anthropic_model
        self._client = anthropic.Anthropic(max_retries=2, timeout=300.0)

    def complete_json(self, *, system: str, user: str, schema: dict, max_tokens: int = 16000) -> dict:
        a = self._anthropic
        kwargs: dict = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"effort": settings.anthropic_effort,
                              "format": {"type": "json_schema", "schema": schema}},
        }
        use_fallbacks = settings.anthropic_fallbacks.lower() not in {"off", "false", "0", "none"}
        try:
            if use_fallbacks:
                # Server-side refusal fallback: on a policy decline the API retries on a fallback model.
                with self._client.beta.messages.stream(
                    **kwargs, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                ) as stream:
                    message = stream.get_final_message()
            else:
                with self._client.messages.stream(**kwargs) as stream:
                    message = stream.get_final_message()
        except a.AuthenticationError as exc:
            raise ProviderError("The Anthropic API key was rejected. Check ANTHROPIC_API_KEY.") from exc
        except a.PermissionDeniedError as exc:
            raise ProviderError("The Anthropic API key lacks permission for this model.") from exc
        except a.NotFoundError as exc:
            raise ProviderError(f"Model '{self.model}' was not found. Check ORS_ANTHROPIC_MODEL.") from exc
        except a.RateLimitError as exc:
            raise ProviderError("The Anthropic API rate limit was reached. Try again shortly.") from exc
        except a.BadRequestError as exc:
            raise ProviderError(f"The Anthropic API rejected the request: {exc.message}") from exc
        except a.APIStatusError as exc:
            raise ProviderError(f"The Anthropic API returned an error ({exc.status_code}).") from exc
        except a.APIConnectionError as exc:
            raise ProviderError("Could not reach the Anthropic API (network error).") from exc

        if message.stop_reason == "refusal":
            raise ProviderError("The model declined this request.")
        if message.stop_reason == "max_tokens":
            raise ProviderError("The model response was cut off (max_tokens).")
        text = next((b.text for b in message.content if getattr(b, "type", "") == "text"), "")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderError("The model returned invalid JSON.") from exc
