"""One bad line does not stop the review of a file: core reviews the rest, on every route."""

import json
import subprocess

import pytest

from intentumdiff import DiffConfig, SemanticDiffer
from intentumdiff.cli import main
from intentumdiff.live_server import LiveServer, _ParsedRequest
from intentumdiff.sources.live_buffer_source import LiveBufferSource

PYTHON = "def broken(y)\n    return y\n\n" + "".join(
    f"def f{i}(x):\n    return x + {i}\n\n" for i in range(12)
)
C = "DECL(int, x) static WEIRD int f(int a) {\n  return a;\n}\n" + "".join(
    f"int f{i}(int x) {{\n  return x + {i};\n}}\n" for i in range(12)
)
SCRIPT = "function broken( { return 2; }\n" + "".join(
    f"function f{i}(x) {{\n  return x + {i};\n}}\n" for i in range(30)
)


@pytest.mark.parametrize("diagnostics", [False, True])
@pytest.mark.parametrize("name, old", [("a.py", PYTHON), ("a.c", C), ("a.js", SCRIPT)])
def test_the_rest_of_the_file_is_reviewed(name, old, diagnostics):
    differ = SemanticDiffer(DiffConfig(diagnostics=diagnostics))
    diff = differ.diff_strings(old, old.replace("x + 7", "x + 70"), name)
    assert [change.description for change in diff.changes] == ["Change 7 to 70 in function 'f7'"]
    assert (diff.completeness, diff.incomplete.reason) == ("incomplete", "unread_parts")
    assert diff.metadata["review_status"] == "partially_reviewed"
    assert diff.parse_errors and not diff.is_fallback


def test_layout_beside_an_unread_part_is_never_called_equivalent():
    diff = SemanticDiffer().diff_strings(C, C.replace("x + 7", "x  + 7"), "a.c")
    assert not diff.changes and not diff.is_style_only
    assert diff.completeness == "incomplete"


def test_the_command_line_names_the_lines_and_asks_for_no_bug_report(tmp_path, capsys):
    old, new = tmp_path / "old.c", tmp_path / "new.c"
    old.write_text(C)
    new.write_text(C.replace("x + 7", "x + 70"))
    with pytest.raises(SystemExit) as stopped:
        main(["file", str(old), str(new), "--format", "json", "--report-bug"])
    assert stopped.value.code == 0
    out, err = capsys.readouterr()
    assert "unread_parts" in out
    assert "This review is partial: the parser could not read line 1" in err
    assert "bug report" not in err and json.loads(out)


@pytest.mark.parametrize("stream", [False, True])
def test_the_live_server_serves_a_partial_review(tmp_path, stream):
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "t")
    git("config", "user.email", "t@example.invalid")
    (tmp_path / "a.c").write_text(C)
    git("add", ".")
    git("commit", "-qm", "one")
    edited = C.replace("x + 7", "x + 70")
    server = LiveServer(SemanticDiffer(), repo_path=tmp_path, debounce=0)
    sent = []
    request = _ParsedRequest(op="diff", seq=1, path="a.c", content=edited, ref="HEAD",
                             edit_deltas=None, stream=stream)
    server._process_request_with_source(
        LiveBufferSource(tmp_path, "a.c", edited, ref="HEAD"), request, sent.append)
    (tmp_path / "a.c").write_text(edited)
    server._process_review_request(
        {"op": "review", "seq": 2, "old_ref": "HEAD", "new_ref": "", "stream": stream},
        2, sent.append)
    assert not [message for message in sent if message.get("ok") is False]
    text = json.dumps(sent)
    assert text.count("Change 7 to 70 in function 'f7'") >= 2
    assert "partially_reviewed" in text and "Could not read line 1" in text
