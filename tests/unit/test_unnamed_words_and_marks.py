"""Words and marks a grammar does not name, as the package serves them (core #401)."""

from __future__ import annotations

import pytest

from intentumdiff import SemanticDiffer


@pytest.mark.parametrize(
    ("filename", "old", "new"),
    [
        ("a.ts", "class A { readonly a = 1; }\n", "class A { a = 1; }\n"),
        ("a.ts", "interface A { key?: string }\n", "interface A { key: string }\n"),
        ("a.js", "let a = 1;\n", "const a = 1;\n"),
        ("a.c", "unsigned int a = 1;\n", "signed int a = 1;\n"),
        ("a.cpp", "void f(int *a) { delete[] a; }\n", "void f(int *a) { delete a; }\n"),
        ("a.yaml", "run: | # note\n  make\n", "run: | # note\n  make all\n"),
    ],
)
def test_the_edit_is_a_semantic_change(filename: str, old: str, new: str) -> None:
    diff = SemanticDiffer().diff_strings(old, new, filename)

    assert diff.has_semantic_changes
    assert diff.completeness == "complete"


@pytest.mark.parametrize(
    ("filename", "old", "new"),
    [
        ("a.c", "#define A 1 // one\n", "#define A 1 // two\n"),
        ("a.yaml", "run: | # one\n  make\n", "run: | # two\n  make\n"),
        ("a.yaml", "a: b\n  c\n", "a: b  \n    c\n"),
    ],
)
def test_a_comment_or_layout_is_not_a_change(filename: str, old: str, new: str) -> None:
    diff = SemanticDiffer().diff_strings(old, new, filename)

    assert not diff.has_semantic_changes
    assert diff.completeness == "equivalent"
