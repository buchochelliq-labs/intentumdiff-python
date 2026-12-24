"""``intentumdiff impact`` passes core's graph for a Git change through to the terminal."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest


def _git(repo: Path, *args: str) -> None:
    identity = ["-c", "user.name=T", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "-C", str(repo), *identity, *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "price.py").write_text("def total(rows):\n    return sum(rows)\n", encoding="utf-8")
    (tmp_path / "app.py").write_text(
        "from price import total\n\n\ndef bill():\n    return total([1])\n\n\n"
        "def send():\n    return bill()\n",
        encoding="utf-8",
    )
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "before")
    (tmp_path / "price.py").write_text("RATE = 1\n", encoding="utf-8")
    return tmp_path


def _impact(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "intentumdiff", "--no-banner", "impact", "--repo", str(repo)]
    return subprocess.run([*command, *args], capture_output=True, text=True, encoding="utf-8")


def test_the_working_tree_is_followed_to_a_file_it_did_not_touch(repo: Path) -> None:
    done = _impact(repo)

    assert done.returncode == 0, done.stderr
    lines = [line.rstrip() for line in done.stdout.splitlines()]
    assert lines[:3] == [
        "total deleted  price.py",
        "  app.py:1  import will fail",
        "  app.py:5  used in bill",
    ]


def test_a_commit_is_compared_with_its_parent(repo: Path) -> None:
    _git(repo, "commit", "-qam", "after")

    graph = json.loads(_impact(repo, "--new", "HEAD", "--format", "json").stdout)

    assert graph["kind"] == "impact_graph"
    assert [edge["affected"] for edge in graph["edges"]] == ["app.py::", "app.py::bill"]
    assert json.loads(_impact(repo, "--format", "json").stdout)["edges"] == []


def test_a_renamed_method_is_followed_through_a_loop(tmp_path: Path) -> None:
    (tmp_path / "shop.py").write_text(
        "class Item:\n    def cost(self):\n        return 1\n\n\n"
        "def bill(items: list[Item]):\n    return sum(item.cost() for item in items)\n",
        encoding="utf-8",
    )
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "before")
    source = (tmp_path / "shop.py").read_text(encoding="utf-8")
    (tmp_path / "shop.py").write_text(source.replace("def cost", "def price"), encoding="utf-8")

    lines = [line.rstrip() for line in _impact(tmp_path).stdout.splitlines()]

    assert lines[:2] == [
        "Item.cost renamed to Item.price  shop.py",
        "  shop.py:7  used in bill",
    ]


def test_an_unknown_ref_fails(repo: Path) -> None:
    done = _impact(repo, "--old", "nowhere")

    assert done.returncode == 1
    assert "Impact analysis failed" in done.stderr


def test_depth_goes_on_to_the_users_of_the_users(repo: Path) -> None:
    done = _impact(repo, "--depth", "2")

    assert done.returncode == 0, done.stderr
    assert "    app.py:9  used in send" in done.stdout
    assert _impact(repo, "--depth", "0").returncode == 1
