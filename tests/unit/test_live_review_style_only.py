"""A formatting-only Python file must not fail the whole live-server workspace review.

0.0.3b5 (core 05bbdab) answered ``{"op": "review"}`` with ``native_review_uncertified:
working tree: Rust batch did not complete every file`` whenever any changed Python file
had only a formatting change: the certified Rust batch proves such a file style-only and
declines it, and the core commit review did not serve that proof. The fix is in core's
``live_handle_review_impl``. These tests drive the real ``live-server --stdio`` against
the bundled engine, as the VS Code extension does, and pin the binding to a core that
carries the fix.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

FORMATTED_OLD = "def f(a,b):\n    return a+b\n"
FORMATTED_NEW = "def f(a, b):\n    return a + b\n"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "T")
    (tmp_path / "m.py").write_text(FORMATTED_OLD, encoding="utf-8")
    (tmp_path / "other.py").write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def _live_review(repo: Path) -> dict:
    request = json.dumps({"op": "review", "seq": 1, "old_ref": "HEAD"}) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "intentumdiff", "live-server", "--stdio"],
        cwd=repo,
        input=request,
        capture_output=True,
        text=True,
        timeout=300,
    )
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    reviews = [r for r in responses if r.get("op") == "review"]
    assert len(reviews) == 1, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    return reviews[0]


def _by_name(review: dict) -> dict[str, dict]:
    return {d["new_filename"] or d["old_filename"]: d for d in review["commit_diff"]["file_diffs"]}


def _assert_style_only(diff: dict) -> None:
    assert diff["is_style_only"] is True, diff
    assert diff["is_fallback"] is False, diff
    assert diff["parse_errors"] == [], diff
    assert "generic.style_only_shortcut.source_equivalence" in json.dumps(diff), diff


def test_formatting_only_file_does_not_fail_workspace_review(repo: Path) -> None:
    (repo / "m.py").write_text(FORMATTED_NEW, encoding="utf-8")
    review = _live_review(repo)
    assert review["ok"] is True, review
    files = _by_name(review)
    assert set(files) == {"m.py"}, review
    _assert_style_only(files["m.py"])


def test_mixed_workspace_reviews_formatting_only_and_real_change(repo: Path) -> None:
    (repo / "m.py").write_text(FORMATTED_NEW, encoding="utf-8")
    (repo / "other.py").write_text("x = 2\n", encoding="utf-8")
    review = _live_review(repo)
    assert review["ok"] is True, review
    files = _by_name(review)
    assert set(files) == {"m.py", "other.py"}, review
    _assert_style_only(files["m.py"])
    assert files["other.py"]["is_style_only"] is False, files["other.py"]
    assert files["other.py"]["changes"], files["other.py"]
