"""Every operation the live server advertises is answered, not refused as unknown."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from intentumdiff.live_server import LiveServer


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=tmp_path, check=True, capture_output=True,
        )

    (tmp_path / "price.py").write_text("def total(rows):\n    return sum(rows)\n", encoding="utf-8")
    (tmp_path / "cart.py").write_text(
        "from price import total\n\n\ndef show(rows):\n    return total(rows)\n", encoding="utf-8"
    )
    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "start")
    (tmp_path / "price.py").write_text(
        "def total(rows, tax):\n    return sum(rows) + tax\n", encoding="utf-8"
    )
    return tmp_path


def _ask(server: LiveServer, request: dict[str, Any]) -> dict[str, Any]:
    sent: list[dict[str, Any]] = []
    assert server._handle_control_request(request, sent.append)
    assert len(sent) == 1
    return sent[0]


def test_no_advertised_operation_is_unknown(repo: Path) -> None:
    server = LiveServer(MagicMock(), repo_path=str(repo), ref="HEAD")
    operations = set(server._capabilities()["operations"]) - {"diff", "review", "hello", "cancel"}

    assert {"asset_diff", "rename_check", "impact"} <= operations
    for op in operations:
        answer = _ask(server, {"op": op, "seq": 3})
        assert answer["seq"] == 3
        assert (answer.get("error") or {}).get("code") != "invalid_op", op


def test_impact_names_the_file_the_change_did_not_touch(repo: Path) -> None:
    server = LiveServer(MagicMock(), repo_path=str(repo), ref="HEAD")

    answer = _ask(server, {"op": "impact", "seq": 4})

    assert answer["ok"] is True
    assert [edge["affected"] for edge in answer["result"]["edges"]] == ["cart.py::show"]
