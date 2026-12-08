from prose_teacher import sidebyside as sb


def test_units_split_sentences_and_keep_blocks_whole():
    text = "## Why\n\nThe hub polls. It waits for `a.b`. Done!\n\n- one item. Two.\n\n```\nx = 1\n```\n\n| a | b |\n| - | - |\n| 1 | 2 |"
    got = [(u.kind, u.text) for u in sb.units(text)]
    assert got == [
        ("heading", "## Why"),
        ("sentence", "The hub polls."),
        ("sentence", "It waits for `a.b`."),
        ("sentence", "Done!"),
        ("item", "- one item."),
        ("sentence", "Two."),
        ("code", "```\nx = 1\n```"),
        ("table", "| a | b |\n| - | - |\n| 1 | 2 |"),
    ]


def test_align_pairs_a_split_sentence_with_both_halves():
    left = sb.units("The worker writes the row and calls the provider unless the lease is held. Then it stops.")
    right = sb.units("The worker writes the row. It calls the provider unless the lease is held. Then it stops.")
    rows = sb.align(left, right)
    assert [(len(a), len(b)) for a, b in rows] == [(1, 2), (1, 1)]


def test_align_shows_an_added_and_a_removed_sentence():
    left = sb.units("Alpha beta gamma. Removed entirely here. Delta epsilon zeta.")
    right = sb.units("Alpha beta gamma. Delta epsilon zeta. A brand new closing line.")
    rows = sb.align(left, right)
    assert [(len(a), len(b)) for a, b in rows] == [(1, 1), (1, 0), (1, 1), (0, 1)]


def test_word_diff_marks_removed_and_added_words():
    old, new = sb.word_diff("The job reads the row.", "The worker reads the row.")
    assert "<del>job</del>" in old and "<ins>worker</ins>" in new
    assert "<del>" not in new and "<ins>" not in old


def test_code_spans_render_and_escape():
    old, _ = sb.word_diff("Set `a<b` now.", "Set `a<b` now.")
    assert "<code>a&lt;b</code>" in old


def test_a_code_span_with_spaces_after_punctuation_renders_as_one_chip():
    old, _ = sb.word_diff("Cost (`rateLimit { cost }`, one call).", "Cost (`rateLimit { cost }`, one call).")
    assert "<code>rateLimit { cost }</code>" in old and "`" not in old


def test_an_empty_side_is_marked_so_a_phone_can_hide_it():
    _, row = sb.render_row([], sb.units("A new sentence here."))
    assert 'class="cell before empty"' in row
