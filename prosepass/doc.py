"""A document to rewrite: its text, what kind of text it is, and the code it describes, if any."""

import re
from dataclasses import dataclass, field

from . import facts

HEAD_LINE = re.compile(r"^From: .*$")
TAIL_LINE = re.compile(r"^(🤖 Generated with .*|Co-[Aa]uthored-[Bb]y: .*|Signed( by |: ).*|— .*|.*🤖|---)$")


@dataclass
class Doc:
    id: str
    title: str
    body: str
    kind: str = "document"
    repo: object | None = field(default=None, repr=False)
    # Extra lines for the writer about the text's format; empty for Markdown.
    format_note: str = ""

    def code(self):
        return self.repo

    def parts(self) -> tuple[str, str, str]:
        """The signature above, the prose to rewrite, and the trailer lines below."""
        lines = self.body.replace("\r\n", "\n").strip().split("\n")
        top: list[str] = []
        bottom: list[str] = []
        while lines and (HEAD_LINE.match(lines[0]) or not lines[0].strip()):
            top.append(lines.pop(0))
        while lines and (TAIL_LINE.match(lines[-1]) or not lines[-1].strip()):
            bottom.insert(0, lines.pop())
        return "\n".join(top).strip(), "\n".join(lines).strip(), "\n".join(bottom).strip()

    @property
    def draft(self) -> str:
        return self.parts()[1]

    def assemble(self, prose: str) -> str:
        top, _, bottom = self.parts()
        return "\n\n".join(p for p in (top, prose.strip(), bottom) if p)


def unverified_names(d: Doc, text: str) -> list[str]:
    """New code spans that nothing vouches for: without code, every new one; with code, those the code lacks."""
    new = facts.new_names(d.draft, text)
    repo = d.code()
    return new if repo is None else [n for n in new if not repo.contains(n)]
