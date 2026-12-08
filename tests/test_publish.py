"""Tests for what a public install needs: bundled lint, OAuth, GitHub credentials, local mode."""

import base64
import hashlib
import json
import shutil
import subprocess
import threading
import urllib.request
from pathlib import Path

import pytest

from prose_teacher import auth, doc, github, lint, rules
from prose_teacher.tools import WorkingTree


# ---- the rules ship inside the package ----------------------------------------


def test_rules_resolve_inside_the_package_or_beside_it():
    assert rules.RULES_PATH.name == "rules.yaml" and rules.RULES_PATH.exists()


# ---- lint with the bundled config ---------------------------------------------


@pytest.mark.skipif(lint.vale_binary() is None, reason="vale is not installed")
def test_bundled_vale_flags_an_em_dash_and_passes_plain_text():
    found = lint.lint("# Notes\n\nThe cache is fast — and robust.\n")
    assert any(f.check.endswith("EmDashUsage") for f in found)
    assert lint.lint("# Notes\n\nThe worker reads the row.\n") == []


def test_lint_reads_a_config_from_the_environment(monkeypatch, tmp_path):
    cfg = tmp_path / ".vale.ini"
    cfg.write_text("StylesPath = styles\n")
    monkeypatch.setenv("PROSE_TEACHER_VALE_CONFIG", str(cfg))
    assert lint.config_path() == cfg


# ---- OpenRouter OAuth with PKCE ----------------------------------------------


def test_pkce_challenge_matches_rfc_7636():
    assert auth.challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk") == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_verifier_is_long_enough_and_url_safe():
    v = auth.new_verifier()
    assert 43 <= len(v) <= 128 and all(c.isalnum() or c in "-._~" for c in v)


def test_auth_url_carries_the_challenge_and_the_callback():
    url = auth.auth_url("abc", "http://localhost:5555/callback", "st")
    assert url.startswith("https://openrouter.ai/auth?")
    assert "code_challenge=abc" in url and "code_challenge_method=S256" in url
    assert "callback_url=http%3A%2F%2Flocalhost%3A5555%2Fcallback" in url and "state=st" in url


def test_headless_auth_url_has_no_callback():
    assert "callback_url" not in auth.auth_url("abc", None, None)


def test_callback_server_returns_the_code_and_checks_state():
    server = auth.CallbackServer(state="good")
    t = threading.Thread(target=server.wait, kwargs={"timeout": 5}, daemon=True)
    t.start()
    with pytest.raises(Exception):
        urllib.request.urlopen(f"http://127.0.0.1:{server.port}/callback?code=x&state=bad", timeout=5)
    urllib.request.urlopen(f"http://127.0.0.1:{server.port}/callback?code=the-code&state=good", timeout=5).read()
    t.join(5)
    assert server.code == "the-code"


def test_exchange_posts_code_and_verifier(monkeypatch):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"key": "sk-or-v1-new"}).encode()

    def fake_urlopen(req, timeout=0):
        seen["url"] = req.full_url
        seen["body"] = json.loads(req.data)
        return Resp()

    monkeypatch.setattr(auth.urllib.request, "urlopen", fake_urlopen)
    assert auth.exchange("c0de", "verif") == "sk-or-v1-new"
    assert seen["url"] == "https://openrouter.ai/api/v1/auth/keys"
    assert seen["body"] == {"code": "c0de", "code_verifier": "verif", "code_challenge_method": "S256"}


