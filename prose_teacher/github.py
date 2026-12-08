"""GitHub access: GITHUB_TOKEN or GH_TOKEN when set, else the gh CLI's credentials, else anonymous."""

import base64
import json
import os
import re
import shutil
import subprocess
import urllib.request

API = "https://api.github.com"
REF = re.compile(r"^(?:https://github\.com/)?([\w.-]+/[\w.-]+)(?:#|/pull/)(\d+)/?$")


def parse_ref(ref: str) -> tuple[str, int]:
    m = REF.match(ref.strip())
    if not m:
        raise ValueError(f"expected owner/repo#N or a pull request URL, got {ref!r}")
    return m.group(1), int(m.group(2))


def token() -> str | None:
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        if os.environ.get(name):
            return os.environ[name]
    if shutil.which("gh"):
        run = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=30)
        if run.returncode == 0 and run.stdout.strip():
            return run.stdout.strip()
    return None


def git_env(tok: str | None) -> dict:
    """Environment for git that authenticates to github.com without putting the token on the command line."""
    env = dict(os.environ)
    if tok:
        basic = base64.b64encode(f"x-access-token:{tok}".encode()).decode()
        env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader", "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}"})
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def api(path: str, method: str = "GET", body: dict | None = None) -> dict:
    tok = token()
    req = urllib.request.Request(
        f"{API}/{path.lstrip('/')}",
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "prose-teacher"},
    )
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read() or b"{}")


def git(*args: str, tok: str | None = None, cwd: str | None = None) -> str:
    run = subprocess.run(["git", *args], cwd=cwd, env=git_env(tok), capture_output=True, text=True, timeout=900)
    if run.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {run.stderr.strip()[-400:]}")
    return run.stdout
