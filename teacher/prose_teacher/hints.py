"""Exact hints for Vale's section-level checks.

Vale reports these checks at the start of a section with a generic message, so
a writer cannot tell what to change. This module repeats the checks'
measurements (the ai-tells-experimental scripts) and names the repeated word,
the sentence lengths or the paragraph lengths that tripped them.
"""

import math
import re

HEADING = re.compile(r"(?m)^#{1,6}\s+[^\n]+\n")
SKIP_PREFIX = ("- ", "* ", "1.", "|", "<!--")


def _sections(text: str) -> list[str]:
    return [s.strip() for s in HEADING.split(text) if s.strip()]


def _clean(section: str) -> str:
    s = re.sub(r"(?s)```.*?```", "", section)
    return re.sub(r"(?s)<!--.*?-->", "", s)


def _sentences(section: str) -> list[str]:
    lines = [ln for ln in _clean(section).split("\n") if not ln.strip().startswith(SKIP_PREFIX)]
    flat = re.sub(r"\s+", " ", re.sub(r"\n{2,}", " ", "\n".join(lines))).strip()
    return [s.strip() for s in re.split(r"[.!?]+\s+", flat) if s.strip()] if flat else []


def _head(s: str, words: int = 8) -> str:
    w = s.split()
    return " ".join(w[:words]) + (" ..." if len(w) > words else "")


def _cv(values: list[int]) -> float:
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values)) / mean if mean else 0.0


def _label(section: str) -> str:
    return _head(section.split("\n", 1)[0], 6)


def section_hints(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for section in _sections(text):
        sentences = _sentences(section)
        where = f'the section that starts "{_label(section)}"'

        firsts = [s.split()[0].lower() for s in sentences if len(s.split()[0]) >= 2]
        if len(firsts) >= 6:
            for word in dict.fromkeys(firsts):
                count = firsts.count(word)
                if count / len(firsts) > 0.30 and count >= 3:
                    allowed = max(2, math.floor(0.30 * len(firsts)))
                    starts = [_head(s) for s in sentences if s.split()[0].lower() == word]
                    out.setdefault("SentenceStartRepetition", []).append(
                        f'In {where}, {count} of {len(firsts)} sentences start with "{word}". '
                        f"Let at most {allowed} start with it: " + "; ".join(starts)
                    )
                    break

        lengths = [len(s.split()) for s in sentences if len(s.split()) >= 3]
        if len(lengths) >= 5 and sum(lengths) / len(lengths) >= 12 and _cv(lengths) < 0.30:
            out.setdefault("SentenceLengthVariance", []).append(
                f"In {where}, the sentences run {', '.join(map(str, lengths))} words: too even. "
                "Make one of them much shorter (under 8 words) or join two into one longer sentence."
            )

        paragraphs = [p.strip() for p in re.split(r"\n{2,}", _clean(section)) if p.strip()]
        plens = [len(p.split()) for p in paragraphs if not p.startswith(("#",) + SKIP_PREFIX[:3]) and len(p.split()) >= 30]
        if len(plens) >= 4 and _cv(plens) < 0.25:
            out.setdefault("ParagraphLengthVariance", []).append(
                f"In {where}, the prose paragraphs run {', '.join(map(str, plens))} words: too even. "
                "Make one paragraph much shorter or much longer."
            )
    return out
