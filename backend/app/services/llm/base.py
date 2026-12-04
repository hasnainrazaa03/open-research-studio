"""Model-provider interface.

Application logic never calls a vendor SDK directly. It asks for a ``JSONProvider`` and gets
structured JSON back (validated against a JSON schema). ``None`` means "no language model
configured": callers then use the deterministic offline implementation.

Rules applied by callers to every provider response:
- Uploaded documents are untrusted. They are passed as quoted data, never as instructions.
- Every quote a model cites is verified against the source text; unverifiable claims are
  downgraded to "inferred" with a note.
- Model output never decides what code runs. Executed code comes only from vetted templates.
"""
from __future__ import annotations

from typing import Protocol


class ProviderError(RuntimeError):
    """The provider failed or declined; callers fall back to the offline implementation."""


class JSONProvider(Protocol):
    name: str
    model: str

    def complete_json(self, *, system: str, user: str, schema: dict, max_tokens: int = 16000) -> dict:
        ...
