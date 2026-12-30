"""Nothing in the name of a ``.sql`` file says which database it is for: core reads the text."""

import pytest

from intentumdiff import DiffConfig, SemanticDiffer

# A parser sees only the first 2,048 characters when it is chosen by name.
HEADER = "-- A line of the licence of this script.\n" * 60
MODEL = "select a from {{ ref('x') }}\n"
TRANSACT = (
    "CREATE PROCEDURE dbo.p @id int AS\nBEGIN TRY\n  DECLARE @n int = 1;\n"
    "  SELECT a FROM t WITH (NOLOCK) WHERE b = @n;\nEND TRY\nBEGIN CATCH\n  THROW;\nEND CATCH\nGO\n"
)
ORACLE = "set define off\nDECLARE\n  n NUMBER := 1;\nBEGIN\n  p(n + 1);\nEND;\n/\n"


@pytest.mark.parametrize("header", ["", HEADER], ids=["short", "long header"])
@pytest.mark.parametrize("diagnostics", [False, True])
@pytest.mark.parametrize("language, old, new", [
    ("dbt-sql", MODEL, MODEL.replace("'x'", "'y'")),
    ("tsql", TRANSACT, TRANSACT.replace("= 1", "= 2")),
    ("plsql", ORACLE, ORACLE.replace("+ 1", "+ 2")),
    ("sql", "select a from b;\n", "select c from b;\n"),
])
def test_a_sql_file_goes_to_the_parser_of_its_dialect(header, diagnostics, language, old, new):
    differ = SemanticDiffer(DiffConfig(diagnostics=diagnostics))
    diff = differ.diff_strings(header + old, header + new, "a.sql")
    assert diff.language == language
    assert len(diff.changes) == 1 and not diff.parse_errors


def test_the_language_that_the_caller_names_stands():
    diff = SemanticDiffer().diff_strings(
        TRANSACT, TRANSACT.replace("= 1", "= 2"), "a.sql", language_hint="sql")
    assert diff.language == "sql"
    diff = SemanticDiffer(DiffConfig(allowed_plugins=["sql"])).diff_strings(
        TRANSACT, TRANSACT.replace("= 1", "= 2"), "a.sql")
    assert diff.language == "sql"
