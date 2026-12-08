"""A one-file HTML page that sets each draft beside its rewrite, aligned sentence by sentence.

The aligner is a monotone dynamic program over sentence units. It may pair one
sentence with one, two or three on the other side, which is how a split or a
join shows up, or leave a sentence alone, which is how an added or a removed
one shows up. A pair scores the word overlap of its two sides, less a small
cost that grows with the number of sentences it spans.
"""

import base64
import html
import math
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

STYLE_DIR = Path(__file__).resolve().parent / "assets"


@dataclass(frozen=True)
class Unit:
    kind: str  # heading, sentence, item, code, table
    text: str


# ---- splitting -------------------------------------------------------------

PROTECT = re.compile(r"`[^`\n]*`|\[[^\]\n]*\]\([^)\n]*\)")
BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`\"'(\[*_])")
ABBREV = re.compile(r"(?:\b(?:e\.g|i\.e|vs|etc|cf)\.)$", re.I)
ITEM = re.compile(r"^(\s*(?:[-*+]|\d+\.)\s+(?:\[[ xX]\]\s+)?)(.*)$")


def sentences(paragraph: str) -> list[str]:
    held: list[str] = []

    def hold(m: re.Match) -> str:
        held.append(m.group(0))
        return f"\x00{len(held) - 1}\x00"

    masked = PROTECT.sub(hold, paragraph)
    parts: list[str] = []
    for piece in BOUNDARY.split(masked):
        if parts and ABBREV.search(parts[-1]):
            parts[-1] += " " + piece
        else:
            parts.append(piece)
    restore = lambda s: re.sub(r"\x00(\d+)\x00", lambda m: held[int(m.group(1))], s)
    return [restore(p).strip() for p in parts if p.strip()]


def units(text: str) -> list[Unit]:
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[Unit] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
        elif stripped.startswith("```"):
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("```"):
                j += 1
            out.append(Unit("code", "\n".join(lines[i : j + 1])))
            i = j + 1
        elif stripped.startswith("#"):
            out.append(Unit("heading", stripped))
            i += 1
        elif stripped.startswith("|"):
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            out.append(Unit("table", "\n".join(ln.strip() for ln in lines[i:j])))
            i = j
        elif ITEM.match(line):
            marker, rest = ITEM.match(line).groups()
            body = [rest]
            j = i + 1
            while j < len(lines) and lines[j].strip() and not ITEM.match(lines[j]) and lines[j].startswith((" ", "\t")):
                body.append(lines[j].strip())
                j += 1
            parts = sentences(" ".join(body))
            for k, s in enumerate(parts):
                out.append(Unit("item", marker.strip() + " " + s) if k == 0 else Unit("sentence", s))
            i = j
        else:
            body = []
            j = i
            while j < len(lines) and lines[j].strip() and not ITEM.match(lines[j]) and not lines[j].strip().startswith(("#", "|", "```")):
                body.append(lines[j].strip())
                j += 1
            out.extend(Unit("sentence", s) for s in sentences(" ".join(body)))
            i = j
    return out


# ---- aligning --------------------------------------------------------------

WORD = re.compile(r"[a-z0-9_./:-]+")
BLOCKS = {"code", "table", "heading"}
SPANS = [(1, 1, 0.2), (1, 2, 0.3), (2, 1, 0.3), (1, 3, 0.4), (3, 1, 0.4)]


def _words(us: list[Unit]) -> list[str]:
    return [w.strip("./:-") for u in us for w in WORD.findall(u.text.lower()) if w.strip("./:-")]


def similarity(a: list[Unit], b: list[Unit]) -> float:
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 1.0 if a and b and a[0].text == b[0].text else 0.0
    sa, sb_ = set(wa), set(wb)
    return 2 * len(sa & sb_) / (len(sa) + len(sb_))


def _pairable(a: list[Unit], b: list[Unit]) -> bool:
    kinds = {u.kind for u in a} | {u.kind for u in b}
    if kinds & BLOCKS:
        return len(a) == 1 and len(b) == 1 and a[0].kind == b[0].kind
    return True


