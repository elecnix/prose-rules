"""One OpenRouter client, a spend ledger with a hard ceiling, and one call function.

Every request asks for zero data retention and refuses providers that train on
prompts, because the drafts and the code can come from private repositories.
"""

import os
import threading
import time
from dataclasses import dataclass, field

from openai import APIError, OpenAI

BASE_URL = "https://openrouter.ai/api/v1"


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Ledger:
    budget_usd: float
    spent_usd: float = 0.0
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    by_role: dict = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def guard(self) -> None:
        if self.spent_usd >= self.budget_usd:
            raise BudgetExceeded(f"spent ${self.spent_usd:.2f} of a ${self.budget_usd:.2f} budget")

    def add(self, role: str, cost: float, tin: int, tout: int) -> None:
        with self._lock:
            self.spent_usd += cost
            self.calls += 1
            self.tokens_in += tin
            self.tokens_out += tout
            r = self.by_role.setdefault(role, {"usd": 0.0, "calls": 0})
            r["usd"] += cost
            r["calls"] += 1

    def summary(self) -> dict:
        return {
            "usd": round(self.spent_usd, 4),
            "calls": self.calls,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "by_role": {k: {"usd": round(v["usd"], 4), "calls": v["calls"]} for k, v in self.by_role.items()},
        }


_client: OpenAI | None = None


def client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(base_url=BASE_URL, api_key=os.environ["OPENROUTER_API_KEY"], timeout=300, max_retries=3)
    return _client


def cached_system(model: str, text: str) -> dict:
    """A system message; Anthropic and Gemini models cache it when it is marked."""
    if model.startswith(("anthropic/", "~anthropic/", "google/gemini")):
        return {"role": "system", "content": [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]}
    return {"role": "system", "content": text}


def chat(
    ledger: Ledger,
    role: str,
    model: str,
    messages: list,
    *,
    tools: list | None = None,
    tool_choice=None,
    schema: dict | None = None,
    max_tokens: int = 8000,
    reasoning: str | None = None,
    attempts: int = 3,
):
    ledger.guard()
    extra = {"provider": {"zdr": True, "data_collection": "deny"}, "usage": {"include": True}}
    if reasoning:
        extra["reasoning"] = {"effort": reasoning}
    kwargs = {"model": model, "messages": messages, "max_tokens": max_tokens, "extra_body": extra}
    if tools:
        kwargs["tools"] = tools
        if tool_choice:
            kwargs["tool_choice"] = tool_choice
    if schema:
        kwargs["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "strict": True, "schema": schema}}
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = client().chat.completions.create(**kwargs)
            if not resp.choices:
                raise APIError(f"no choices: {getattr(resp, 'error', None)}", request=None, body=None)
            usage = resp.usage
            extra_usage = (usage.model_extra or {}) if usage else {}
            ledger.add(
                role,
                float(extra_usage.get("cost") or 0.0),
                getattr(usage, "prompt_tokens", 0) or 0,
                getattr(usage, "completion_tokens", 0) or 0,
            )
            return resp.choices[0].message
        except APIError as e:
            last = e
            status = getattr(e, "status_code", None)
            if status in (400, 401, 402, 403):
                raise
            time.sleep(2 * (attempt + 1))
    raise last  # type: ignore[misc]
