"""One model client, a spend ledger with a hard ceiling, and one call function.

On OpenRouter, every request asks for zero data retention and refuses providers
that train on prompts, because the drafts and the code can come from private
repositories. A local OpenAI-compatible server, such as Ollama, gets none of
those fields and needs no key.
"""

import os
import threading
import time
from dataclasses import dataclass, field

from openai import APIError, OpenAI

from . import auth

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


LOCAL_URL = "http://localhost:11434/v1"

_client: OpenAI | None = None
_base_url: str | None = os.environ.get("PROSE_TEACHER_BASE_URL") or None


def configure(base_url: str | None) -> None:
    """Point every later call at an OpenAI-compatible server instead of OpenRouter; None restores OpenRouter."""
    global _client, _base_url
    _base_url, _client = base_url, None


def is_local() -> bool:
    return _base_url is not None


def client() -> OpenAI:
    global _client
    if _client is None:
        if _base_url:
            _client = OpenAI(base_url=_base_url, api_key=os.environ.get("PROSE_TEACHER_API_KEY", "local"), timeout=900, max_retries=1)
        else:
            _client = OpenAI(base_url=BASE_URL, api_key=auth.api_key(), timeout=300, max_retries=3, default_headers={"X-Title": "prose-teacher", "HTTP-Referer": "https://github.com/elecnix/prose-rules"})
    return _client


def extra_body(reasoning: str | None) -> dict:
    extra: dict = {} if _base_url else {"provider": {"zdr": True, "data_collection": "deny"}, "usage": {"include": True}}
    if reasoning:
        # OpenRouter takes a reasoning object; a local server takes OpenAI's flat field.
        extra.update({"reasoning_effort": reasoning} if _base_url else {"reasoning": {"effort": reasoning}})
    return extra


def cached_system(model: str, text: str) -> dict:
    """A system message; Anthropic and Gemini models cache it when it is marked."""
    if not _base_url and model.startswith(("anthropic/", "~anthropic/", "google/gemini")):
        return {"role": "system", "content": [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]}
    return {"role": "system", "content": text}


def backoff(status: int | None, attempt: int) -> float:
    """Seconds to wait before the next try: a rate limit waits much longer than a transient error."""
    return 15.0 * (attempt + 1) if status == 429 else 2.0 * (attempt + 1)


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
    attempts: int = 5,
):
    ledger.guard()
    kwargs = {"model": model, "messages": messages, "max_tokens": max_tokens, "extra_body": extra_body(reasoning)}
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
            time.sleep(backoff(status, attempt))
    raise last  # type: ignore[misc]
