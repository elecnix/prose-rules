"""Run Vale on a text with the bundled configuration, or with one the user names."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

BUNDLED = Path(__file__).resolve().parent / "vale" / "vale.ini"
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


def config_path() -> Path:
    named = os.environ.get("PROSE_TEACHER_VALE_CONFIG")
    return Path(named).expanduser() if named else BUNDLED


def vale_binary() -> str | None:
    """The vale beside this interpreter (the PyPI `vale` package installs it there), else the one on PATH."""
    named = os.environ.get("PROSE_TEACHER_VALE")
    if named:
        return named
    beside = Path(sys.executable).parent / "vale"
    if beside.exists():
        return str(beside)
    return shutil.which("vale")


def parse(output: str) -> list[Finding]:
    found = []
    for raw in output.splitlines():
        m = LINE.match(raw.strip())
        if m:
            found.append(Finding(int(m["line"]), int(m["col"]), m["check"], m["msg"].strip()))
    return found


def lint(text: str, config: Path | None = None) -> list[Finding]:
    binary = vale_binary()
    if not binary:
        raise LintError("vale is not installed; install prose-teacher with pip or uv, which brings it, or put vale on PATH")
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "text.md"
        path.write_text(text)
        run = subprocess.run(
            [binary, "--config", str(config or config_path()), "--output", "line", "--no-exit", str(path)],
            capture_output=True,
            text=True,
            timeout=180,
        )
    if run.returncode != 0:
        raise LintError(f"vale exited {run.returncode}: {(run.stderr or run.stdout)[-400:]}")
    return parse(run.stdout)
