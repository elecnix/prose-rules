"""Tests that need no network and no model."""

import subprocess
from pathlib import Path

import pytest

from prose_teacher import facts, lint, rules, judge
from prose_teacher.tools import Repo, ToolError


def test_rules_load_every_rule_with_a_test_and_an_example():
    loaded = rules.load()
    ids = [r.id for r in loaded]
    assert len(ids) == len(set(ids))
    assert "no-self-reference" in ids
    assert all(r.test and r.examples for r in loaded)


def test_writer_brief_is_one_line_per_rule():
    loaded = rules.load()
    assert len(rules.brief(loaded).splitlines()) == len(loaded)


def test_protected_items_cover_code_links_refs_paths_and_numbers():
    text = (
        "The worker sets `cancel_at_period_end` in tools/ci/run.sh, see #42 and "
        "https://example.com/a. It waits 300 ms.\n\n```\nmake test\n```\n"
    )
    got = facts.protected(text)
    assert {"cancel_at_period_end", "tools/ci/run.sh", "#42", "https://example.com/a", "300", "make test"} <= got


def test_and_or_is_not_a_path():
    assert "and/or" not in facts.protected("Read and/or write the row.")


def test_missing_reports_a_dropped_identifier_and_ignores_moved_whitespace():
    original = "The job reads `seat_cap` and waits 300 ms."
    assert facts.missing(original, "The job waits 300 ms and reads   `seat_cap`.") == []
    assert facts.missing(original, "The job waits and reads the cap.") == ["300", "seat_cap"]


def test_new_names_are_code_spans_the_original_lacks():
    assert facts.new_names("Uses `a`.", "Uses `a` and `b_c`.") == ["b_c"]


def test_lint_parse_reads_vale_lines():
    out = "/tmp/x/pr-body.md:3:9:ai-tells.OverusedVocabulary:AI vocabulary: 'delves'.\nprose-check: styles found\n"
    found = lint.parse(out)
    assert len(found) == 1
    assert (found[0].line, found[0].col, found[0].check) == (3, 9, "ai-tells.OverusedVocabulary")
    assert found[0].message == "AI vocabulary: 'delves'."


def test_judge_drops_a_quote_that_is_not_in_the_text_and_an_unknown_rule():
    text = "The worker writes the row and calls the provider."
    raw = [
        {"rule": "one-action-per-sentence", "quote": "writes the row and calls the provider", "fix": "split"},
        {"rule": "one-action-per-sentence", "quote": "invented words", "fix": "x"},
        {"rule": "not-a-rule", "quote": "The worker", "fix": "x"},
    ]
    kept = judge.keep_grounded(raw, text, {"one-action-per-sentence"})
    assert [v["quote"] for v in kept] == ["writes the row and calls the provider"]


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    git = ["git", "-C", str(tmp_path)]
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(git + ["config", "user.email", "t@example.com"], check=True)
    subprocess.run(git + ["config", "user.name", "t"], check=True)
    (tmp_path / "a.txt").write_text("alpha\n")
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-qm", "base"], check=True)
    base = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "b.py").write_text("def seat_cap():\n    return 3\n")
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-qm", "head"], check=True)
    head = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    return Repo(str(tmp_path / ".git"), base, head)


def test_repo_reads_the_head_tree_through_git(repo: Repo):
    assert "src/b.py" in repo.list_files()
    assert "1\tdef seat_cap():" in repo.read_file("src/b.py")
    assert "src/b.py:1:def seat_cap" in repo.grep("seat_cap")
    assert "+def seat_cap" in repo.diff()
    assert "src/b.py" in repo.changed_files()
    assert repo.contains("seat_cap") and not repo.contains("nowhere_name")


def test_repo_refuses_a_path_outside_the_tree(repo: Repo):
    with pytest.raises(ToolError):
        repo.read_file("../../etc/passwd")
    with pytest.raises(ToolError):
        repo.read_file("/etc/passwd")
