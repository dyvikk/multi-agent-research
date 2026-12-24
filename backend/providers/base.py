from typing import Protocol, Type, TypeVar

from pydantic import BaseModel

from backend.schemas import Budget

T = TypeVar("T", bound=BaseModel)


class QuotaExceeded(Exception):
    """Provider rate/quota limit (or configured daily cap) hit. The run should pause, not fail."""


class ProviderUnavailable(Exception):
    """Provider temporarily unavailable. Preserve progress and allow an explicit resume."""


class BudgetExceeded(Exception):
    """Per-session call budget hit. The run pauses with progress preserved."""


class LLM(Protocol):
    def generate_text(self, prompt: str, system: str | None = None) -> str: ...
    def generate_json(self, prompt: str, schema: Type[T], system: str | None = None) -> T: ...


class BudgetedLLM:
    """Enforces the cumulative per-session cap and an optional daily cap, and logs every attempt
    to the SQLite usage ledger. Counts attempts, not successes."""

    def __init__(self, inner: LLM, budget: Budget, store=None, session_id: str = "", daily_cap: int = 0):
        self.inner, self.budget, self.store = inner, budget, store
        self.session_id, self.daily_cap, self.step = session_id, daily_cap, ""
        # Providers with internal retries can report every underlying request through this hook.
        # Simpler providers are counted once per public generate_* call, as before.
        self._provider_counts_calls = callable(getattr(inner, "set_call_hook", None))
        if self._provider_counts_calls:
            inner.set_call_hook(self._tick)

    def _tick(self) -> None:
        if self.budget.llm_calls_used >= self.budget.max_llm_calls:
            raise BudgetExceeded(f"LLM call budget reached ({self.budget.llm_calls_used}/"
                                 f"{self.budget.max_llm_calls}); resume with extra calls to continue")
        if self.store and self.daily_cap and self.store.usage_today("llm") >= self.daily_cap:
            raise QuotaExceeded(f"daily LLM call cap reached ({self.daily_cap})")
        self.budget.llm_calls_used += 1
        if self.store:
            self.store.log_usage(self.session_id, "gemini", "llm", self.step)

    def generate_text(self, prompt, system=None):
        if not self._provider_counts_calls:
            self._tick()
        return self.inner.generate_text(prompt, system)

    def generate_json(self, prompt, schema, system=None):
        if not self._provider_counts_calls:
            self._tick()
        return self.inner.generate_json(prompt, schema, system)
