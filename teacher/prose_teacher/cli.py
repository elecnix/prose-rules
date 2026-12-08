"""Command line: golden, calibrate, run, compare, report."""

import argparse
import json
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import golden, llm, rules
from .judge import Judge
from .pipeline import baseline, cascade, evaluate, original, passes_gate

RUNS = golden.CACHE / "runs"


def _ledger_out(ledger: llm.Ledger, out: Path) -> None:
    (out / "ledger.json").write_text(json.dumps(ledger.summary(), indent=1))


def cmd_golden(a) -> None:
    for ref in a.refs:
        c = golden.prepare(ref)
        print(f"{c.id}\t{len(c.draft)} chars\t{c.title}")


DEFAULT_WRITERS = "anthropic/claude-haiku-5.5,anthropic/claude-sonnet-5.5"
DEFAULT_GUARD = "deepseek/deepseek-v4.1-flash"


def cmd_rewrite(a) -> None:
    """Rewrite one pull request's description and print it; exit 1 when no writer passes the gate."""
    ledger = llm.Ledger(a.budget)
    case = golden.prepare(a.ref)
    guard = None if a.guard == "none" else Judge(ledger, a.guard, reasoning="low")
    r = cascade(case, ledger, None, a.writer.split(","), guard=guard, rounds=0, prefill=False, growth=a.growth, max_chars=a.max_chars, reasoning="medium", lint_rounds=a.lint_rounds)
    print(r["final"])
    ev = r["eval"]
    print(
        f"gate {'passed' if r['gate'] else 'FAILED'}: lint {len(ev['lint'])}, lost facts {len(ev['missing'])}, "
        f"invented names {len(ev['unverified'])}, readability {r.get('guard', 'unchecked')}, {ev['chars']}/{ev['cap']} characters; writers {' > '.join(r['attempts'])}; "
        f"${ledger.spent_usd:.3f}, {r['seconds']}s",
        file=sys.stderr,
    )
    sys.exit(0 if r["gate"] else 1)


def cmd_calibrate(a) -> None:
    """Judge each rule's bad and better examples; the bad one should fire that rule, the better one should not."""
    ledger = llm.Ledger(a.budget)
    judge = Judge(ledger, a.judge, reasoning=a.reasoning)
    jobs = [(r.id, kind, getattr(e, kind)) for r in judge.rules for e in r.examples for kind in ("bad", "better")]
    results = []
    with ThreadPoolExecutor(a.jobs) as pool:
        futures = {pool.submit(judge.check, text): (rid, kind, text) for rid, kind, text in jobs}
        for f in as_completed(futures):
            rid, kind, text = futures[f]
            fired = sorted({v["rule"] for v in f.result()})
            results.append({"rule": rid, "kind": kind, "text": text, "fired": fired, "hit": rid in fired})
    bad = [r for r in results if r["kind"] == "bad"]
    better = [r for r in results if r["kind"] == "better"]
    recall = sum(r["hit"] for r in bad) / len(bad)
    false_pos = sum(r["hit"] for r in better) / len(better)
    other_on_better = sum(len(r["fired"]) - r["hit"] for r in better) / len(better)
    per_rule = {}
    for r in results:
        p = per_rule.setdefault(r["rule"], {"bad_hit": 0, "bad": 0, "better_hit": 0, "better": 0})
        p[r["kind"]] += 1
        p[r["kind"] + "_hit"] += r["hit"]
    out = RUNS / f"calibrate-{a.judge.replace('/', '_')}-{a.reasoning}-{time.strftime('%Y%m%dT%H%M%S')}"
    out.mkdir(parents=True, exist_ok=True)
    summary = {"judge": a.judge, "reasoning": a.reasoning, "recall": round(recall, 3), "false_positive": round(false_pos, 3), "other_rules_per_better": round(other_on_better, 2), "ledger": ledger.summary()}
    (out / "results.json").write_text(json.dumps({"summary": summary, "per_rule": per_rule, "results": results}, indent=1))
    print(json.dumps(summary))
    weak = {k: v for k, v in per_rule.items() if v["bad_hit"] < v["bad"] or v["better_hit"]}
    for k, v in sorted(weak.items()):
        print(f"  {k}: bad {v['bad_hit']}/{v['bad']} fired, better {v['better_hit']}/{v['better']} fired")
    print(out)


