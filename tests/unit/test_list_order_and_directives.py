"""List moves, tool comments and YAML nulls, as the package serves them.

Core #396, #397, #399 and #407.
"""

from __future__ import annotations

import pytest

from intentumdiff import SemanticDiffer


@pytest.mark.parametrize(
    ("filename", "old", "new", "expected"),
    [
        ("a.json", "[1, 2]\n", "[2, 1]\n", ["Move number('2') from position 2 to 1"]),
        (
            "a.json",
            '{"a": [1, 2], "b": 3}\n',
            '{"a": [2, 1], "b": 4}\n',
            [
                "Update number('3') -> number('4') in pair('b')",
                "Move number('2') from position 2 to 1",
            ],
        ),
        ("a.yaml", "- a\n- b\n", "- b\n- a\n", ["Move plain_scalar('b') from position 2 to 1"]),
        (
            "a.go",
            "//go:build linux\n\npackage a\n",
            "//go:build windows\n\npackage a\n",
            ["Update directive('//go:build linux') -> directive('//go:build windows')"],
        ),
    ],
)
def test_the_change_is_reported_once(
    filename: str, old: str, new: str, expected: list[str]
) -> None:
    diff = SemanticDiffer().diff_strings(old, new, filename)

    assert [change.description for change in diff.changes] == expected
    assert diff.completeness == "complete"


def test_an_inverted_preprocessor_condition_is_a_change() -> None:
    old = "#ifdef A\nint x;\n#endif\n"
    diff = SemanticDiffer().diff_strings(old, old.replace("#ifdef", "#ifndef"), "a.cpp")

    assert diff.has_semantic_changes
    assert not diff.is_style_only


@pytest.mark.parametrize("spelling", ["~", ""])
def test_yaml_null_spellings_are_equivalent(spelling: str) -> None:
    diff = SemanticDiffer().diff_strings("a: null\nb: 1\n", f"a: {spelling}\nb: 1\n", "a.yaml")

    assert diff.changes == []
    assert diff.completeness == "equivalent"
