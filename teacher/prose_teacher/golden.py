"""Golden cases: a pull request's title and body, and a bare clone that holds its base and head.

Cases live under the cache directory, outside the repository, because a case
from a private repository carries private text.
"""

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .tools import Repo

CACHE = Path(os.environ.get("PROSE_TEACHER_CACHE", Path.home() / ".cache/prose-teacher"))
GOLDEN = CACHE / "golden"

HEAD_LINE = re.compile(r"^From: .*$")
TAIL_LINE = re.compile(r"^(🤖 Generated with .*|Co-[Aa]uthored-[Bb]y: .*|Signed( by |: ).*|— .*|.*🤖|---)$")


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


def _run(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=True, timeout=600).stdout


def prepare(ref: str) -> Case:
    owner_repo, number = ref.split("#")
    pr = json.loads(_run("gh", "api", f"repos/{owner_repo}/pulls/{number}"))
    git_dir = CACHE / "repos" / (owner_repo.replace("/", "__") + ".git")
    if not git_dir.exists():
        git_dir.parent.mkdir(parents=True, exist_ok=True)
        _run("git", "clone", "--bare", "--quiet", f"https://github.com/{owner_repo}.git", str(git_dir))
    _run("git", "--git-dir", str(git_dir), "fetch", "--quiet", "origin", f"+refs/pull/{number}/head:refs/pr/{number}")
    head = pr["head"]["sha"]
    base = _run("git", "--git-dir", str(git_dir), "merge-base", pr["base"]["sha"], head).strip()
    case = Case(
        id=f"{owner_repo.replace('/', '__')}-{number}",
        repo=owner_repo,
        number=int(number),
        title=pr["title"],
        body=pr.get("body") or "",
        git_dir=str(git_dir),
        base=base,
        head=head,
    )
    GOLDEN.mkdir(parents=True, exist_ok=True)
    (GOLDEN / f"{case.id}.json").write_text(json.dumps(asdict(case), indent=1))
    return case


def load(ids: list[str] | None = None) -> list[Case]:
    cases = [Case(**json.loads(p.read_text())) for p in sorted(GOLDEN.glob("*.json"))]
    if ids:
        cases = [c for c in cases if any(c.id == i or c.id.endswith(i) for i in ids)]
    return cases