def cmd_run(a) -> None:
    ledger = llm.Ledger(a.budget)
    judge = None if a.judge == "none" else Judge(ledger, a.judge, reasoning=a.judge_reasoning)
    guard = None if a.guard == "none" else Judge(ledger, a.guard, reasoning="low")
    cases = golden.load(a.cases)
    out = RUNS / a.name
    out.mkdir(parents=True, exist_ok=True)
    (out / "args.json").write_text(json.dumps(vars(a), indent=1, default=str))

    def one(case):
        if a.system == "teacher":
            return cascade(case, ledger, judge, a.writer.split(","), guard=guard, rounds=a.rounds, prefill=a.prefill, growth=a.growth, max_chars=a.max_chars, reasoning=a.reasoning, tools=not a.no_tools, lint_rounds=a.lint_rounds)
        if a.system == "baseline":
            return baseline(case, ledger, judge, a.writer, growth=a.growth, max_chars=a.max_chars, reasoning=a.reasoning)
        return original(case, judge, growth=a.growth, max_chars=a.max_chars)

    with ThreadPoolExecutor(a.jobs) as pool, open(out / "results.jsonl", "a") as sink:
        futures = {pool.submit(one, c): c for c in cases}
        for f in as_completed(futures):
            c = futures[f]
            try:
                r = f.result()
            except Exception as e:  # one failed case must not lose the others
                r = {"case": c.id, "system": a.system, "error": f"{type(e).__name__}: {e}"}
            sink.write(json.dumps(r) + "\n")
            sink.flush()
            ev = r.get("eval")
            line = r.get("error") or f"score {ev['score']} lint {len(ev['lint'])} rules {len(ev['rules'])} missing {len(ev['missing'])} unverified {len(ev['unverified'])} chars {ev['chars']}/{ev['cap']}"
            print(f"{c.id}\t{line}\t${ledger.spent_usd:.2f}", flush=True)
    _ledger_out(ledger, out)
    print(json.dumps(ledger.summary()))
    print(out)


