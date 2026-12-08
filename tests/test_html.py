"""HTML pages: the prose blocks go out as a Markdown projection and come back into the page."""

import re
from pathlib import Path

import pytest

from prosepass import cli, facts, lint
from prosepass.htmldoc import HtmlDoc

PAGE = """<!DOCTYPE html>
<html><head><title>Widget notes</title><style>p { color: red; }</style></head>
<body>
<main>
<h1>Widget notes</h1>
<!-- vale ai-tells.Example = NO -->
<p class="lead" id="intro">The widget  reads the
config at start, and it calls <code>load_config</code>.</p>
<!-- vale ai-tells.Example = YES -->
<ul><li>First item, with a <a href="https://example.com/a" target="_blank">link</a>.</li><li><code>only_code</code></li></ul>
<table><tr><th>Name</th><th>Meaning</th></tr><tr><td>Cache</td><td>A store that keeps recent results.</td></tr></table>
<pre>Text in a pre block stays.</pre>
<svg><text>Label in a drawing</text></svg>
<div class="note"><p>Nested paragraph in a div.</p></div>
</main>
</body></html>
"""


def doc() -> HtmlDoc:
    return HtmlDoc.parse(PAGE, id="page.html")


def test_projection_holds_each_prose_block_with_a_marker():
    d = doc()
    text = d.draft
    assert "<!-- b0 h1 -->\n# Widget notes" in text
    assert "The widget reads the config at start, and it calls <code>load_config</code>." in text
    assert '- First item, with a <a href="https://example.com/a" target="_blank">link</a>.' in text
    assert "- A store that keeps recent results." in text
    assert "Nested paragraph in a div." in text
    assert "<!-- vale ai-tells.Example = NO -->" in text


def test_projection_skips_code_drawings_styles_and_blocks_without_words():
    text = doc().draft
    for absent in ("Text in a pre block", "Label in a drawing", "color: red", "only_code", "<title>"):
        assert absent not in text


def test_unchanged_projection_gives_back_the_page_byte_for_byte():
    d = doc()
    assert d.assemble(d.draft) == PAGE


def test_a_rewritten_block_replaces_only_its_inner_html():
    d = doc()
    new = d.draft.replace("The widget reads the config at start, and it calls <code>load_config</code>.", "At start, the widget calls <code>load_config</code> to read the config.")
    out = d.assemble(new)
    assert '<p class="lead" id="intro">At start, the widget calls <code>load_config</code> to read the config.</p>' in out
    assert out.replace("At start, the widget calls <code>load_config</code> to read the config.", "") == PAGE.replace("The widget  reads the\nconfig at start, and it calls <code>load_config</code>.", "")


def test_a_split_paragraph_becomes_two_elements_and_the_copy_drops_the_id():
    d = doc()
    new = d.draft.replace("The widget reads the config at start, and it calls <code>load_config</code>.", "The widget reads the config at start.\n\nThen it calls <code>load_config</code>.")
    out = d.assemble(new)
    assert '<p class="lead" id="intro">The widget reads the config at start.</p>\n<p class="lead">Then it calls <code>load_config</code>.</p>' in out


def test_a_split_heading_or_cell_stays_one_element():
    d = doc()
    new = d.draft.replace("- A store that keeps recent results.", "- A store.\n\nIt keeps recent results.")
    assert "<td>A store. It keeps recent results.</td>" in d.assemble(new)


def test_markdown_the_writer_adds_turns_into_tags():
    d = doc()
    new = d.draft.replace("# Widget notes", "# The `widget` notes")
    assert "<h1>The <code>widget</code> notes</h1>" in d.assemble(new)


def test_a_lost_marker_vale_comment_or_inline_code_counts_as_a_lost_fact():
    d = doc()
    draft = d.draft
    assert "<!-- b2 li -->" in facts.missing(draft, draft.replace("<!-- b2 li -->\n", ""))
    assert "<!-- vale ai-tells.Example = NO -->" in facts.missing(draft, draft.replace("<!-- vale ai-tells.Example = NO -->", ""))
    assert "load_config" in facts.missing(draft, draft.replace("<code>load_config</code>", "the loader"))
    assert "https://example.com/a" in facts.missing(draft, draft.replace('href="https://example.com/a"', 'href="#"'))
    assert facts.missing(draft, draft) == []


def test_new_inline_code_counts_as_a_new_name():
    assert facts.new_names("Calls <code>a</code>.", "Calls <code>a</code> and <code>b_c</code>.") == ["b_c"]


def test_a_projection_position_maps_back_to_the_page():
    d = doc()
    lines = d.draft.splitlines()
    n = next(i for i, l in enumerate(lines, 1) if l.startswith("The widget reads"))
    assert d.locate(n, lines[n - 1].index("config") + 1) == (8, 1)
    assert d.locate(n, 1) == (7, 28)
    assert d.locate(1, 1) is None


def test_local_doc_reads_an_html_file_as_a_page(tmp_path: Path):
    f = tmp_path / "page.html"
    f.write_text(PAGE)
    d = cli.local_doc(str(f), repo=None, base=None, kind="document", title="", no_code=True)
    assert isinstance(d, HtmlDoc) and d.assemble(d.draft) == PAGE


@pytest.mark.skipif(lint.vale_binary() is None, reason="vale is not installed")
def test_the_projection_lints_like_markdown_and_markers_are_invisible():
    d = HtmlDoc.parse("<html><body><p>The cache is fast — and robust.</p><p>The worker reads the row.</p></body></html>", id="x.html")
    checks = {f.check.rsplit(".", 1)[-1] for f in lint.lint(d.draft)}
    assert checks == {"EmDashUsage", "OverusedVocabulary"}


@pytest.mark.skipif(lint.vale_binary() is None, reason="vale is not installed")
def test_lint_command_reads_html(tmp_path: Path, capsys):
    f = tmp_path / "bad.html"
    f.write_text("<html><body><p>The cache is fast — and robust.</p></body></html>")
    with pytest.raises(SystemExit) as e:
        cli.main(["lint", str(f)])
    assert e.value.code == 1
    assert re.search(r"bad\.html:1:\d+: ai-tells\.EmDashUsage", capsys.readouterr().out)