def test_key_order_is_environment_then_stored_file(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert auth.stored_key() is None
    auth.store_key("sk-stored")
    assert auth.stored_key() == "sk-stored"
    assert oct(auth.credentials_path().stat().st_mode & 0o777) == "0o600"
    assert auth.api_key(interactive=False) == "sk-stored"
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-env")
    assert auth.api_key(interactive=False) == "sk-env"
    auth.forget_key()
    monkeypatch.delenv("OPENROUTER_API_KEY")
    with pytest.raises(auth.NoKey):
        auth.api_key(interactive=False)


# ---- GitHub credentials ---------------------------------------------------------


def test_github_token_prefers_the_environment(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_env")
    monkeypatch.setattr(github.shutil, "which", lambda name: "/usr/bin/gh")
    assert github.token() == "ghs_env"


def test_github_token_falls_back_to_gh(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setattr(github.shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(github.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "gho_from_gh\n", ""))
    assert github.token() == "gho_from_gh"


def test_github_token_is_none_without_either(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setattr(github.shutil, "which", lambda name: None)
    assert github.token() is None


def test_git_auth_goes_through_the_environment_not_argv():
    env = github.git_env("tok")
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    expected = base64.b64encode(b"x-access-token:tok").decode()
    assert env["GIT_CONFIG_VALUE_0"] == f"AUTHORIZATION: basic {expected}"


def test_parse_pr_reference():
    assert github.parse_ref("owner/repo#12") == ("owner/repo", 12)
    assert github.parse_ref("https://github.com/owner/repo/pull/12") == ("owner/repo", 12)
    with pytest.raises(ValueError):
        github.parse_ref("nonsense")


# ---- local mode -----------------------------------------------------------------


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    run = lambda *a: subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    (tmp_path / "a.py").write_text("def alpha():\n    return 1\n")
    run("add", ".")
    run("commit", "-qm", "base")
    (tmp_path / "b.py").write_text("def beta_cap():\n    return 2\n")  # uncommitted, untracked
    return tmp_path


def test_working_tree_sees_uncommitted_files(worktree: Path):
    repo = WorkingTree(str(worktree), base="main")
    assert "b.py" in repo.list_files()
    assert "1\tdef beta_cap():" in repo.read_file("b.py")
    assert "b.py:1:def beta_cap" in repo.grep("beta_cap")
    assert repo.contains("beta_cap") and repo.contains("alpha") and not repo.contains("gamma_x")


def test_working_tree_refuses_a_path_outside_it(worktree: Path):
    repo = WorkingTree(str(worktree), base=None)
    assert repo.call("read_file", json.dumps({"path": "../../etc/passwd"})).startswith("error")


def test_a_document_without_code_flags_any_new_code_span():
    d = doc.Doc(id="x", title="", body="Uses `a`.", kind="document", repo=None)
    assert d.code() is None
    assert doc.unverified_names(d, "Uses `a` and `b_c`.") == ["b_c"]


def test_a_document_with_code_accepts_a_name_the_code_holds(worktree: Path):
    d = doc.Doc(id="x", title="", body="Uses `alpha`.", kind="document", repo=WorkingTree(str(worktree), base=None))
    assert doc.unverified_names(d, "Uses `alpha` and `beta_cap` and `nope_q`.") == ["nope_q"]


# ---- the command line -------------------------------------------------------------

from prose_teacher import cli


def _repo_with_origin(tmp_path: Path) -> Path:
    run = lambda *a, cwd=tmp_path: subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True)
    upstream = tmp_path / "up"
    upstream.mkdir()
    run("init", "-q", "-b", "main", cwd=upstream)
    run("config", "user.email", "t@example.com", cwd=upstream)
    run("config", "user.name", "t", cwd=upstream)
    (upstream / "a.txt").write_text("a\n")
    run("add", ".", cwd=upstream)
    run("commit", "-qm", "base", cwd=upstream)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(upstream), str(work)], check=True)
    run("checkout", "-qb", "feature", cwd=work)
    return work


def test_local_doc_finds_the_repository_and_the_base(tmp_path: Path):
    work = _repo_with_origin(tmp_path)
    draft = work / "notes.md"
    draft.write_text("The tool reads `a.txt`.\n")
    d = cli.local_doc(str(draft), repo=None, base=None, kind="document", title="", no_code=False)
    assert d.body.startswith("The tool reads") and d.kind == "document"
    assert d.code().root == work.resolve() and d.code().base == "origin/main"


def test_local_doc_outside_git_has_no_code(tmp_path: Path):
    draft = tmp_path / "card.md"
    draft.write_text("Hello.\n")
    d = cli.local_doc(str(draft), repo=None, base=None, kind="card", title="", no_code=False)
    assert d.code() is None and d.kind == "card"


def test_no_code_turns_code_access_off(tmp_path: Path):
    work = _repo_with_origin(tmp_path)
    (work / "x.md").write_text("Hi.\n")
    assert cli.local_doc(str(work / "x.md"), repo=None, base=None, kind="document", title="", no_code=True).code() is None


@pytest.mark.skipif(lint.vale_binary() is None, reason="vale is not installed")
def test_lint_command_exits_1_on_a_finding_and_0_on_clean_text(tmp_path: Path, capsys):
    bad = tmp_path / "bad.md"
    bad.write_text("# Notes\n\nThis PR is fast — and robust.\n")
    good = tmp_path / "good.md"
    good.write_text("# Notes\n\nThe worker reads the row.\n")
    with pytest.raises(SystemExit) as e:
        cli.main(["lint", str(bad)])
    assert e.value.code == 1
    out = capsys.readouterr().out
    assert "EmDashUsage" in out and "no-self-reference" in out
    with pytest.raises(SystemExit) as e:
        cli.main(["lint", str(good)])
    assert e.value.code == 0


def test_a_rate_limit_waits_longer_than_other_errors():
    from prose_teacher import llm
    assert llm.backoff(429, 0) >= 10 and llm.backoff(429, 2) > llm.backoff(429, 0)
    assert llm.backoff(500, 0) < 10


# ---- a local model --------------------------------------------------------------


def test_a_local_endpoint_needs_no_key_and_sends_no_openrouter_fields(monkeypatch):
    from prose_teacher import llm
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(auth, "stored_key", lambda: None)
    llm.configure("http://localhost:11434/v1")
    try:
        assert llm.client().base_url.host == "localhost"
        assert "provider" not in llm.extra_body(None)
    finally:
        llm.configure(None)
    assert llm.extra_body("low")["provider"]["zdr"] is True


def test_local_rewrite_asks_for_a_model(tmp_path: Path, capsys):
    f = tmp_path / "t.md"
    f.write_text("Hi there.\n")
    with pytest.raises(SystemExit) as e:
        cli.main(["rewrite", str(f), "--local"])
    assert e.value.code == 2 and "--writer" in capsys.readouterr().err
