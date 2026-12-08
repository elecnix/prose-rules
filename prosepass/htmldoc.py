"""An HTML page as a document: its prose blocks go out as Markdown and come back into the page.

The writer and Vale both read Markdown, so the page's prose travels as a
projection. Each prose block becomes one paragraph under a marker comment,
such as `<!-- b7 p -->`, with its inline tags kept as they were. Vale skips the
comments, and the gate treats each marker as a fact the rewrite must keep.
Assembly puts each block's new text back between the block's own tags, so
every byte outside the prose blocks stays as it was.
"""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

from .doc import Doc

# Elements whose text is prose, when they hold inline content only.
BLOCKS = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "dt", "dd", "figcaption", "summary", "caption", "blockquote"}
# Elements that start a new block. A candidate holding one of these is a container, not a prose block.
BLOCK_LEVEL = BLOCKS | {
    "address", "article", "aside", "details", "dialog", "div", "dl", "fieldset", "figure", "footer", "form",
    "header", "hr", "main", "nav", "ol", "pre", "section", "table", "tbody", "thead", "tfoot", "tr", "ul",
}
# Elements whose content is never prose to rewrite.
SKIP = {"head", "script", "style", "svg", "math", "pre", "code", "textarea", "template", "noscript", "title"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
# A rewrite may split these into several elements; the others take one paragraph.
SPLITTABLE = {"p", "li", "dd", "blockquote"}
LIST_LIKE = {"li", "td", "th", "dt", "dd"}

MARKER = re.compile(r"<!--\s*b(\d+)\s+([a-z0-9]+)\s*-->")
VALE_COMMENT = re.compile(r"<!--\s*vale\s[^>]*?-->")
WORDS = re.compile(r"[A-Za-z]{2,}")
TAG = re.compile(r"<[^>]+>")
HTML_CODE = re.compile(r"<code\b[^>]*>.*?</code>", re.S)
MD_CODE = re.compile(r"`([^`\n]+)`")
MD_STRONG = re.compile(r"\*\*([^*\n]+)\*\*")
LEAD = re.compile(r"^(?:#{1,6}\s+|[-*]\s+)")
ID_ATTR = re.compile(r"""\s+id\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.I)

NOTE = """- The text comes from an HTML page. Each block starts with a comment such as <!-- b7 p -->: keep every one of them, in order, on its own line above its block.
- Keep every <!-- vale ... --> comment where it stands, and keep inline tags such as <code>, <a href="..."> and <strong> with their attributes exactly as written. Use those tags rather than Markdown backticks or asterisks.
- Keep the # or - that starts a block. A p or li block may become several paragraphs separated by a blank line; every other block stays one paragraph.
- Finish by calling submit with the whole text, comments included."""


@dataclass(frozen=True)
class Block:
    tag: str
    start_tag: str
    inner_start: int
    inner_end: int


def _flat(s: str) -> str:
    return " ".join(s.split())


def _has_words(inner: str) -> bool:
    return bool(WORDS.search(TAG.sub(" ", HTML_CODE.sub(" ", inner))))


class _Scanner(HTMLParser):
    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.text = text
        self.line_starts = [0] + [m.end() for m in re.finditer("\n", text)]
        self.stack: list[dict] = []
        self.blocks: list[Block] = []
        self.comments: list[tuple[int, str]] = []

    def _offset(self) -> int:
        line, col = self.getpos()
        return self.line_starts[line - 1] + col

    def _skipping(self) -> bool:
        return any(e["tag"] in SKIP for e in self.stack)

    def handle_starttag(self, tag, attrs):
        start = self._offset()
        raw = self.get_starttag_text() or ""
        if tag in BLOCK_LEVEL and self.stack:
            for e in self.stack:
                e["holds_block"] = True
        if tag in VOID:
            return
        self.stack.append({"tag": tag, "raw": raw, "inner_start": start + len(raw), "holds_block": False, "skipped": self._skipping()})

    def handle_startendtag(self, tag, attrs):
        if tag in BLOCK_LEVEL:
            for e in self.stack:
                e["holds_block"] = True

    def handle_endtag(self, tag):
        end = self._offset()
        if not any(e["tag"] == tag for e in self.stack):
            return
        while self.stack:
            e = self.stack.pop()
            if e["tag"] == tag:
                if tag in BLOCKS and not e["holds_block"] and not e["skipped"] and _has_words(self.text[e["inner_start"] : end]):
                    self.blocks.append(Block(tag, e["raw"], e["inner_start"], end))
                return

    def handle_comment(self, data):
        if data.strip().startswith("vale "):
            self.comments.append((self._offset(), f"<!--{data}-->"))


def _prefix(tag: str) -> str:
    if re.fullmatch(r"h[1-6]", tag):
        return "#" * int(tag[1]) + " "
    return "- " if tag in LIST_LIKE else ""


def _to_html(paragraph: str) -> str:
    """The Markdown a writer may slip in, as the tags the page uses."""
    return MD_STRONG.sub(r"<strong>\1</strong>", MD_CODE.sub(r"<code>\1</code>", paragraph))


@dataclass
class HtmlDoc(Doc):
    html: str = ""
    blocks: list[Block] = field(default_factory=list)
    format_note: str = NOTE
    # The projection line that holds each block's text, by block index.
    text_lines: dict[int, int] = field(default_factory=dict)

    @classmethod
    def parse(cls, html: str, *, id: str, kind: str = "document", title: str = "", repo=None) -> "HtmlDoc":
        scanner = _Scanner(html)
        scanner.feed(html)
        scanner.close()
        blocks = sorted(scanner.blocks, key=lambda b: b.inner_start)
        items = [(b.inner_start, "block", i) for i, b in enumerate(blocks)] + [(pos, "comment", c) for pos, c in scanner.comments]
        out, text_lines, line = [], {}, 1
        for _, kind_, item in sorted(items, key=lambda x: x[0]):
            if kind_ == "comment":
                out.append(item)
            else:
                b = blocks[item]
                out.append(f"<!-- b{item} {b.tag} -->\n{_prefix(b.tag)}{_flat(html[b.inner_start : b.inner_end])}")
                text_lines[line + 1] = item
            line += out[-1].count("\n") + 2
        return cls(id=id, title=title, body="\n\n".join(out) + "\n", kind=kind, repo=repo, html=html, blocks=blocks, text_lines=text_lines)

    def locate(self, line: int, col: int) -> tuple[int, int] | None:
        """The page's line and column for a 1-based position in the projection; None outside a block's text."""
        index = self.text_lines.get(line)
        if index is None:
            return None
        b = self.blocks[index]
        raw = self.html[b.inner_start : b.inner_end]
        # Each character of the flattened text, as an offset in the raw inner HTML.
        offsets: list[int] = []
        for m in re.finditer(r"\S+", raw):
            if offsets:
                offsets.append(m.start() - 1)
            offsets.extend(range(m.start(), m.end()))
        flat_col = max(0, col - 1 - len(_prefix(b.tag)))
        pos = b.inner_start + (offsets[min(flat_col, len(offsets) - 1)] if offsets else 0)
        page_line = self.html.count("\n", 0, pos) + 1
        return page_line, pos - (self.html.rfind("\n", 0, pos) + 1) + 1

    def parts(self) -> tuple[str, str, str]:
        return "", self.body.strip(), ""

    def assemble(self, prose: str) -> str:
        pieces = MARKER.split(prose)
        new: dict[int, list[str]] = {}
        for i in range(1, len(pieces) - 2, 3):
            index, chunk = int(pieces[i]), VALE_COMMENT.sub("", pieces[i + 2])
            paragraphs = [" ".join(line.strip() for line in p.strip().splitlines()) for p in re.split(r"\n\s*\n", chunk) if p.strip()]
            new[index] = [LEAD.sub("", p, count=1) for p in paragraphs]
        out = self.html
        for index in sorted(new, reverse=True):
            if index >= len(self.blocks) or not new[index]:
                continue
            b, paragraphs = self.blocks[index], new[index]
            inner = self.html[b.inner_start : b.inner_end]
            if len(paragraphs) == 1 and paragraphs[0] == _flat(inner):
                continue
            converted = [_to_html(p) for p in paragraphs]
            if b.tag in SPLITTABLE:
                text = f"</{b.tag}>\n{ID_ATTR.sub('', b.start_tag)}".join(converted)
            else:
                text = " ".join(converted)
            out = out[: b.inner_start] + text + out[b.inner_end :]
        return out


def looks_like_html(path: str, text: str) -> bool:
    if path.lower().endswith((".html", ".htm")):
        return True
    head = text.lstrip()[:200].lower()
    return head.startswith("<!doctype html") or head.startswith("<html")
