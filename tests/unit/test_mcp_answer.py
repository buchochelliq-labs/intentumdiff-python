"""``rust_core.mcp_answer`` carries one Model Context Protocol message to core (core #86)."""

from __future__ import annotations

import json
from pathlib import Path

from intentumdiff.rust_core import mcp_answer


def test_a_request_gets_cores_reply(tmp_path: Path) -> None:
    ping = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    reply = mcp_answer(ping, str(tmp_path))
    assert reply is not None and json.loads(reply) == {"jsonrpc": "2.0", "id": 1, "result": {}}


def test_a_message_that_needs_no_reply_gets_none() -> None:
    assert mcp_answer('{"jsonrpc":"2.0","method":"notifications/initialized"}', ".") is None
