"""``intentumdiff mcp`` carries messages to core and back, and adds nothing (core #86)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from intentumdiff.rust_core import mcp_answer


def _serve(
    folder: Path, *messages: bytes, args: tuple[str, ...] = ()
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "intentumdiff", "mcp", *args],
        cwd=folder,
        input=b"\n".join(messages) + b"\n",
        capture_output=True,
    )


def _call(number: int, tool: str, **arguments: Any) -> bytes:
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": number,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
        ensure_ascii=False,
    ).encode("utf-8")


def _project(root: Path) -> Path:
    (root / "price.py").write_text("def total(rows):\n    return sum(rows)\n", encoding="utf-8")
    (root / "app.py").write_text(
        "from price import total\n\n\ndef facturé():\n    return total([1])\n", encoding="utf-8"
    )
    git = ["git", "-C", str(root), "-c", "user.name=T", "-c", "user.email=t@example.invalid"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "before"]):
        subprocess.run([*git, *args], check=True, capture_output=True)
    (root / "price.py").write_text(
        "def total(rows, tax):\n    return sum(rows) * tax\n", encoding="utf-8"
    )
    return root


def test_an_agent_can_ask_what_a_change_does_and_breaks(tmp_path: Path) -> None:
    hello = {
        "jsonrpc": "2.0",
        "id": 0,
        "method": "initialize",
        "params": {"protocolVersion": "2025-06-18"},
    }
    done = _serve(
        _project(tmp_path),
        json.dumps(hello).encode(),
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
        b"",
        _call(1, "review_changes"),
        _call(2, "find_broken_uses"),
        _call(3, "review_edit", path="x.py", old_text='a = "é"\n', new_text='a = "è"\n'),
        b"\xff{",
    )

    assert (done.returncode, done.stderr) == (0, b"")
    replies = [json.loads(line) for line in done.stdout.decode("utf-8").splitlines()]
    assert [reply["id"] for reply in replies] == [0, 1, 2, 3, None], (
        "one line for each request, and nothing else"
    )
    assert replies[0]["result"]["serverInfo"]["name"] == "intentumdiff"
    changed, broken, edit = (reply["result"]["content"][0]["text"] for reply in replies[1:4])
    assert changed.startswith("1 file changed.\n\nprice.py\n- line 1: ")
    assert "total signature changed" in broken and "used in facturé" in broken
    assert "é" in edit and "è" in edit
    assert replies[4]["error"]["code"] == -32700


def test_the_project_and_the_parsers_can_be_named(tmp_path: Path) -> None:
    project = _project(tmp_path)
    question = _call(1, "find_uses", file="price.py", name="total")

    asked = _serve(Path.cwd(), question, args=(str(project), "--wasm-dir", str(tmp_path)))
    missing = _serve(project, question, args=("nowhere",))

    assert asked.stdout.decode("utf-8").rstrip("\n") == mcp_answer(
        question.decode("utf-8"), str(project)
    )
    assert b"2 uses found" in asked.stdout
    assert (missing.returncode, missing.stdout) == (1, b"") and b"nowhere" in missing.stderr


def test_a_message_that_needs_no_reply_gets_none() -> None:
    assert mcp_answer('{"jsonrpc":"2.0","method":"notifications/initialized"}', ".") is None
