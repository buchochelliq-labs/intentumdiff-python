"""SQL for Databricks, Spark and Snowflake, as the package serves it (core #398 and #409)."""

from __future__ import annotations

import pytest

from intentumdiff import SemanticDiffer


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (
            "SELECT raw:a.b[1]::int FROM t;\n",
            "SELECT raw:a.b[2]::int FROM t;\n",
            "Update literal('1') -> literal('2')",
        ),
        (
            "OPTIMIZE t ZORDER BY (a);\n",
            "OPTIMIZE t ZORDER BY (b);\n",
            "Update identifier('a') -> identifier('b')",
        ),
        (
            "SELECT * FROM t VERSION AS OF 1;\n",
            "SELECT * FROM t VERSION AS OF 2;\n",
            "Update literal('1') -> literal('2')",
        ),
        (
            "SELECT a FROM t ORDER BY x;\n",
            "SELECT a FROM t ORDER BY y;\n",
            "Update identifier('x') -> identifier('y')",
        ),
    ],
)
def test_the_edit_is_one_precise_change(old: str, new: str, expected: str) -> None:
    diff = SemanticDiffer().diff_strings(old, new, "a.sql")

    assert [change.description for change in diff.changes] == [expected]
    assert diff.completeness == "complete"


def test_optional_words_are_equivalent() -> None:
    old = "SELECT a AS x FROM t INNER JOIN u ON t.i <> u.i ORDER BY a ASC;\n"
    new = "SELECT a x FROM t JOIN u ON t.i != u.i ORDER BY a;\n"
    diff = SemanticDiffer().diff_strings(old, new, "a.sql")

    assert diff.changes == []
    assert diff.completeness == "equivalent"
