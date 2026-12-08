"""Golden cases: a pull request's title and body, and a bare clone that holds its base and head.

Cases live under the cache directory, outside the repository, because a case
from a private repository carries private text.
"""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from . import github
from .doc import Doc
from .tools import Repo

CACHE = Path(os.environ.get("PROSE_TEACHER_CACHE", Path.home() / ".cache/prose-teacher"))
GOLDEN = CACHE / "golden"

@dataclass
class Case:
    id: str
    repo: str
    number: int
    title: str
    body: str
    git_dir: str
    base: str
    head: str

    def code(self) -> Repo:
        return Repo(self.git_dir, self.base, self.head)

    kind = "pull request description"
    parts = Doc.parts
    draft = Doc.draft
    assemble = Doc.assemble


def fetch(ref: str) -> Case:
    """A pull request as a case: its body, and a bare clone that holds its base and head."""
    owner_repo, number = github.parse_ref(ref)
    pr = github.api(f"repos/{owner_repo}/pulls/{number}")
    tok = github.token()
    git_dir = CACHE / "repos" / (owner_repo.replace("/", "__") + ".git")
    if not git_dir.exists():
        git_dir.parent.mkdir(parents=True, exist_ok=True)
        github.git("clone", "--bare", "--quiet", f"https://github.com/{owner_repo}.git", str(git_dir), tok=tok)
    github.git("--git-dir", str(git_dir), "fetch", "--quiet", "origin", f"+refs/pull/{number}/head:refs/pr/{number}", pr["base"]["sha"], tok=tok)
    head = pr["head"]["sha"]
    base = github.git("--git-dir", str(git_dir), "merge-base", pr["base"]["sha"], head).strip()
    return Case(
        id=f"{owner_repo.replace('/', '__')}-{number}",
        repo=owner_repo,
        number=int(number),
        title=pr["title"],
        body=pr.get("body") or "",
        git_dir=str(git_dir),
        base=base,
        head=head,
    )


def prepare(ref: str) -> Case:
    case = fetch(ref)
    GOLDEN.mkdir(parents=True, exist_ok=True)
    (GOLDEN / f"{case.id}.json").write_text(json.dumps(asdict(case), indent=1))
    return case


def load(ids: list[str] | None = None) -> list[Case]:
    cases = [Case(**json.loads(p.read_text())) for p in sorted(GOLDEN.glob("*.json"))]
    if ids:
        cases = [c for c in cases if any(c.id == i or c.id.endswith(i) for i in ids)]
    return cases
