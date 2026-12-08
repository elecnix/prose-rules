"""Read-only access to the code a text describes.

`Repo` reads a pull request's head commit through git objects only, so a path
cannot escape the repository. `WorkingTree` reads a local checkout, uncommitted
and untracked files included, and refuses any path that resolves outside it.
"""

import json
import subprocess
from pathlib import Path

MAX_OUT = 12_000


class ToolError(ValueError):
    pass


def _clip(s: str, limit: int = MAX_OUT) -> str:
    return s if len(s) <= limit else s[:limit] + f"\n[... cut at {limit} of {len(s)} characters]"


class CodeAccess:
    """The tool surface both kinds of code access share."""

    @staticmethod
    def _path(path: str) -> str:
        p = path.strip()
        if p.startswith("./"):
            p = p[2:]
        if p.startswith("/") or ".." in p.split("/"):
            raise ToolError(f"path must be relative to the repository root: {path}")
        return p

    def call(self, name: str, arguments: str) -> str:
        try:
            args = json.loads(arguments or "{}")
            fn = {"read_file": self.read_file, "grep": self.grep, "diff": self.diff, "list_files": self.list_files}[name]
            return fn(**args)
        except (ToolError, KeyError, TypeError, ValueError, OSError) as e:
            return f"error: {e}"


class Repo(CodeAccess):
    def __init__(self, git_dir: str, base: str, head: str):
        self.git_dir, self.base, self.head = git_dir, base, head

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        run = subprocess.run(["git", "--git-dir", self.git_dir, *args], capture_output=True, text=True, timeout=60)
        if check and run.returncode != 0:
            raise ToolError(run.stderr.strip() or f"git {args[0]} failed")
        return run

    def list_files(self, pattern: str = "") -> str:
        names = self._git("ls-tree", "-r", "--name-only", self.head).stdout.splitlines()
        if pattern:
            names = [n for n in names if pattern in n]
        return _clip("\n".join(names[:500]) + (f"\n[{len(names) - 500} more]" if len(names) > 500 else ""))

    def changed_files(self) -> str:
        return _clip(self._git("diff", "--stat=120", self.base, self.head).stdout)

    def read_file(self, path: str, offset: int = 1, limit: int = 300) -> str:
        p = self._path(path)
        text = self._git("show", f"{self.head}:{p}").stdout
        lines = text.splitlines()
        start = max(1, int(offset))
        chunk = lines[start - 1 : start - 1 + max(1, int(limit))]
        body = "\n".join(f"{i}\t{line}" for i, line in enumerate(chunk, start))
        more = f"\n[{len(lines)} lines in all]" if start - 1 + len(chunk) < len(lines) else ""
        return _clip(body + more)

    def grep(self, pattern: str, path: str = "") -> str:
        args = ["grep", "-n", "-I", "-E", "-e", pattern, self.head]
        if path:
            args += ["--", self._path(path)]
        run = self._git(*args, check=False)
        if run.returncode == 1:
            return "no match"
        if run.returncode != 0:
            raise ToolError(run.stderr.strip())
        prefix = f"{self.head}:"
        lines = [line[len(prefix) :] if line.startswith(prefix) else line for line in run.stdout.splitlines()]
        return _clip("\n".join(lines[:150]) + (f"\n[{len(lines) - 150} more matches]" if len(lines) > 150 else ""))

    def diff(self, path: str = "") -> str:
        args = ["diff", self.base, self.head]
        if path:
            args += ["--", self._path(path)]
        return _clip(self._git(*args).stdout, 20_000)

    def contains(self, name: str) -> bool:
        return self._git("grep", "-q", "-F", "-e", name, self.head, check=False).returncode == 0


SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file at the pull request's head commit, with line numbers.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "offset": {"type": "integer", "description": "First line, from 1."},
                    "limit": {"type": "integer", "description": "Lines to read, 300 by default."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Search the head commit with an extended regular expression. Returns path:line:text.",
            "parameters": {
                "type": "object",
                "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}},
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "diff",
            "description": "The pull request's diff, for the whole change or one path.",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List files at the head commit whose path contains a substring.",
            "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}}},
        },
    },
]

CodeAccess.SCHEMAS = SCHEMAS


class WorkingTree(CodeAccess):
    def __init__(self, root: str, base: str | None):
        self.root = Path(root).resolve()
        self.base = base

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        run = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True, timeout=60)
        if check and run.returncode != 0:
            raise ToolError(run.stderr.strip() or f"git {args[0]} failed")
        return run

    def _inside(self, path: str) -> Path:
        p = (self.root / self._path(path)).resolve()
        if p != self.root and self.root not in p.parents:
            raise ToolError(f"path leaves the repository: {path}")
        return p

    def list_files(self, pattern: str = "") -> str:
        names = self._git("ls-files", "-co", "--exclude-standard").stdout.splitlines()
        if pattern:
            names = [n for n in names if pattern in n]
        return _clip("\n".join(names[:500]) + (f"\n[{len(names) - 500} more]" if len(names) > 500 else ""))

    def changed_files(self) -> str:
        if not self.base:
            return ""
        stat = self._git("diff", "--stat=120", self.base).stdout
        new = self._git("ls-files", "-o", "--exclude-standard").stdout.split()
        return _clip(stat + ("".join(f" {n} (new, untracked)\n" for n in new) if new else ""))

    def read_file(self, path: str, offset: int = 1, limit: int = 300) -> str:
        p = self._inside(path)
        if not p.is_file():
            raise ToolError(f"no such file: {path}")
        lines = p.read_text(errors="replace").splitlines()
        start = max(1, int(offset))
        chunk = lines[start - 1 : start - 1 + max(1, int(limit))]
        body = "\n".join(f"{i}\t{line}" for i, line in enumerate(chunk, start))
        more = f"\n[{len(lines)} lines in all]" if start - 1 + len(chunk) < len(lines) else ""
        return _clip(body + more)

    def grep(self, pattern: str, path: str = "") -> str:
        args = ["grep", "-n", "-I", "-E", "--untracked", "-e", pattern]
        if path:
            args += ["--", self._path(path)]
        run = self._git(*args, check=False)
        if run.returncode == 1:
            return "no match"
        if run.returncode != 0:
            raise ToolError(run.stderr.strip())
        lines = run.stdout.splitlines()
        return _clip("\n".join(lines[:150]) + (f"\n[{len(lines) - 150} more matches]" if len(lines) > 150 else ""))

    def diff(self, path: str = "") -> str:
        if not self.base:
            return "error: no base to compare with; the text is not about a change"
        args = ["diff", self.base]
        if path:
            args += ["--", self._path(path)]
        return _clip(self._git(*args).stdout, 20_000)

    def contains(self, name: str) -> bool:
        return self._git("grep", "-q", "-F", "--untracked", "-e", name, check=False).returncode == 0
