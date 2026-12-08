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


from prose_teacher.golden import Case
from prose_teacher import pipeline


@pytest.mark.parametrize(
    "tail",
    [
        "— [gleaming-sheep-49](https://github.com/elecnix/pi-agent-name) 🤖",
        "— rainy-mule-55 🤖",
        "[zealous-ocelot-91](https://github.com/elecnix/pi-agent-name) 🤖",
        "🤖 Generated with [Claude Code](https://claude.com/claude-code)\n\nSigned by Claude (Opus 5.5) for the operator",
        "Signed: quota-c agent\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)",
    ],
)
def test_case_sets_aside_every_signature_form(tail):
    c = Case("x", "o/r", 1, "t", f"From: someone\n\nThe body.\n\n{tail}\n", "", "", "")
    assert c.draft == "The body."
    assert c.assemble("New body.").startswith("From: someone\n\nNew body.\n\n")


def _ev(**kw):
    base = {"score": 0, "lint": [], "rules": [], "missing": [], "unverified": [], "chars": 10, "cap": 20, "over": 0}
    base.update(kw)
    return base


def test_gate_needs_a_clean_linter_kept_facts_and_the_cap():
    assert pipeline.passes_gate(_ev(rules=[{"rule": "x"}]))
    assert not pipeline.passes_gate(_ev(lint=[{"check": "x"}]))
    assert not pipeline.passes_gate(_ev(missing=["300"]))
    assert not pipeline.passes_gate(_ev(unverified=["a_b"]))
    assert not pipeline.passes_gate(_ev(over=3))


def test_a_version_that_passes_the_gate_beats_a_lower_score_that_does_not():
    gated = {"eval": _ev(score=4, rules=[1, 2, 3, 4])}
    ungated = {"eval": _ev(score=1, lint=[1])}
    assert pipeline.better(gated, ungated)
    assert not pipeline.better(ungated, gated)


from prose_teacher import hints


def test_hint_names_the_repeated_opening_word_and_its_sentences():
    text = "## Why\n\nThe hub polls. The daemon waits for the budget. The cache keeps rows. One run ends here now. The worker exits. Each call costs one point.\n"
    got = hints.section_hints(text)
    assert "SentenceStartRepetition" in got
    hint = got["SentenceStartRepetition"][0]
    assert '"the"' in hint and "4 of 6" in hint and "The hub polls" in hint


def test_hint_reports_uniform_sentence_lengths():
    s = "The worker reads one row from the table and writes the result back to the cache for later. "
    text = "Intro\n\n" + s * 5
    got = hints.section_hints(text)
    assert "SentenceLengthVariance" in got
    assert "19, 18, 18, 18, 18" in got["SentenceLengthVariance"][0]


def test_no_hint_for_a_varied_section():
    text = "## A\n\nThe hub polls every minute while the budget lasts. It stops. A daemon on another machine shares the same budget and slows down with it."
    assert hints.section_hints(text) == {}


def test_cascade_stops_at_the_first_writer_that_passes_the_gate(monkeypatch):
    calls = []

    def fake_teach(case, ledger, judge, model, **kw):
        calls.append(model)
        ok = model == "b"
        return {"case": case.id, "system": "teacher", "model": model, "text": model, "gate": ok,
                "eval": _ev(lint=[] if ok else [{"check": "x"}]), "seconds": 1.0, "history": []}

    monkeypatch.setattr(pipeline, "teach", fake_teach)
    case = Case("x", "o/r", 1, "t", "body", "", "", "")
    got = pipeline.cascade(case, None, None, ["a", "b", "c"])
    assert calls == ["a", "b"]
    assert got["model"] == "b" and got["gate"] and got["attempts"] == ["a", "b"] and got["seconds"] == 2.0


def test_cascade_returns_the_best_attempt_when_none_passes(monkeypatch):
    def fake_teach(case, ledger, judge, model, **kw):
        n = {"a": 3, "b": 1}[model]
        return {"case": case.id, "model": model, "text": model, "gate": False, "eval": _ev(score=n, lint=[1] * n), "seconds": 1.0, "history": []}

    monkeypatch.setattr(pipeline, "teach", fake_teach)
    got = pipeline.cascade(Case("x", "o/r", 1, "t", "body", "", "", ""), None, None, ["a", "b"])
    assert got["model"] == "b" and not got["gate"]


def test_self_reference_finds_the_phrases_the_rule_lists_outside_code():
    text = "This PR adds a check. The check's run on this pull request proves it. `this change` is code. This section explains."
    assert facts.self_references(text) == ["This PR", "this pull request", "This section"]


def test_gate_refuses_a_self_reference():
    assert not pipeline.passes_gate(_ev(self_refs=["this PR"]))


def test_length_hint_names_an_edit_that_clears_the_threshold():
    sentences = [
        "Each phrase now records which kind of evidence denies it and the checker reads that kind before it drops a finding",
        "The checker keeps a finding that names a helper",
        "A finding that names a call site is kept when the definition is absent from the file",
        "The new field is filled for every phrase in the table and read by the checker at the end",
        "The tests cover each shape with one phrase and one finding and they failed before the change was made",
    ]
    text = "Intro line.\n\n" + ". ".join(sentences) + "."
    hint = hints.section_hints(text)["SentenceLengthVariance"][0]
    assert "Any one of these edits clears it" in hint
    assert "join" in hint or "split" in hint


def test_suggested_edit_really_clears_the_threshold():
    lengths = [20, 9, 15, 17, 20]
    for new in hints.length_fixes(lengths, 0.30):
        assert hints._cv(new[1]) >= 0.30


def test_no_suggested_join_breaks_the_sentence_length_budget():
    for (kind, i), new in hints.length_fixes([20, 9, 15, 17, 20], 0.30):
        assert kind != "join" or max(new) <= 25


class _Guard:
    def __init__(self, verdicts):
        self.verdicts = verdicts

    def prefer(self, x, y):
        return self.verdicts[x]


def test_cascade_escalates_when_the_guard_prefers_the_draft(monkeypatch):
    def fake_teach(case, ledger, judge, model, **kw):
        return {"case": case.id, "model": model, "text": model, "gate": True, "eval": _ev(), "seconds": 1.0, "history": []}

    monkeypatch.setattr(pipeline, "teach", fake_teach)
    case = Case("x", "o/r", 1, "t", "body", "", "", "")
    got = pipeline.cascade(case, None, None, ["a", "b"], guard=_Guard({"a": -1, "b": 0}))
    assert got["model"] == "b" and got["attempts"] == ["a", "b"] and got["guard"] == 0 and got["gate"]


def test_a_text_the_guard_rejects_does_not_pass(monkeypatch):
    def fake_teach(case, ledger, judge, model, **kw):
        return {"case": case.id, "model": model, "text": model, "gate": True, "eval": _ev(), "seconds": 1.0, "history": []}

    monkeypatch.setattr(pipeline, "teach", fake_teach)
    got = pipeline.cascade(Case("x", "o/r", 1, "t", "body", "", "", ""), None, None, ["a"], guard=_Guard({"a": -1}))
    assert not got["gate"] and got["guard"] == -1
