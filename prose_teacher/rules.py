"""Load rules.yaml and render it as short briefs for the writer and the judge."""

from dataclasses import dataclass
from pathlib import Path

import yaml

_HERE = Path(__file__).resolve().parent
# An installed wheel carries rules.yaml inside the package; a checkout keeps it at the repository root.
RULES_PATH = next((p for p in (_HERE / "rules.yaml", _HERE.parent / "rules.yaml") if p.exists()), _HERE / "rules.yaml")


@dataclass(frozen=True)
class Example:
    bad: str
    better: str
    why: str = ""


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    levels: tuple[str, ...]
    aims: str
    test: str
    examples: tuple[Example, ...]


def _data(path: Path = RULES_PATH) -> dict:
    return yaml.safe_load(Path(path).read_text())


def load(path: Path = RULES_PATH) -> list[Rule]:
    out = []
    for r in _data(path)["rules"]:
        examples = tuple(
            Example(str(e["bad"]).strip(), str(e["better"]).strip(), str(e.get("why") or "").strip())
            for e in r.get("examples") or []
        )
        out.append(
            Rule(
                id=r["id"],
                title=r["title"].strip(),
                levels=tuple(r.get("levels") or ()),
                aims=str(r.get("aims") or "").strip(),
                test=str(r.get("test") or "").strip(),
                examples=examples,
            )
        )
    return out


def precedence(path: Path = RULES_PATH) -> str:
    return " ".join(str(_data(path).get("precedence") or "").split())


def full_text(path: Path = RULES_PATH) -> str:
    """The whole file, for a baseline that is given the rules as written."""
    return Path(path).read_text()


def brief(rules: list[Rule]) -> str:
    """One line per rule, for the writer: the id, the rule and its check."""
    return "\n".join(f"- {r.id}: {r.title}. Check: {r.test}" for r in rules)


def judge_brief(rules: list[Rule]) -> str:
    """One line per rule, for the judge: adds the aim, so the judge knows what a violation costs.

    The examples stay out, because calibration tests the judge on them.
    """
    return "\n".join(f"- {r.id}: {r.title}. {r.aims} Check: {r.test}" for r in rules)