def cmd_rescore(a) -> None:
    """Judge every final text of a run with one judge, so runs compare on the same footing."""
    ledger = llm.Ledger(a.budget)
    judge = Judge(ledger, a.judge, reasoning=a.judge_reasoning)
    cases = {c.id: c for c in golden.load()}
    src = _load(a.run)
    out = RUNS / f"{a.run}@{a.judge.split('/')[-1]}"
    out.mkdir(parents=True, exist_ok=True)

    def one(row):
        case = cases[row["case"]]
        return {**row, "eval": evaluate(case, row["text"], judge, row["eval"]["cap"])}

    with ThreadPoolExecutor(a.jobs) as pool:
        rows = list(pool.map(one, src.values()))
    (out / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    old = json.loads((RUNS / a.run / "ledger.json").read_text()) if (RUNS / a.run / "ledger.json").exists() else {}
    (out / "ledger.json").write_text(json.dumps(old, indent=1))
    print(out.name, f"judge ${ledger.spent_usd:.3f}")


def _load(run: str) -> dict:
    rows = [json.loads(line) for line in (RUNS / run / "results.jsonl").read_text().splitlines() if line.strip()]
    return {r["case"]: r for r in rows if "error" not in r}


def cmd_compare(a) -> None:
    """Pairwise readability: each case judged in both orders; a split verdict counts as a tie."""
    ledger = llm.Ledger(a.budget)
    judge = Judge(ledger, a.judge, reasoning=a.judge_reasoning)
    left, right = _load(a.left), _load(a.right)
    shared = sorted(set(left) & set(right))
    with ThreadPoolExecutor(a.jobs) as pool:
        verdicts = dict(zip(shared, pool.map(lambda k: judge.prefer(left[k]["text"], right[k]["text"]), shared)))
    wins, losses = sum(v > 0 for v in verdicts.values()), sum(v < 0 for v in verdicts.values())
    print(json.dumps({"left": a.left, "right": a.right, "left_wins": wins, "right_wins": losses, "ties": len(shared) - wins - losses, "per_case": verdicts, "usd": round(ledger.spent_usd, 3)}))


def cmd_sidebyside(a) -> None:
    """Write one HTML page that aligns each draft with its rewrite, sentence by sentence."""
    from . import sidebyside

    cases = {c.id: c for c in golden.load()}
    before = {}
    for run in a.originals:
        before.update(_load(run))
    pairs, spent, n = [], 0.0, 0
    for run in a.runs:
        rows = _load(run)
        ledger = RUNS / run / "ledger.json"
        if ledger.exists():
            spent += json.loads(ledger.read_text())["usd"]
            n += len(rows)
        group = "Held out" if "heldout" in run else "Tuned on"
        for cid in sorted(rows):
            r, c = rows[cid], cases[cid]
            pairs.append(sidebyside.Pair(
                case_id=cid, repo=c.repo, number=c.number, title=c.title, group=group,
                before=c.draft, after=r["text"],
                lint_before=len(before[cid]["eval"]["lint"]) if cid in before else -1,
                lint_after=len(r["eval"]["lint"]), writers=r.get("attempts") or [r.get("model", "")],
            ))
    out = Path(a.out).expanduser()
    out.write_text(sidebyside.page(pairs, a.handle, a.date, f"${spent / max(n, 1):.3f}"))
    print(out)


def cmd_report(a) -> None:
    print("| run | cases | gate passed | lint | rule findings | lost facts | invented names | over cap | chars vs draft | usd per case |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for run in a.runs:
        rows = _load(run)
        ledger = json.loads((RUNS / run / "ledger.json").read_text()) if (RUNS / run / "ledger.json").exists() else {"usd": 0}
        drafts = {c.id: len(c.draft) for c in golden.load()}
        n = len(rows) or 1
        tot = lambda k: sum(len(r["eval"][k]) for r in rows.values())
        over = sum(1 for r in rows.values() if r["eval"]["over"])
        growth = sum(r["eval"]["chars"] / drafts[r["case"]] for r in rows.values() if r["case"] in drafts) / n
        gate = sum(1 for r in rows.values() if passes_gate(r["eval"]) and r.get("guard", 0) >= 0)
        print(f"| {run} | {len(rows)} | {gate} | {tot('lint') / n:.1f} | {tot('rules') / n:.1f} | {tot('missing') / n:.1f} | {tot('unverified') / n:.1f} | {over} | {growth:.2f} | {ledger['usd'] / n:.3f} |")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="prose-teacher")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("golden", help="fetch pull requests as golden cases: owner/repo#N")
    g.add_argument("refs", nargs="+")
    g.set_defaults(fn=cmd_golden)

    w = sub.add_parser("rewrite", help="rewrite one pull request's description: owner/repo#N")
    w.add_argument("ref")
    w.add_argument("--writer", default=DEFAULT_WRITERS)
    w.add_argument("--lint-rounds", type=int, default=6)
    w.add_argument("--guard", default=DEFAULT_GUARD)
    w.add_argument("--growth", type=float, default=1.1)
    w.add_argument("--max-chars", type=int)
    w.add_argument("--budget", type=float, default=1)
    w.set_defaults(fn=cmd_rewrite)

    c = sub.add_parser("calibrate", help="test the judge on the examples in rules.yaml")
    c.add_argument("--judge", required=True)
    c.add_argument("--reasoning", default="low")
    c.add_argument("--jobs", type=int, default=16)
    c.add_argument("--budget", type=float, default=5)
    c.set_defaults(fn=cmd_calibrate)

    r = sub.add_parser("run", help="rewrite the golden cases with one system")
    r.add_argument("system", choices=["teacher", "baseline", "original"])
    r.add_argument("--name", required=True)
    r.add_argument("--writer", default="", help="a model id, or several separated by commas: each runs only when the one before fails the gate")
    r.add_argument("--judge", required=True, help="a model id, or none to run only the checks that need no model")
    r.add_argument("--reasoning", default="medium")
    r.add_argument("--judge-reasoning", default="low")
    r.add_argument("--guard", default="none", help="a model that compares the result with the draft; a text that reads worse goes to the next writer")
    r.add_argument("--rounds", type=int, default=4, help="rounds with the judge; ignored with --judge none")
    r.add_argument("--lint-rounds", type=int, default=3, help="rounds after the judged ones that repair only the gate")
    r.add_argument("--prefill", action="store_true")
    r.add_argument("--no-tools", action="store_true")
    r.add_argument("--growth", type=float, default=1.1, help="cap as a multiple of the draft's length")
    r.add_argument("--max-chars", type=int)
    r.add_argument("--cases", nargs="*")
    r.add_argument("--jobs", type=int, default=6)
    r.add_argument("--budget", type=float, default=10)
    r.set_defaults(fn=cmd_run)

    m = sub.add_parser("compare", help="pairwise readability between two runs")
    m.add_argument("left")
    m.add_argument("right")
    m.add_argument("--judge", required=True)
    m.add_argument("--judge-reasoning", default="low")
    m.add_argument("--jobs", type=int, default=8)
    m.add_argument("--budget", type=float, default=5)
    m.set_defaults(fn=cmd_compare)

    s = sub.add_parser("rescore", help="judge a run's final texts again with one judge")
    s.add_argument("run")
    s.add_argument("--judge", required=True)
    s.add_argument("--judge-reasoning", default="low")
    s.add_argument("--jobs", type=int, default=8)
    s.add_argument("--budget", type=float, default=3)
    s.set_defaults(fn=cmd_rescore)

    x = sub.add_parser("sidebyside", help="an HTML page with each draft beside its rewrite")
    x.add_argument("runs", nargs="+")
    x.add_argument("--originals", nargs="+", default=["original", "original-heldout"])
    x.add_argument("--out", required=True)
    x.add_argument("--handle", required=True, help="the agent handle that signs the page")
    x.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    x.set_defaults(fn=cmd_sidebyside)

    t = sub.add_parser("report", help="a Markdown table over runs")
    t.add_argument("runs", nargs="+")
    t.set_defaults(fn=cmd_report)

    a = p.parse_args(argv)
    try:
        a.fn(a)
    except llm.BudgetExceeded as e:
        print(f"stopped: {e}", file=sys.stderr)
        sys.exit(3)


if __name__ == "__main__":
    main()
