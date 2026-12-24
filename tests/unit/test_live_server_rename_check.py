"""The live-server ``rename_check`` op: this server only passes the request to the core."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from intentumdiff.live_server import LiveServer

FACTS = {
    "old_name": "total",
    "new_name": "subtotal",
    "references": {"found": 3, "includes_declaration": True},
    "places": [
        {"definitions": ["function total() {"]},
        {"definitions": ["  total, // legacy name"]},
        {"definitions": []},
    ],
}


def _ask(tmp_path: Path, request: dict) -> dict:
    sent: list[dict] = []
    server = LiveServer(MagicMock(), repo_path=str(tmp_path), ref="HEAD")
    server._process_request({"op": "rename_check", "seq": 4, **request}, sent.append)
    assert len(sent) == 1
    return sent[0]


def test_the_core_decides_which_places_are_another_symbol(tmp_path: Path) -> None:
    response = _ask(tmp_path, FACTS)

    assert (response["ok"], response["seq"]) == (True, 4)
    assert response["result"]["places"] == ["other_symbol", "unconfirmed", "unconfirmed"]
    assert response["result"]["confirmed_uses"] == 2


def test_a_malformed_request_is_an_answer_not_a_crash(tmp_path: Path) -> None:
    response = _ask(tmp_path, {"old_name": "total"})

    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"


def test_the_op_is_advertised(tmp_path: Path) -> None:
    server = LiveServer(MagicMock(), repo_path=str(tmp_path), ref="HEAD")

    assert "rename_check" in server._capabilities()["operations"]
