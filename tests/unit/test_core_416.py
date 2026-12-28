"""What core #416 brings, through the public API."""
import pytest

from intentumdiff import SemanticDiffer


@pytest.fixture(scope="module")
def differ() -> SemanticDiffer:
    return SemanticDiffer()


def test_an_added_graphql_field_is_reported_once(differ):
    old, new = "type User {\n  id: ID!\n}\n", "type User {\n  id: ID!\n  name: String\n}\n"
    diff = differ.diff_strings(old, new, "schema.graphql")
    assert [change.change_type.name for change in diff.changes] == ["ADDITION"], diff.changes


def test_tsql_spellings_that_mean_the_same_are_not_a_change(differ):
    old = "SELECT a.Id FROM dbo.A AS a INNER JOIN dbo.B AS b ON a.Id = b.Id WHERE a.Id <> 1;\nGO\n"
    same = old.replace("INNER JOIN", "JOIN").replace("<>", "!=")
    assert not differ.diff_strings(old, same, "q.tsql").has_semantic_changes
    assert differ.diff_strings(old, old.replace("INNER", "LEFT"), "q.tsql").has_semantic_changes


def test_a_review_says_how_well_its_language_is_measured(differ):
    support = differ.diff_strings("x = 1\n", "x = 2\n", "a.py").metadata["language_support"]
    assert support["level"] == "measured"
    assert support["real_changes"]["executed"] >= 10
    # The parser was not used, so the numbers of the language do not apply.
    unread = differ.diff_strings("def f(", "def g(", "a.py")
    assert unread.metadata["language_support"] == {"level": "text_comparison"}
