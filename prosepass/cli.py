"""Command line.

For everyone: rewrite, pr, lint, login, logout.
For measuring the system itself: golden, calibrate, run, rescore, compare, report, sidebyside.
"""

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import __version__, auth, facts, github, golden, lint, llm, rules
from openai import APIError

from .doc import Doc
from .htmldoc import HtmlDoc, looks_like_html
from .tools import WorkingTree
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


def _git_out(*args: str, cwd: Path) -> str | None:
    run = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=30)
    return run.stdout.strip() if run.returncode == 0 and run.stdout.strip() else None


def default_base(root: Path) -> str | None:
    """The branch a change is measured against: origin's default branch, else main or master."""
    head = _git_out("symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=root)
    candidates = ([head] if head else []) + ["origin/main", "origin/master", "main", "master"]
    current = _git_out("rev-parse", "--abbrev-ref", "HEAD", cwd=root)
    for ref in candidates:
        if ref != current and _git_out("rev-parse", "--verify", "--quiet", ref, cwd=root):
            return ref
    return None


def local_doc(path: str, *, repo: str | None, base: str | None, kind: str, title: str, no_code: bool) -> Doc:
    """A file, or standard input for "-", with the git checkout around it as the code it describes."""
    body = sys.stdin.read() if path == "-" else Path(path).read_text()
    code = None
    if not no_code:
        here = Path(repo) if repo else (Path.cwd() if path == "-" else Path(path).resolve().parent)
        root = _git_out("rev-parse", "--show-toplevel", cwd=here)
        if root:
            code = WorkingTree(root, base or default_base(Path(root)))
    name = "stdin" if path == "-" else Path(path).name
    if looks_like_html(path, body):
        return HtmlDoc.parse(body, id=name, kind=kind, title=title, repo=code)
    return Doc(id=name, title=title, body=body, kind=kind, repo=code)


def _models(a) -> tuple[list[str], str | None]:
    """The writers and the guard; a local server has no default model, so it needs --writer."""
    if a.local:
        llm.configure(a.local)
        if not a.writer:
            raise ValueError("--local needs --writer with a model the server has, such as --writer qwen3.5:9b")
        return a.writer.split(","), (None if a.guard in (None, "none") else a.guard)
    if llm.is_local() and not a.writer:
        raise ValueError("PROSEPASS_BASE_URL is set, so name a model the server has with --writer")
    auth.api_key()  # sign in before any work starts
    return (a.writer or DEFAULT_WRITERS).split(","), (None if a.guard == "none" else (a.guard or DEFAULT_GUARD))


def _run_one(d: Doc, a) -> dict:
    writers, guard_model = _models(a)
    ledger = llm.Ledger(a.budget)
    guard = Judge(ledger, guard_model, reasoning="low") if guard_model else None
    r = cascade(d, ledger, None, writers, guard=guard, rounds=0, prefill=False, growth=a.growth, max_chars=a.max_chars, reasoning="medium", lint_rounds=a.lint_rounds)
    ev = r["eval"]
    print(
        f"{'passed' if r['gate'] else 'FAILED'}: Vale {len(ev['lint'])}, lost facts {len(ev['missing'])}, "
        f"unverified names {len(ev['unverified'])}, self-references {len(ev.get('self_refs', []))}, "
        f"reads {'better' if r.get('guard') == 1 else 'as well' if r.get('guard') == 0 else 'worse' if r.get('guard') == -1 else 'unchecked'}, "
        f"{ev['chars']}/{ev['cap']} characters; {' then '.join(m.split('/')[-1] for m in r['attempts'])}; ${ledger.spent_usd:.3f}, {r['seconds']}s",
        file=sys.stderr,
    )
    return r


def cmd_rewrite(a) -> None:
    """Rewrite a local file, or standard input; print the result, or write it back with --in-place."""
    d = local_doc(a.file, repo=a.repo, base=a.base, kind=a.kind, title=a.title, no_code=a.no_code)
    if not d.draft.strip():
        sys.exit("nothing to rewrite: the text is empty")
    r = _run_one(d, a)
    target = a.output or (a.file if a.in_place and a.file != "-" else None)
    if target:
        if r["gate"]:
            Path(target).write_text(r["final"] if isinstance(d, HtmlDoc) else r["final"].rstrip() + "\n")
            print(f"wrote {target}", file=sys.stderr)
        else:
            print(f"did not write {target}, because the rewrite failed the checks", file=sys.stderr)
    else:
        print(r["final"])
    sys.exit(0 if r["gate"] else 1)


def cmd_pr(a) -> None:
    """Rewrite a pull request's description; with --apply, write it back to the pull request when it passes."""
    case = golden.fetch(a.ref)
    if not case.draft.strip():
        sys.exit("the pull request has no description to rewrite")
    r = _run_one(case, a)
    print(r["final"])
    if a.apply:
        if not r["gate"]:
            sys.exit("not applied: the rewrite failed the checks")
        github.api(f"repos/{case.repo}/pulls/{case.number}", method="PATCH", body={"body": r["final"]})
        print(f"applied to https://github.com/{case.repo}/pull/{case.number}", file=sys.stderr)
    sys.exit(0 if r["gate"] else 1)


def cmd_lint(a) -> None:
    """Vale with the bundled rules, plus the self-reference check. Free: no model is called."""
    text = sys.stdin.read() if a.file == "-" else Path(a.file).read_text()
    name = "stdin" if a.file == "-" else a.file
    page = HtmlDoc.parse(text, id=name) if looks_like_html(a.file, text) else None
    # A page is linted through its projection, as the rewrite gate sees it, and each finding maps back to the page.
    found = lint.lint(page.draft if page else text)
    for f in found:
        line, col = (page.locate(f.line, f.col) or (f.line, f.col)) if page else (f.line, f.col)
        print(f"{name}:{line}:{col}: {f.check}: {f.message}")
    refs = facts.self_references(page.draft if page else text)
    for phrase in refs:
        print(f"{name}: no-self-reference: \"{phrase}\" names the text instead of its subject")
    sys.exit(1 if found or refs else 0)


def cmd_login(a) -> None:
    auth.login(headless=a.headless)


def cmd_logout(a) -> None:
    print("removed the stored key" if auth.forget_key() else "no stored key", file=sys.stderr)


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
    p = argparse.ArgumentParser(prog="prosepass", description="Rewrite Markdown prose until Vale passes, the facts survive, and it reads better than the draft.")
    p.add_argument("--version", action="version", version=f"prosepass {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("golden", help="fetch pull requests as golden cases: owner/repo#N")
    g.add_argument("refs", nargs="+")
    g.set_defaults(fn=cmd_golden)

    def writing_options(x):
        x.add_argument("--writer", help=f"model ids, cheapest first; each runs only when the one before fails the checks (default {DEFAULT_WRITERS})")
        x.add_argument("--guard", help=f"model that compares the result with the draft, or none (default {DEFAULT_GUARD}; none with --local)")
        x.add_argument("--local", nargs="?", const=llm.LOCAL_URL, metavar="URL", help=f"use an OpenAI-compatible server instead of OpenRouter (default {llm.LOCAL_URL}, Ollama)")
        x.add_argument("--lint-rounds", type=int, default=6, help="repair rounds for each writer")
        x.add_argument("--growth", type=float, default=1.1, help="the result may be at most this many times the draft's length")
        x.add_argument("--max-chars", type=int, help="an absolute length cap")
        x.add_argument("--budget", type=float, default=1.0, help="stop when this many US dollars are spent")

    w = sub.add_parser("rewrite", help="rewrite a Markdown or HTML file, or standard input with -")
    w.add_argument("file", nargs="?", default="-")
    w.add_argument("--kind", default="document", help='what the text is, such as "pull request description", "README" or "ticket"')
    w.add_argument("--title", default="", help="a title the writer can read but does not rewrite")
    w.add_argument("--repo", help="the git checkout the text describes; by default, the one around the file")
    w.add_argument("--base", help="the ref a change is measured against; by default origin's default branch")
    w.add_argument("--no-code", action="store_true", help="give the writer no code to read")
    w.add_argument("-i", "--in-place", action="store_true", help="write the result back to the file when it passes")
    w.add_argument("-o", "--output", help="write the result to this file when it passes, and leave the input alone")
    writing_options(w)
    w.set_defaults(fn=cmd_rewrite)

    pr = sub.add_parser("pr", help="rewrite a pull request's description: owner/repo#N or its URL")
    pr.add_argument("ref")
    pr.add_argument("--apply", action="store_true", help="write the result to the pull request when it passes")
    writing_options(pr)
    pr.set_defaults(fn=cmd_pr)

    li = sub.add_parser("lint", help="check a file with the bundled Vale rules; no model, no cost")
    li.add_argument("file", nargs="?", default="-")
    li.set_defaults(fn=cmd_lint)

    lo = sub.add_parser("login", help="sign in to OpenRouter in the browser and store the key")
    lo.add_argument("--headless", action="store_true", help="paste a code instead of receiving it on a local port")
    lo.set_defaults(fn=cmd_login)

    out = sub.add_parser("logout", help="remove the stored OpenRouter key")
    out.set_defaults(fn=cmd_logout)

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
    x.add_argument("--handle", help="an avatar-maker handle to sign the page with; by default the page is unsigned")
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
    except APIError as e:
        print(f"prosepass: OpenRouter refused the request: {e}", file=sys.stderr)
        sys.exit(2)
    except (auth.NoKey, lint.LintError, ValueError) as e:
        print(f"prosepass: {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
