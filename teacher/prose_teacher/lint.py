"""Run the Vale prose check on a text and read its findings."""

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

PROSE_CHECK = Path(os.environ.get("PROSE_CHECK", "prose-check.sh"))
# The checker reads its rules from the .vale.ini of the repository it runs in.
LINT_ROOT = Path(os.environ.get("PROSE_LINT_ROOT", Path.cwd()))

LINE = re.compile(r"^(?P<path>[^\n]+?\.md):(?P<line>\d+):(?P<col>\d+):(?P<check>[\w.-]+):(?P<msg>.*)$")


class LintError(RuntimeError):
    pass


@dataclass(frozen=True)
class Finding:
    line: int
    col: int
    check: str
    message: str

    def quote(self, text: str, width: int = 60) -> str:
        lines = text.splitlines()
        if not 1 <= self.line <= len(lines):
            return ""
        return lines[self.line - 1][self.col - 1 : self.col - 1 + width]


def parse(output: str) -> list[Finding]:
    found = []
    for raw in output.splitlines():
        m = LINE.match(raw.strip())
        if m:
            found.append(Finding(int(m["line"]), int(m["col"]), m["check"], m["msg"].strip()))
    return found


def lint(text: str, root: Path = LINT_ROOT) -> list[Finding]:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "body.md"
        path.write_text(text)
        run = subprocess.run([str(PROSE_CHECK), str(path)], cwd=root, capture_output=True, text=True, timeout=120)
    if run.returncode == 0:
        return []
    found = parse(run.stdout + "\n" + run.stderr)
    if run.returncode == 1 and found:
        return found
    raise LintError(f"prose-check exited {run.returncode}: {(run.stderr or run.stdout)[-400:]}")
