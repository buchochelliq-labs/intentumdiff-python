"""``rust_core.impact_review`` passes core's impact graph for a Git change through unchanged."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from intentumdiff.rust_core import impact_review


def _git(repo: Path, *args: str) -> None:
    identity = ["-c", "user.name=T", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "-C", str(repo), *identity, *args], check=True, capture_output=True)


def test_a_deleted_function_is_followed_to_a_file_the_change_did_not_touch(tmp_path: Path) -> None:
    (tmp_path / "price.py").write_text("def total(rows):\n    return sum(rows)\n", encoding="utf-8")
    (tmp_path / "app.py").write_text(
        "from price import total\n\n\ndef bill():\n    return total([1])\n", encoding="utf-8"
    )
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "before")
    (tmp_path / "price.py").write_text("RATE = 1\n", encoding="utf-8")

    graph = impact_review(str(tmp_path), "HEAD", "")

    assert graph["kind"] == "impact_graph"
    assert [(e["affected"], e["reason"], e["lines"]) for e in graph["edges"]] == [
        ("app.py::", "import_statement", [0]),
        ("app.py::bill", "import", [4]),
    ]


def test_typescript_is_followed(tmp_path: Path) -> None:
    price = tmp_path / "price.ts"
    price.write_text("export function total(rows: number[]) {}\n", encoding="utf-8")
    (tmp_path / "App.tsx").write_text(
        'import { total } from "./price";\n\nexport const Bill = () => <p>{total([1])}</p>;\n',
        encoding="utf-8",
    )
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "before")
    price.write_text("export function total(rows: number[], tax: number) {}\n", encoding="utf-8")

    graph = impact_review(str(tmp_path), "HEAD", "")

    assert [(e["used"], e["affected"], e["lines"]) for e in graph["edges"]] == [
        ("price.ts::total", "App.tsx::Bill", [2]),
    ]
    assert graph["other_languages"] == []


def test_a_core_failure_is_raised(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="impact_review"):
        impact_review(str(tmp_path), "HEAD", "")
