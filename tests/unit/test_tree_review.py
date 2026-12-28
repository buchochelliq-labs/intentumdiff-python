"""Core's reviews without git (core #345), and the facts of a signature change (core #332)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from intentumdiff import ChangeType, CommitDiffer, DiffConfig, SemanticDiffer
from intentumdiff.plugins.registry import builtin_wasm_dir
from intentumdiff.rust_core import review_file_pairs, review_trees

_TABLE = 'table "users" {\n  column "id" {\n    type = uuid\n  }\n}\n'
_OTHER = 'table "orders" {\n  column "id" {\n    type = uuid\n  }\n}\n'


def _snapshots(root: Path) -> tuple[Path, Path]:
    """A MetaForge table that moved from a.mfl to b.mfl."""
    old, new = root / "old", root / "new"
    for folder, a, b in ((old, _OTHER + _TABLE, _OTHER.replace("orders", "items")),
                         (new, _OTHER, _OTHER.replace("orders", "items") + _TABLE)):
        folder.mkdir()
        (folder / "a.mfl").write_text(a, encoding="utf-8")
        (folder / "b.mfl").write_text(b, encoding="utf-8")
    return old, new


def test_two_folders_are_reviewed_as_one_change(tmp_path: Path) -> None:
    old, new = _snapshots(tmp_path)

    review = review_trees(str(old), str(new), wasm_dir=str(builtin_wasm_dir()))["commit_diff"]

    assert [diff["new_filename"] for diff in review["file_diffs"]] == ["a.mfl", "b.mfl"]
    moves = [(c["old_file"], c["new_file"]) for c in review["cross_file_changes"]]
    assert moves == [("a.mfl", "b.mfl")]


def test_listed_files_are_reviewed_under_the_names_given(tmp_path: Path) -> None:
    old, new = _snapshots(tmp_path)
    pairs = [
        {"new_path": "model/a.mfl", "old": str(old / "a.mfl"), "new": str(new / "a.mfl")},
        {"new_path": "model/c.mfl", "old": None, "new": str(new / "b.mfl")},
    ]

    review = review_file_pairs(pairs, str(tmp_path), wasm_dir=str(builtin_wasm_dir()))["commit_diff"]

    assert [diff["new_filename"] for diff in review["file_diffs"]] == ["model/a.mfl", "model/c.mfl"]


def test_a_core_failure_is_raised(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="review_trees"):
        review_trees(str(tmp_path / "none"), str(tmp_path), wasm_dir=str(builtin_wasm_dir()))


def test_a_commit_review_finds_a_metaforge_table_that_moved(tmp_path: Path) -> None:
    old, new = _snapshots(tmp_path)
    git = ["git", "-C", str(old), "-c", "user.name=T", "-c", "user.email=t@example.invalid"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "before"]):
        subprocess.run([*git, *args], check=True, capture_output=True)
    for name in ("a.mfl", "b.mfl"):
        (old / name).write_text((new / name).read_text(encoding="utf-8"), encoding="utf-8")

    commit = CommitDiffer(DiffConfig()).diff_commit(str(old), "HEAD", "")

    assert [(c.change_type, c.old_file, c.new_file) for c in commit.cross_file_changes] == [
        (ChangeType.MOVE_TO_MODULE, "a.mfl", "b.mfl")
    ]


def test_a_change_carries_the_facts_that_changed() -> None:
    old = "def fetch(limit, page=1):\n    return limit\n"
    differ = SemanticDiffer()

    def delta(new: str) -> dict[str, tuple[object, object]]:
        change = differ.diff_strings(old, new, "f.py").changes[0]
        assert change.fact_delta is not None
        return {fact["kind"]: (fact["from"], fact["to"]) for fact in change.fact_delta}

    optional = delta("def fetch(limit, page=1, offset=0):\n    return limit\n")
    required = delta("def fetch(limit, page=1, *, offset):\n    return limit\n")

    assert optional["param_count"] == required["param_count"] == (2, 3)
    assert optional["default_count"] == (1, 2)
    assert "default_count" not in required