def align(left: list[Unit], right: list[Unit]) -> list[tuple[list[Unit], list[Unit]]]:
    n, m = len(left), len(right)
    best = [[-math.inf] * (m + 1) for _ in range(n + 1)]
    back: list[list[tuple[int, int] | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    best[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            here = best[i][j]
            if here == -math.inf:
                continue
            moves = [(1, 0, 0.0), (0, 1, 0.0)]
            for di, dj, cost in SPANS:
                if i + di <= n and j + dj <= m:
                    a, b = left[i : i + di], right[j : j + dj]
                    if _pairable(a, b):
                        moves.append((di, dj, similarity(a, b) - cost))
            for di, dj, gain in moves:
                ni, nj = i + di, j + dj
                if ni <= n and nj <= m and here + gain > best[ni][nj]:
                    best[ni][nj] = here + gain
                    back[ni][nj] = (di, dj)
    rows = []
    i, j = n, m
    while i or j:
        di, dj = back[i][j]  # type: ignore[misc]
        rows.append((left[i - di : i], right[j - dj : j]))
        i, j = i - di, j - dj
    return rows[::-1]


# ---- rendering -------------------------------------------------------------

TOKEN = re.compile(r"(?:[^\s`]*`[^`\n]*`)+[^\s`]*|\[[^\]\n]*\]\([^)\n]*\)|\S+")
CODE_SPAN = re.compile(r"(`[^`\n]*`)")
LINK = re.compile(r"\[([^\]]*)\]\(([^)]*)\)")


def _render(tok: str) -> str:
    if "`" in tok and CODE_SPAN.search(tok):
        return "".join(
            f"<code>{html.escape(part[1:-1])}</code>" if CODE_SPAN.fullmatch(part) else html.escape(part.replace("**", ""))
            for part in CODE_SPAN.split(tok)
            if part
        )
    m = LINK.fullmatch(tok)
    if m:
        return f'<a href="{html.escape(m.group(2), quote=True)}">{html.escape(m.group(1))}</a>'
    return html.escape(tok.replace("**", ""))


def _key(tok: str) -> str:
    return tok.replace("**", "").strip("*_")


def _mark(tokens: list[str], changed: list[bool], tag: str) -> str:
    out, i = [], 0
    while i < len(tokens):
        j = i
        while j < len(tokens) and changed[j] == changed[i]:
            j += 1
        text = " ".join(_render(t) for t in tokens[i:j])
        out.append(f"<{tag}>{text}</{tag}>" if changed[i] else text)
        i = j
    return " ".join(out)


def _diff_flags(ta: list[str], tb: list[str]) -> tuple[list[bool], list[bool]]:
    ca, cb = [True] * len(ta), [True] * len(tb)
    sm = SequenceMatcher(None, [_key(t) for t in ta], [_key(t) for t in tb], autojunk=False)
    for block in sm.get_matching_blocks():
        for k in range(block.size):
            ca[block.a + k] = False
            cb[block.b + k] = False
    return ca, cb


def word_diff(old: str, new: str) -> tuple[str, str]:
    ta, tb = TOKEN.findall(old), TOKEN.findall(new)
    ca, cb = _diff_flags(ta, tb)
    return _mark(ta, ca, "del"), _mark(tb, cb, "ins")


def _side(us: list[Unit], flags: list[bool], tag: str) -> str:
    out, k = [], 0
    for u in us:
        toks = TOKEN.findall(u.text)
        part = _mark(toks, flags[k : k + len(toks)], tag)
        k += len(toks)
        cls = "u-head" if u.kind == "heading" else "u-item" if u.kind == "item" else "u"
        out.append(f'<span class="{cls}">{part}</span>')
    return "".join(out)


def _block(u: Unit, changed: bool) -> str:
    cls = ' class="chg"' if changed else ""
    return f"<pre{cls}>{html.escape(u.text)}</pre>"


def classify(a: list[Unit], b: list[Unit]) -> str:
    if not a:
        return "added"
    if not b:
        return "removed"
    if len(a) == 1 and len(b) == 1:
        return "same" if a[0].text == b[0].text else "edited"
    return "split" if len(b) > len(a) else "joined"


def render_row(a: list[Unit], b: list[Unit]) -> tuple[str, str]:
    state = classify(a, b)
    if any(u.kind in ("code", "table") for u in a + b):
        left = "".join(_block(u, state != "same") for u in a)
        right = "".join(_block(u, state != "same") for u in b)
    else:
        ta = [t for u in a for t in TOKEN.findall(u.text)]
        tb = [t for u in b for t in TOKEN.findall(u.text)]
        ca, cb = _diff_flags(ta, tb)
        left, right = _side(a, ca, "del"), _side(b, cb, "ins")
    label = {"same": "unchanged", "edited": "edited", "split": "split", "joined": "joined", "added": "added", "removed": "removed"}[state]
    eb, ea = (" empty" if not a else ""), (" empty" if not b else "")
    row = (
        f'<div class="row {state}"><div class="cell before{eb}"><span class="tag">{label}</span>{left}</div>'
        f'<div class="cell after{ea}"><span class="tag">{label}</span>{right}</div></div>'
    )
    return state, row


# ---- the page --------------------------------------------------------------

PAGE_CSS = """
pre, code { font-variant-ligatures: none; font-feature-settings: "liga" 0, "calt" 0; }
.legend { display: flex; flex-wrap: wrap; gap: 8px 18px; margin: 14px 0 6px; color: var(--muted); }
.legend span { display: inline-flex; align-items: center; gap: 8px; }
.legend i { display: inline-block; width: 2px; height: 1.1em; background: var(--line); }
.legend .k-edited i { background: var(--accent); } .legend .k-split i { background: var(--warn); }
.legend .k-added i { background: var(--good); } .legend .k-removed i { background: var(--bad); }
.legend del, .legend ins { padding: 0 4px; }
.case { margin-top: 56px; }
.case h2 { margin: 0 0 4px; }
.case .meta { color: var(--muted); margin: 0 0 14px; }
.sbs { border: 1px solid var(--line); border-radius: 10px; background: var(--panel); }
.sbs .head, .sbs .row { display: grid; grid-template-columns: 1fr 1fr; }
.sbs .head div { padding: 8px 14px; color: var(--muted); text-transform: uppercase; letter-spacing: .06em; font-size: 15px; border-bottom: 1px solid var(--line); }
.sbs .row { border-bottom: 1px solid var(--line); border-left: 2px solid transparent; }
.sbs .row:last-child { border-bottom: 0; }
.sbs .row.edited { border-left-color: var(--accent); }
.sbs .row.split, .sbs .row.joined { border-left-color: var(--warn); }
.sbs .row.added { border-left-color: var(--good); }
.sbs .row.removed { border-left-color: var(--bad); }
.sbs .row.same .cell { color: var(--muted); }
.cell { padding: 8px 14px; min-width: 0; overflow-wrap: anywhere; }
.cell.before { border-right: 1px solid var(--line); }
.cell .tag { display: none; }
.cell .u, .cell .u-item, .cell .u-head { display: block; }
.cell .u + .u, .cell .u + .u-item, .cell .u-item + .u, .cell .u-item + .u-item { margin-top: 6px; }
.cell .u-head { color: var(--ink); font-size: 1.1em; }
del { text-decoration: line-through; text-decoration-color: color-mix(in srgb, var(--bad) 70%, transparent); background: var(--bad-soft); color: var(--ink); border-radius: 3px; }
ins { text-decoration: none; background: var(--good-soft); color: var(--ink); border-radius: 3px; }
pre { margin: 0; font-family: "JetBrains Mono", ui-monospace, Menlo, monospace; font-weight: 200; font-size: .78em; white-space: pre-wrap; overflow-wrap: anywhere; color: color-mix(in srgb, var(--ink) 86%, var(--muted)); }
pre.chg { background: var(--accent-soft); border-radius: 4px; }
.cell pre + pre { margin-top: 6px; }
@media (max-width: 760px) {
  .sbs .head { display: none; }
  .sbs .row { grid-template-columns: 1fr; }
  .cell.before { border-right: 0; border-bottom: 1px dashed var(--line); }
  .cell.empty { display: none; }
  .cell .tag { display: block; color: var(--muted); font-size: 15px; text-transform: uppercase; letter-spacing: .06em; }
  .cell.before .tag::before { content: "Before · "; } .cell.after .tag::before { content: "After · "; }
}
"""

AVATAR_CSS = """
body { position: relative; isolation: isolate;
  --avatar-h: clamp(780px, 100vh, 1100px); --avatar-fit: max(calc(var(--avatar-h) * 5 / 3), 100vw);
  --avatar-lift: .66; --wash-1: 22%; --wash-2: 36%; --wash-3: 64%; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) body { --avatar-lift: .44; --wash-1: 28%; --wash-2: 50%; --wash-3: 82%; } }
:root[data-theme="dark"] body { --avatar-lift: .44; --wash-1: 28%; --wash-2: 50%; --wash-3: 82%; }
body::before, body::after { content: ""; position: absolute; top: 0; left: 0; width: 100%; height: var(--avatar-h); pointer-events: none; }
body::before { z-index: -2; background: url("https://app.avatar-maker.workers.dev/avatar/HANDLE.png?size=500") center / auto var(--avatar-fit) no-repeat; opacity: var(--avatar-lift); }
body::after { z-index: -1; background: linear-gradient(to bottom,
  color-mix(in srgb, var(--bg) var(--wash-1), transparent) 0%, color-mix(in srgb, var(--bg) var(--wash-2), transparent) 30%,
  color-mix(in srgb, var(--bg) var(--wash-3), transparent) 65%, var(--bg) 100%); }
.byline { color: var(--ink); }
"""

RAIL_JS = """
(function () {
  var root = document.documentElement, rail = document.getElementById('rail'), tog = document.getElementById('railtoggle'), th = document.getElementById('themebtn');
  var themes = ['auto', 'dark', 'light'], labels = {auto: 'Theme: follows your browser. Click for dark', dark: 'Theme: dark. Click for light', light: 'Theme: light. Click to follow your browser'};
  function setTheme(t) { if (t === 'auto') root.removeAttribute('data-theme'); else root.setAttribute('data-theme', t); th.setAttribute('aria-label', labels[t]); th.title = labels[t]; }
  var saved = localStorage.getItem('sbs-theme') || 'auto'; setTheme(saved);
  th.addEventListener('click', function () { var t = themes[(themes.indexOf(localStorage.getItem('sbs-theme') || 'auto') + 1) % 3]; localStorage.setItem('sbs-theme', t); setTheme(t); });
  function setOpen(open) { rail.dataset.open = String(open); tog.setAttribute('aria-expanded', String(open)); var l = open ? 'Hide contents' : 'Show contents'; tog.setAttribute('aria-label', l); tog.title = l; }
  var o = localStorage.getItem('sbs-rail'); setOpen(o === null ? window.innerWidth >= 1080 : o === 'true');
  tog.addEventListener('click', function () { var open = rail.dataset.open !== 'true'; localStorage.setItem('sbs-rail', String(open)); setOpen(open); });
  var links = Array.prototype.slice.call(document.querySelectorAll('#railnav a'));
  var targets = links.map(function (a) { return document.getElementById(a.getAttribute('href').slice(1)); });
  function spy() { var cut = window.innerHeight / 3, on = 0; targets.forEach(function (t, i) { if (t && t.getBoundingClientRect().top < cut) on = i; }); links.forEach(function (a, i) { a.classList.toggle('on', i === on); }); }
  document.addEventListener('scroll', spy, {passive: true}); spy();
})();
"""

ICONS_THEME = """<svg class="ic-auto" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.75"/><path class="ic-fill" d="M8 2.25a5.75 5.75 0 0 1 0 11.5Z"/></svg><svg class="ic-dark" viewBox="0 0 16 16" aria-hidden="true"><path d="M13.2 9.6A5.6 5.6 0 0 1 6.4 2.8a5.6 5.6 0 1 0 6.8 6.8Z"/></svg><svg class="ic-light" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="2.9"/><path d="M8 1v1.9M8 13.1V15M1 8h1.9M13.1 8H15M3.1 3.1l1.4 1.4M11.5 11.5l1.4 1.4M12.9 3.1l-1.4 1.4M4.5 11.5l-1.4 1.4"/></svg>"""
ICONS_RAIL = """<svg class="ic-open" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 10l4-4 4 4"/></svg><svg class="ic-closed" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 6.5l4 4 4-4"/></svg>"""


@dataclass
class Pair:
    case_id: str
    repo: str
    number: int
    title: str
    group: str
    before: str
    after: str
    lint_before: int
    lint_after: int
    writers: list[str]


def _font_face() -> str:
    data = base64.b64encode((STYLE_DIR / "ibm-plex-sans.woff2").read_bytes()).decode()
    return '@font-face{font-family:"IBM Plex Sans";font-style:normal;font-weight:100 700;font-display:block;src:url(data:font/woff2;base64,' + data + ') format("woff2")}'


def _minutes(pairs: list[Pair]) -> int:
    words = code_lines = table_rows = 0
    for p in pairs:
        for text in (p.before, p.after):
            for u in units(text):
                if u.kind == "code":
                    code_lines += u.text.count("\n") - 1
                elif u.kind == "table":
                    table_rows += max(0, u.text.count("\n") - 1)
                else:
                    words += len(u.text.split())
    return max(1, math.ceil(words / 238 + code_lines * 3 / 60 + table_rows * 8 / 60))


def page(pairs: list[Pair], handle: str | None, date: str, cost_note: str) -> str:
    counts: dict[str, int] = {}
    sections, nav = [], []
    for group in dict.fromkeys(p.group for p in pairs):
        gid = re.sub(r"\W+", "-", group.lower())
        nav.append(f'<li><a href="#{gid}">{html.escape(group)}</a></li>')
        sections.append(f'<h2 id="{gid}" class="group">{html.escape(group)}</h2>')
        for p in (x for x in pairs if x.group == group):
            rows = []
            for a, b in align(units(p.before), units(p.after)):
                state, row = render_row(a, b)
                counts[state] = counts.get(state, 0) + 1
                rows.append(row)
            url = f"https://github.com/{p.repo}/pull/{p.number}"
            who = " then ".join(w.split("/")[-1] for w in p.writers)
            meta = (
                f"<a href=\"{url}\">{html.escape(p.repo)}#{p.number}</a> · Vale findings {p.lint_before} → {p.lint_after}"
                f" · {len(p.before):,} → {len(p.after):,} characters · written by {html.escape(who)}"
            )
            sections.append(
                f'<section class="case" id="{p.case_id}"><h2>{html.escape(p.title)}</h2><p class="meta">{meta}</p>'
                f'<div class="sbs"><div class="head"><div>Before</div><div>After</div></div>{"".join(rows)}</div></section>'
            )
            nav.append(f'<li><a class="sub" href="#{p.case_id}">{html.escape(p.repo.split("/")[-1])}#{p.number}</a></li>')
    n = len(pairs)
    lint_b = sum(p.lint_before for p in pairs) / n
    lint_a = sum(p.lint_after for p in pairs) / n
    changed = sum(v for k, v in counts.items() if k != "same")
    total = sum(counts.values())
    style = _font_face() + (STYLE_DIR / "report-page.css").read_text() + (AVATAR_CSS.replace("HANDLE", handle) if handle else "") + PAGE_CSS
    avatar = f"https://app.avatar-maker.workers.dev/avatar/{handle}.png"
    portrait = (
        f'<a class="avatar" href="{avatar}" target="_blank" rel="noopener"><img src="{avatar}?size=500" width="48" height="48" alt="Avatar of {handle}">'
        f'<img class="zoom" src="{avatar}?size=500" width="500" height="500" alt=""></a>'
        if handle
        else ""
    )
    signed = f" · drafted by {handle}" if handle else ""
    legend = (
        '<div class="legend"><span class="k-edited"><i></i>edited</span><span class="k-split"><i></i>split or joined</span>'
        '<span class="k-added"><i></i>added</span><span class="k-removed"><i></i>removed</span>'
        "<span><del>removed words</del></span><span><ins>added words</ins></span><span>grey rows are unchanged</span></div>"
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pull request descriptions, before and after the rewrite</title>
<style>{style}</style></head><body>
<div class="wrap">
<aside class="rail" id="rail" data-open="true"><div class="railhead"><p class="id">Contents</p><span class="railbtns">
<button class="iconbtn iconbtn--theme" id="themebtn" type="button" aria-label="Theme: follows your browser" title="Theme: follows your browser">{ICONS_THEME}</button>
<button class="iconbtn iconbtn--contents" id="railtoggle" type="button" aria-expanded="true" aria-controls="railnav" aria-label="Hide contents" title="Hide contents">{ICONS_RAIL}</button>
</span></div><nav id="railnav" aria-label="Table of contents"><ol><li><a href="#top">Summary</a></li>{"".join(nav)}</ol></nav></aside>
<main id="top">
<h1>Pull request descriptions, before and after</h1>
<p class="byline">{portrait}<span>{date}{signed} · ≈ {_minutes(pairs)} min read</span></p>
<p class="lead">Each draft sits on the left and its rewrite on the right, one sentence per row. A row that spans two sentences on one side is a split or a join. {changed} of {total} rows changed.</p>
<div class="stats">
<div class="stat"><h3>Pull requests</h3><b>{n}</b><span>{len({p.group for p in pairs})} groups</span></div>
<div class="stat now"><h3>Vale findings before</h3><b>{lint_b:.1f}</b><span>per description</span></div>
<div class="stat target"><h3>Vale findings after</h3><b>{lint_a:.1f}</b><span>per description</span></div>
<div class="stat"><h3>Cost</h3><b>{html.escape(cost_note)}</b><span>per description</span></div>
</div>
{legend}
{"".join(sections)}
<p class="note">The texts come from the runs <code>final-dev</code> and <code>final-heldout</code> under <code>~/.cache/prose-teacher/runs</code>. Signature lines are left out of both sides, because the program copies them unchanged. Rows are aligned by word overlap, so an alignment is a best guess where the rewrite reordered sentences.</p>
</main></div>
<script>{RAIL_JS}</script>
</body></html>
"""
