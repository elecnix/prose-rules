"""The facts a rewrite must keep, found without a model.

A rewrite may move a fact or reword the sentence around it, but every code
span, fenced block, link, reference, path and multi-digit number in the draft
must still appear somewhere in the rewrite.
"""

import re

FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
CODE = re.compile(r"`([^`\n]+)`")
URL = re.compile(r"https?://[^\s)>\]\"'<]+")
HTML_CODE = re.compile(r"<code\b[^>]*>(.*?)</code>", re.S)
# Marker comments that tie a projected block to its place in an HTML page, and Vale's own comments.
COMMENT = re.compile(r"<!--\s*(?:b\d+\s+[a-z0-9]+|vale\s[^>]*?)\s*-->")
HTML_TAG = re.compile(r"</?[A-Za-z][^>]*>")
REF = re.compile(r"(?<![\w/])#\d+\b")
PATH = re.compile(r"(?<![\w.`/-])(?:[\w.-]+/)+[\w.-]+")
NUM = re.compile(r"(?<![\w.])\d[\d.,]*\d(?![\w])")


def _norm(s: str) -> str:
    return " ".join(s.split())


def _is_path(p: str) -> bool:
    parts = p.split("/")
    return len(parts) >= 3 or "." in parts[-1].strip(".")


def protected(text: str) -> set[str]:
    items: set[str] = set()
    for block in FENCE.findall(text):
        if block.strip():
            items.add(_norm(block))
    body = FENCE.sub(" ", text)
    items |= {c.strip() for c in CODE.findall(body) if c.strip()}
    items |= {c.strip() for c in HTML_CODE.findall(body) if c.strip()}
    items |= {_norm(c) for c in COMMENT.findall(body)}
    items |= {u.rstrip(".,;:") for u in URL.findall(body)}
    items |= set(REF.findall(body))
    prose = HTML_TAG.sub(" ", URL.sub(" ", CODE.sub(" ", HTML_CODE.sub(" ", COMMENT.sub(" ", body)))))
    items |= {p.rstrip(".,;:") for p in PATH.findall(prose) if _is_path(p.rstrip(".,;:"))}
    items |= {n.rstrip(".,") for n in NUM.findall(prose)}
    return {i for i in items if i}


def missing(original: str, rewrite: str) -> list[str]:
    hay = _norm(rewrite)
    return sorted(i for i in protected(original) if _norm(i) not in hay)


def new_names(original: str, rewrite: str) -> list[str]:
    """Code spans in the rewrite that the draft does not hold, so the code must vouch for them."""
    hay = _norm(original)
    body = FENCE.sub(" ", rewrite)
    spans = {c.strip() for c in CODE.findall(body) + HTML_CODE.findall(body)}
    return sorted(n for n in spans if n and n not in hay)


# The phrases rules.yaml lists under no-self-reference.
SELF_REF = re.compile(r"\b[Tt]his (?:PR|pull request|change|proposal|document|ticket|section)\b")


def self_references(text: str) -> list[str]:
    prose = HTML_CODE.sub(" ", CODE.sub(" ", FENCE.sub(" ", text)))
    return SELF_REF.findall(prose)
