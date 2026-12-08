"""The judge: finds rule violations in a text, and compares two texts for a reader.

A finding counts only when its quote appears in the text, so a judge that
invents a sentence cannot inflate the count.
"""

import json
import re

from . import llm, rules

CHECK_SYSTEM = """You review prose about software against the rules below. Report each clear violation a careful editor would fix. For each one, copy the offending words from the text exactly (at most 25 words), give the rule id, and give a one-line fix.
Ignore text inside code spans, code blocks, link targets and quoted output. Report nothing for a rule the text keeps. Several findings may share a rule.
{precedence}

Rules:
{rules}"""

CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "violations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"rule": {"type": "string"}, "quote": {"type": "string"}, "fix": {"type": "string"}},
                "required": ["rule", "quote", "fix"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["violations"],
    "additionalProperties": False,
}

COMPARE_SYSTEM = """Two descriptions of the same pull request follow, A and B. Decide which one a reader who is new to the work understands faster and more completely. A text loses for a dropped fact, an invented claim, choppy fragments or padding, as much as for unclear sentences. Answer "tie" only when neither is better."""

COMPARE_SCHEMA = {
    "type": "object",
    "properties": {"winner": {"type": "string", "enum": ["A", "B", "tie"]}, "reason": {"type": "string"}},
    "required": ["winner", "reason"],
    "additionalProperties": False,
}

_STRIP = re.compile(r"[`*_\"'“”‘’]")


def _norm(s: str) -> str:
    return " ".join(_STRIP.sub("", s).split()).lower()


def keep_grounded(raw: list[dict], text: str, known: set[str]) -> list[dict]:
    hay = _norm(text)
    out = []
    for v in raw:
        rule, quote = str(v.get("rule", "")).strip(), str(v.get("quote", "")).strip()
        if rule in known and quote and _norm(quote) in hay:
            out.append({"rule": rule, "quote": quote, "fix": str(v.get("fix", "")).strip()})
    return out


def _json(message) -> dict:
    content = message.content or ""
    m = re.search(r"\{.*\}", content, re.S)
    return json.loads(m.group(0)) if m else {}


class Judge:
    def __init__(self, ledger: llm.Ledger, model: str, reasoning: str | None = "low"):
        self.ledger, self.model, self.reasoning = ledger, model, reasoning
        self.rules = rules.load()
        self.known = {r.id for r in self.rules}
        self.system = CHECK_SYSTEM.format(precedence=rules.precedence(), rules=rules.judge_brief(self.rules))

    def check(self, text: str) -> list[dict]:
        msg = llm.chat(
            self.ledger,
            "judge",
            self.model,
            [llm.cached_system(self.model, self.system), {"role": "user", "content": f"The text:\n<text>\n{text}\n</text>"}],
            schema=CHECK_SCHEMA,
            max_tokens=12000,
            reasoning=self.reasoning,
        )
        try:
            raw = _json(msg).get("violations", [])
        except json.JSONDecodeError:
            raw = []
        return keep_grounded(raw, text, self.known)

    def _prefer_once(self, a: str, b: str) -> str:
        msg = llm.chat(
            self.ledger,
            "compare",
            self.model,
            [
                {"role": "system", "content": COMPARE_SYSTEM},
                {"role": "user", "content": f"<A>\n{a}\n</A>\n\n<B>\n{b}\n</B>"},
            ],
            schema=COMPARE_SCHEMA,
            max_tokens=6000,
            reasoning=self.reasoning,
        )
        try:
            return _json(msg).get("winner", "tie")
        except json.JSONDecodeError:
            return "tie"

    def prefer(self, x: str, y: str) -> int:
        """+1 when x reads better, -1 when y does, 0 when the two orders disagree or tie."""
        first = self._prefer_once(x, y)
        second = self._prefer_once(y, x)
        if first == "A" and second == "B":
            return 1
        if first == "B" and second == "A":
            return -1
        return 0
