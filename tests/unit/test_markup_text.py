"""Text in HTML and JSX, as the package serves it (core #414, registry #40)."""

from __future__ import annotations

import pytest

from intentumdiff import SemanticDiffer


@pytest.mark.parametrize(
    ("filename", "old", "new", "old_text", "new_text"),
    [
        ("a.html", "<p>Hi <b>x</b></p>\n", "<p>Bye <b>x</b></p>\n", "Hi", "Bye"),
        ("a.html", "<p><b>x</b> now</p>\n", "<p><b>x</b> later</p>\n", "now", "later"),
        ("a.html", "<option>a<option>b\n", "<option>z<option>b\n", "a", "z"),
        ("a.html", "<p>a</p>\n<script>x\n", "<p>a</p>\n<script>y\n", "x", "y"),
        ("a.tsx", "x = <p>\n  hi\n</p>;\n", "x = <p>\n    ho\n</p>;\n", "hi", "ho"),
    ],
)
def test_a_text_edit_is_one_change(
    filename: str, old: str, new: str, old_text: str, new_text: str
) -> None:
    diff = SemanticDiffer().diff_strings(old, new, filename)

    assert [(c.old_node.label, c.new_node.label) for c in diff.changes] == [(old_text, new_text)]
    assert diff.completeness == "complete"


def test_an_attribute_of_an_unclosed_script_is_a_change() -> None:
    diff = SemanticDiffer().diff_strings('<script src="a.js">\n', '<script src="b.js">\n', "a.html")

    assert [c.new_node.label for c in diff.changes] == ["src=b.js"]


@pytest.mark.parametrize(
    ("filename", "old", "new"),
    [
        ("a.html", "<div>a <b>x</b></div>\n", "<div>\n  a\n  <b>x</b>\n</div>\n"),
        ("a.html", "<p>a</p>\n", "<P>a</P>\n"),
        ("a.html", '<b id="1" class="2">x</b>\n', '<b class="2" id="1">x</b>\n'),
        ("a.tsx", "x = <p>hi there</p>;\n", "x = <p>\n  hi\n  there\n</p>;\n"),
    ],
)
def test_layout_and_tag_spelling_are_not_changes(filename: str, old: str, new: str) -> None:
    diff = SemanticDiffer().diff_strings(old, new, filename)

    assert not diff.has_semantic_changes
    assert diff.completeness == "equivalent"
