"""Score a text, run the teacher loop, run the one-call baseline."""

import time
from concurrent.futures import ThreadPoolExecutor

from . import facts, hints, lint, llm, rules
from .doc import Doc as Case, unverified_names
from .judge import Judge
from .writer import Writer, user_prompt

# Weights: a lost fact or an invented name costs more than a style fault,
# because a reader cannot recover either one.
W_MISSING, W_UNVERIFIED, W_OVER = 5, 3, 10


def evaluate(case: Case, text: str, judge: Judge | None, cap: int) -> dict:
    """Score a text. With no judge, only the checks that need no model run."""
    with ThreadPoolExecutor(2) as pool:
        f_lint = pool.submit(lint.lint, text)
        f_rules = pool.submit(judge.check, text) if judge else None
        found_lint, found_rules = f_lint.result(), (f_rules.result() if f_rules else [])
    missing = facts.missing(case.draft, text)
    unverified = unverified_names(case, text)
    over = max(0, len(text) - cap)
    self_refs = facts.self_references(text)
    score = len(self_refs) + len(found_lint) + len(found_rules) + W_MISSING * len(missing) + W_UNVERIFIED * len(unverified) + (W_OVER if over else 0)
    fired = {f.check.rsplit(".", 1)[-1] for f in found_lint}
    exact = {k: v for k, v in hints.section_hints(text).items() if k in fired}
    return {
        "score": score,
        "hints": exact,
        "lint": [{"line": f.line, "check": f.check, "message": f.message, "quote": f.quote(text)} for f in found_lint],
        "rules": found_rules,
        "missing": missing,
        "unverified": unverified,
        "self_refs": self_refs,
        "chars": len(text),
        "cap": cap,
        "over": over,
    }


def passes_gate(ev: dict) -> bool:
    """What must hold before a text ships: a clean linter, every fact kept, no invented name, and the cap."""
    return not ev["lint"] and not ev["missing"] and not ev["unverified"] and not ev["over"] and not ev.get("self_refs")


def better(a: dict, b: dict) -> bool:
    ga, gb = passes_gate(a["eval"]), passes_gate(b["eval"])
    if ga != gb:
        return ga
    return a["eval"]["score"] < b["eval"]["score"]


def counts(ev: dict) -> dict:
    return {k: (len(ev[k]) if isinstance(ev[k], list) else ev[k]) for k in ("score", "lint", "rules", "missing", "unverified", "chars", "over")}


def feedback(ev: dict) -> str:
    lines = ["Your last version has these faults. Fix them, keep everything else, and call submit again with the whole text."]
    exact = ev.get("hints", {})
    for f in ev["lint"]:
        if f["check"].rsplit(".", 1)[-1] in exact:
            continue
        lines.append(f'- linter {f["check"]}, line {f["line"]} "{f["quote"]}": {f["message"]}')
    for check, notes in exact.items():
        for note in notes:
            lines.append(f"- linter {check}: {note}")
    for v in ev["rules"]:
        lines.append(f'- rule {v["rule"]}: "{v["quote"]}". Fix: {v["fix"]}')
    if ev["missing"]:
        lines.append("- The draft has these and your version lost them; put each back: " + ", ".join(ev["missing"]))
    if ev.get("self_refs"):
        lines.append("- rule no-self-reference: say what the subject does, not what the text does. Rewrite: " + ", ".join(f'"{x}"' for x in ev["self_refs"]))
    if ev["unverified"]:
        lines.append("- The code does not contain these code spans; remove or correct them: " + ", ".join(ev["unverified"]))
    if ev["over"]:
        lines.append(f'- {ev["chars"]} characters, over the limit of {ev["cap"]}. Cut words that carry nothing; keep every fact.')
    return "\n".join(lines)


def cap_for(case: Case, growth: float, max_chars: int | None) -> int:
    cap = int(len(case.draft) * growth)
    return min(cap, max_chars) if max_chars else cap


def teach(case: Case, ledger: llm.Ledger, judge: Judge | None, model: str, *, rounds: int, prefill: bool, growth: float, max_chars: int | None, reasoning: str | None, tools: bool = True, lint_rounds: int = 3) -> dict:
    """Judged rounds first, then rounds that only repair the gate: the linter, the facts and the cap."""
    started = time.time()
    cap = cap_for(case, growth, max_chars)
    writer = Writer(ledger, model, case.code(), case.title, case.draft, cap, prefill=prefill, reasoning=reasoning, tools=tools, kind=getattr(case, "kind", "document"), format_note=getattr(case, "format_note", ""))
    judged = rounds if judge else 0
    text = writer.run()
    history, best, stall = [], None, 0
    for r in range(1, judged + lint_rounds + 1):
        use_judge = r <= judged
        ev = evaluate(case, text, judge if use_judge else None, cap)
        cand = {"round": r, "text": text, "eval": ev}
        history.append({"round": r, "judged": use_judge, "gate": passes_gate(ev), **counts(ev)})
        if best is None or better(cand, best):
            best, stall = cand, 0
        else:
            stall += 1
        if use_judge:
            if ev["score"] == 0 or (stall >= 2 and passes_gate(best["eval"])):
                break
            if r == judged and passes_gate(best["eval"]):
                break
        elif passes_gate(best["eval"]):
            break
        if r == judged + lint_rounds:
            break
        if r == judged and best["text"] is not text:
            # The repair rounds start from the best version, not from a later one that scored worse.
            text = writer.revise("Go back to this version and repair it.\n<version>\n" + best["text"] + "\n</version>\n\n" + feedback(best["eval"]))
            continue
        text = writer.revise(feedback(ev))
    return {
        "case": case.id,
        "system": "teacher",
        "model": model,
        "text": best["text"],
        "final": case.assemble(best["text"]),
        "eval": best["eval"],
        "gate": passes_gate(best["eval"]),
        "best_round": best["round"],
        "history": history,
        "tool_calls": writer.tool_calls,
        "seconds": round(time.time() - started, 1),
    }


BASELINE_SYSTEM = """Rewrite the {kind} the user gives you so that it follows the rules below and a reader who is new to the work understands it. Keep every fact, identifier, path, number, link and code block. Stay under {max_chars} characters. Reply with the Markdown description only, without the title.

{rules}"""


def baseline(case: Case, ledger: llm.Ledger, judge: Judge, model: str, *, growth: float, max_chars: int | None, reasoning: str | None) -> dict:
    started = time.time()
    cap = cap_for(case, growth, max_chars)
    system = BASELINE_SYSTEM.format(kind=getattr(case, "kind", "document"), max_chars=cap, rules=rules.full_text())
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


def cascade(case: Case, ledger: llm.Ledger, judge: Judge | None, models: list[str], guard: Judge | None = None, **kw) -> dict:
    """Try each writer in turn, cheapest first, and stop at the first text that passes the gate.

    With a guard, a text must also read at least as well as the draft, judged in both orders.
    """
    tried, best, seconds = [], None, 0.0
    for model in models:
        r = teach(case, ledger, judge, model, **kw)
        tried.append(model)
        seconds += r.get("seconds", 0.0)
        if r["gate"] and guard is not None:
            r["guard"] = guard.prefer(r["text"], case.draft)
            r["gate"] = r["guard"] >= 0
        if best is None or better_result(r, best):
            best = r
        if r["gate"]:
            break
    return {**best, "attempts": tried, "seconds": round(seconds, 1)}


def better_result(a: dict, b: dict) -> bool:
    if a["gate"] != b["gate"]:
        return a["gate"]
    return better(a, b)
