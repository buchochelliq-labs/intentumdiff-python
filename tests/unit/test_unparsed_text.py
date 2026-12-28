"""Text that a parser gives no node, as the package serves it (core #415, registry #41)."""

from __future__ import annotations

import pytest

from intentumdiff import SemanticDiffer


def _diff(old: str, new: str, filename: str):
    return SemanticDiffer().diff_strings(old, new, filename)


@pytest.mark.parametrize(
    ("filename", "old", "new", "description"),
    [
        (
            "a.mfl",
            'entity "A" {\n}\n',
            'dimension "A" {\n}\n',
            "Change 'entity' to 'dimension' in block('A')",
        ),
        ("a.kt", "val a = 1\n", "val a = 2\n", "Change '1' to '2' in property_declaration('a')"),
        (
            "Dockerfile",
            "FROM a\nEXPOSE 3000\n",
            "FROM a\nEXPOSE 7000\n",
            "Change '3000' to '7000' in expose_instruction('EXPOSE')",
        ),
        ("a.dax", "M = SUM(T[a]) + 1\n", "M = SUM(T[a]) + 2\n",
     "Update measure_expression('SUM(T[a]) + 1') -> measure_expression('SUM(T[a]) + 2')"),
    ],
)
def test_an_edit_is_reported_once(filename: str, old: str, new: str, description: str) -> None:
    diff = _diff(old, new, filename)
    assert diff.has_semantic_changes
    assert [change.description for change in diff.changes] == [description]


@pytest.mark.parametrize(
    ("filename", "old", "new"),
    [
        ("a.mfl", 'entity "A" {\n}\n', '// c\nentity   "A" {\n\n}\n'),
        ("a.kt", "val a = 1\n", "val a  =  1; // c\n"),
        ("Dockerfile", "from a as b\n", "FROM a AS b\n"),
        ("CMakeLists.txt", "MESSAGE(a)\n", "message(a)\n"),
    ],
)
def test_layout_comments_and_letter_case_are_not_changes(filename: str, old: str, new: str) -> None:
    assert not _diff(old, new, filename).has_semantic_changes
