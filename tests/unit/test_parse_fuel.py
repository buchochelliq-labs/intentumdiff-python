"""``SemanticDiffer.parse`` must handle ordinary file sizes on the default configuration."""

from __future__ import annotations

from intentumdiff import SemanticDiffer


def _source(functions: int) -> str:
    return "".join(
        f"def handler_{i}(rows, limit={i}):\n"
        f"    total = sum(row.value for row in rows if row.value > limit)\n"
        f"    return {{'total': total, 'limit': limit}}\n\n\n"
        for i in range(functions)
    )


def test_a_large_file_parses_on_the_default_budget() -> None:
    source = _source(300)
    assert len(source) > 40_000

    tree, language = SemanticDiffer().parse(source, "handlers.py")

    assert language == "python"
    assert sum(node.node_type == "function_definition" for node in tree.children) == 300
