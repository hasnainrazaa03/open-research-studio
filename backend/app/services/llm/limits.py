"""Limits on language-model calls, so one person (or a script hammering an endpoint) cannot run up the bill.

Every call is counted against this installation (per minute and per day) and against the person making the request
(per minute; "person" is the signed-in session, the proxy's user, or the address). A call over a limit is not made:
the caller gets ProviderError, so the offline assistant answers instead and the page says why. Calls made in the
background (building a walkthrough after an upload) count toward the installation's limits only.
Limits come from ORS_LLM_MAX_PER_MINUTE, ORS_LLM_MAX_PER_PERSON_MINUTE and ORS_LLM_MAX_PER_DAY (0 = no limit).
"""
from __future__ import annotations

import threading

from ...access import current_client
from ...config import settings
from ...ratelimit import SlidingWindow
from .base import ProviderError


class ModelBudget:
    def __init__(self, per_minute: int, per_person_minute: int, per_day: int) -> None:
        self.minute = SlidingWindow(per_minute, 60)
        self.person = SlidingWindow(per_person_minute, 60)
        self.day = SlidingWindow(per_day, 86400)
        self._lock = threading.Lock()

    def take(self, who: str) -> None:
        """Count one call, or raise ProviderError (counting nothing) if a limit is used up."""
        with self._lock:
            checks = [(self.day, "all", f"{self.day.limit} calls a day for this installation"),
                      (self.minute, "all", f"{self.minute.limit} calls a minute for this installation")]
            if who:
                checks.append((self.person, who, f"{self.person.limit} calls a minute per person"))
            for window, key, label in checks:
                if wait := window.retry_after(key):
                    when = f"{wait} s" if wait < 120 else f"{round(wait / 60)} min" if wait < 7200 else f"{round(wait / 3600)} h"
                    raise ProviderError(f"limit reached: {label}; try again in {when}")
            for window, key, _label in checks:
                window.hit(key)

    def describe(self) -> dict:
        return {"per_minute": self.minute.limit, "per_person_minute": self.person.limit, "per_day": self.day.limit}


budget = ModelBudget(settings.llm_max_per_minute, settings.llm_max_per_person_minute, settings.llm_max_per_day)


class LimitedProvider:
    """Wraps a provider so that every call passes through the budget first."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.name, self.model = inner.name, inner.model

    def complete_json(self, **kwargs) -> dict:
        budget.take(current_client.get())
        return self._inner.complete_json(**kwargs)
