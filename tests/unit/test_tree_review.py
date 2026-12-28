"""Core's reviews without git (core #345), and the facts of a signature change (core #332)."""

from __future__ import annotations

import json
import subprocess
import sys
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

    answer = review_file_pairs(pairs, str(tmp_path), wasm_dir=str(builtin_wasm_dir()))
    review = answer["commit_diff"]

    assert [diff["new_filename"] for diff in review["file_diffs"]] == ["model/a.mfl", "model/c.mfl"]


def _cli(folder: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "intentumdiff", "--no-banner", *args],
        cwd=folder, input=stdin, capture_output=True, text=True, encoding="utf-8",
    )


def test_the_commands_print_what_core_prints(tmp_path: Path) -> None:
    _, new = _snapshots(tmp_path)
    (new / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0")
    pairs = [
        {"old_path": name, "new_path": name, "old": f"old/{name}", "new": f"new/{name}"}
        for name in ("a.mfl", "b.mfl")
    ]
    (tmp_path / "list.json").write_text(json.dumps(pairs), encoding="utf-8")

    tree = _cli(tmp_path, "tree", "old", "new")

    assert tree.returncode == 0, tree.stderr
    lines = tree.stdout.splitlines()
    assert lines[0].startswith("a.mfl: ") and lines[1].startswith("b.mfl: ")
    assert lines[2].startswith("2 file(s), ") and lines[2].endswith(", 1 cross-file change(s)")
    assert "not reviewed, not a text file: logo.png" in tree.stderr.splitlines()
    assert _cli(tmp_path, "pairs", "list.json").stdout == tree.stdout
    assert _cli(tmp_path, "pairs", stdin=json.dumps(pairs)).stdout == tree.stdout
    review = json.loads(_cli(tmp_path, "tree", "old", "new", "--json").stdout)
    assert len(review["cross_file_changes"]) == 1


def test_a_command_that_fails_says_why(tmp_path: Path) -> None:
    for args, stdin, reason in (
        (["tree", ".", "nowhere"], "", "nowhere"),
        (["pairs"], "{}", "invalid list of file pairs"),
        (["pairs"], "not JSON", "Expecting value"),
        (["pairs", "nowhere.json"], "", "nowhere.json"),
    ):
        done = _cli(tmp_path, *args, stdin=stdin)
        assert (done.returncode, done.stdout) == (1, ""), args
        assert reason in " ".join(done.stderr.split()), done.stderr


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


def test_a_type_ignore_that_a_formatter_lost_is_reported() -> None:
    old = "x: int = f('a')  # type: ignore\n"
    new = 'x: int = f(\n    "a"\n)\n'

    diff = SemanticDiffer().diff_strings(old, new, "a.py")

    assert [change.description for change in diff.changes] == [
        "Delete check_directive('# type: ignore')"
    ]
