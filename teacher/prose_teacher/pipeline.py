"""Score a text, run the teacher loop, run the one-call baseline."""

import time
from concurrent.futures import ThreadPoolExecutor

from . import facts, lint, llm, rules
from .golden import Case
from .judge import Judge
from .writer import Writer, user_prompt

# Weights: a lost fact or an invented name costs more than a style fault,
# because a reader cannot recover either one.
W_MISSING, W_UNVERIFIED, W_OVER = 5, 3, 10


def evaluate(case: Case, text: str, judge: Judge, cap: int) -> dict:
    with ThreadPoolExecutor(2) as pool:
        f_lint = pool.submit(lint.lint, text)
        f_rules = pool.submit(judge.check, text)
        found_lint, found_rules = f_lint.result(), f_rules.result()
    repo = case.code()
    missing = facts.missing(case.draft, text)
    unverified = [n for n in facts.new_names(case.draft, text) if not repo.contains(n)]
    over = max(0, len(text) - cap)
    score = len(found_lint) + len(found_rules) + W_MISSING * len(missing) + W_UNVERIFIED * len(unverified) + (W_OVER if over else 0)
    return {
        "score": score,
        "lint": [{"line": f.line, "check": f.check, "message": f.message, "quote": f.quote(text)} for f in found_lint],
        "rules": found_rules,
        "missing": missing,
        "unverified": unverified,
        "chars": len(text),
        "cap": cap,
        "over": over,
    }


def counts(ev: dict) -> dict:
    return {k: (len(ev[k]) if isinstance(ev[k], list) else ev[k]) for k in ("score", "lint", "rules", "missing", "unverified", "chars", "over")}


def feedback(ev: dict) -> str:
    lines = ["Your last version has these faults. Fix them, keep everything else, and call submit again with the whole description."]
    for f in ev["lint"]:
        lines.append(f'- linter {f["check"]}, line {f["line"]} "{f["quote"]}": {f["message"]}')
    for v in ev["rules"]:
        lines.append(f'- rule {v["rule"]}: "{v["quote"]}". Fix: {v["fix"]}')
    if ev["missing"]:
        lines.append("- The draft has these and your version lost them; put each back: " + ", ".join(ev["missing"]))
    if ev["unverified"]:
        lines.append("- The code does not contain these code spans; remove or correct them: " + ", ".join(ev["unverified"]))
    if ev["over"]:
        lines.append(f'- {ev["chars"]} characters, over the limit of {ev["cap"]}. Cut words that carry nothing; keep every fact.')
    return "\n".join(lines)


def cap_for(case: Case, growth: float, max_chars: int | None) -> int:
    cap = int(len(case.draft) * growth)
    return min(cap, max_chars) if max_chars else cap


def teach(case: Case, ledger: llm.Ledger, judge: Judge, model: str, *, rounds: int, prefill: bool, growth: float, max_chars: int | None, reasoning: str | None, tools: bool = True) -> dict:
    started = time.time()
    cap = cap_for(case, growth, max_chars)
    writer = Writer(ledger, model, case.code(), case.title, case.draft, cap, prefill=prefill, reasoning=reasoning, tools=tools)
    text = writer.run()
    history, best, stall = [], None, 0
    for r in range(1, rounds + 1):
        ev = evaluate(case, text, judge, cap)
        history.append({"round": r, **counts(ev)})
        if best is None or ev["score"] < best["eval"]["score"]:
            best, stall = {"round": r, "text": text, "eval": ev}, 0
        else:
            stall += 1
        if ev["score"] == 0 or stall >= 2 or r == rounds:
            break
        text = writer.revise(feedback(ev))
    return {
        "case": case.id,
        "system": "teacher",
        "model": model,
        "text": best["text"],
        "final": case.assemble(best["text"]),
        "eval": best["eval"],
        "best_round": best["round"],
        "history": history,
        "tool_calls": writer.tool_calls,
        "seconds": round(time.time() - started, 1),
    }


BASELINE_SYSTEM = """Rewrite the pull request description the user gives you so that it follows the rules below and a reader who is new to the work understands it. Keep every fact, identifier, path, number, link and code block. Stay under {max_chars} characters. Reply with the Markdown description only, without the title.

{rules}"""


def baseline(case: Case, ledger: llm.Ledger, judge: Judge, model: str, *, growth: float, max_chars: int | None, reasoning: str | None) -> dict:
    started = time.time()
    cap = cap_for(case, growth, max_chars)
    system = BASELINE_SYSTEM.format(max_chars=cap, rules=rules.full_text())
    msg = llm.chat(
        ledger,
        "baseline",
        model,
        [llm.cached_system(model, system), {"role": "user", "content": user_prompt(case.title, case.draft, case.code(), True)}],
        max_tokens=16000,
        reasoning=reasoning,
    )
    text = (msg.content or "").strip()
    if text.startswith("```"):
        text = text.strip("`").split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    ev = evaluate(case, text, judge, cap)
    return {"case": case.id, "system": "baseline", "model": model, "text": text, "final": case.assemble(text), "eval": ev, "seconds": round(time.time() - started, 1)}


def original(case: Case, judge: Judge, *, growth: float, max_chars: int | None) -> dict:
    cap = cap_for(case, growth, max_chars)
    return {"case": case.id, "system": "original", "model": "", "text": case.draft, "final": case.body, "eval": evaluate(case, case.draft, judge, cap), "seconds": 0}
