"""Check actual native Rust/public Python output against shared source expectations.

Run after building core's migration_probe example. Evidence output is optional.
Only route-specific metadata, tree IDs/hashes and audit-only NOISE_SUPPRESSED
counts are excluded: those describe execution, not source changes.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import platform
from pathlib import Path
import subprocess
import tempfile
from contextlib import closing
from intentumdiff import SemanticDiffer, review_text
from intentumdiff.core.models import DiffConfig


def projection(diff):
    def node(value):
        if value is None:
            return None
        # Preserve the full semantic subtree. Comparing only the change root
        # can accept a native route that drops descendants or corrupts their
        # positions while Python still returns the complete changed tree.
        # Rust is the semantic oracle for NodeFacts as well as labels/spans.
        # Pydantic serializes unpopulated optional DTO fields as explicit null;
        # native Rust may omit them. Normalize only null-vs-absent, preserving
        # explicit zero and false (Core #203 / Python #226).
        facts = value.get('facts')
        assert facts is None or isinstance(facts, dict), ('invalid Rust NodeFacts', facts)
        return {
            **{k: value[k] for k in ('node_type', 'label', 'position')},
            'facts': {key: fact for key, fact in (facts or {}).items()
                      if fact is not None},
            'children': [node(child) for child in (value.get('children') or [])],
        }
    return {
        'changes': [{'change_type': c['change_type'], 'old_node': node(c.get('old_node')),
                     'new_node': node(c.get('new_node')), 'refactoring_kind': c.get('refactoring_kind')}
                    for c in diff['changes']],
        # Compare Rust-owned review semantics, not only a group's category.
        # IDs, hashes and runtime metadata are deliberately excluded because
        # they are transport-specific; rule identity and source labels are not.
        'groups': [
            {
                'kind': g['kind'],
                'rule_id': g.get('rule_id'),
                'raw_change_indices': g.get('raw_change_indices') or [],
                'old_labels': g.get('old_labels') or [],
                'new_labels': g.get('new_labels') or [],
            }
            for g in diff['change_groups'] if g['kind'] != 'NOISE_SUPPRESSED'
        ],
        'has_semantic_changes': diff['has_semantic_changes'],
        'is_style_only': diff['is_style_only'], 'is_fallback': diff['is_fallback'],
    }


def check_expectations(case, diff):
    changes = diff['changes']
    labels = [c[side]['label'] for c in changes for side in ('old_node', 'new_node') if c.get(side)]
    for label in case.get('required_labels', []):
        assert label in labels, (case['id'], label, diff)
    if 'exact_changes' in case:
        assert len(changes) == case['exact_changes'], (case['id'], diff)
    if 'end_columns' in case:
        assert [changes[0][side]['position']['end_col'] for side in ('old_node', 'new_node')] == case['end_columns'], (case['id'], diff)
    if 'moves' in case:
        assert sum(c['change_type'] == 'MOVE' for c in changes) == case['moves'], (case['id'], diff)
    for group in diff['change_groups']:
        assert group['kind'] not in case.get('forbidden_group_kinds', []), (case['id'], diff)
    if case.get('forbid_ignored_style'):
        # The Rust payload may emit a style-suppression group without mirroring
        # it into metadata. Do not certify a partially suppressed content edit
        # merely because another semantic change was also reported.
        assert not any(group['kind'] == 'IGNORED_STYLE'
                       for group in diff['change_groups']), (
            case['id'], 'IGNORED_STYLE group in source-judged corpus', diff
        )
        assert not diff['metadata'].get('ignored_style_changes'), (case['id'], diff)
    if 'expected' in case:
        expected = case['expected']
        assert len(changes) == len(expected['changes']), diff
        for actual, wanted in zip(changes, expected['changes']):
            assert actual['change_type'] == wanted['change_type'], diff
            for side in ('old', 'new'):
                node = actual[side + '_node']
                assert node['label'] == wanted[side + '_label'], diff
                assert [node['position']['start_line'], node['position']['start_col']] == wanted[side + '_start'], diff
        assert not any(c['change_type'] in expected['forbidden_change_types'] for c in changes), diff
    if 'corpus_language' in case:
        # Even a real, loaded language handler can decline into text fallback.
        # Two routes agreeing on that fallback is not semantic certification.
        assert diff['is_fallback'] is False, (case['id'], 'semantic parser fell back', diff)
    assert diff['has_semantic_changes'] and not diff['is_style_only'], (case['id'], diff)




def corpus_mutations(source: str, manifest: dict) -> list[tuple[str, str]]:
    """Deterministic source edits matching the existing corpus unit-test fixture.

    This generates inputs only; all judgments remain independently source-based.
    """
    import re

    mutations: list[tuple[str, str]] = []
    bumped = re.sub(
        r"(?<![\w.])(\d+)(?![\w.])", lambda match: str(int(match.group(1)) + 1),
        source, count=1,
    )
    if bumped != source:
        mutations.append(("bump_numeric_literal", bumped))
    # Some source grammars constrain particular quoted values. In Proto, the
    # first quoted token is the syntax *version*, so blindly appending "X"
    # creates invalid source and correctly triggers Rust's parse-incomplete
    # response. A checked-in, unique, source-curated mutation keeps the same
    # strict semantic/span/parity gate on valid source instead of waiving it.
    explicit_string = manifest.get("string_mutation")
    if explicit_string is not None:
        assert isinstance(explicit_string, dict), "invalid curated string mutation"
        before, after = explicit_string.get("old"), explicit_string.get("new")
        assert (
            isinstance(before, str) and len(before) >= 3
            and before[0] in ("'", '"') and before.endswith(before[0])
            and isinstance(after, str) and len(after) >= 3
            and after.startswith(before[0]) and after.endswith(before[0])
            and before != after
        ), "invalid curated string mutation"
        assert source.count(before) == 1, "curated string mutation must match one source occurrence"
        mutations.append((f"edit_{before[0]}_string", source.replace(before, after, 1)))
    else:
        for quote in ("'", '"'):
            pattern = re.compile(rf"{quote}([^{quote}\n]{{2,}}){quote}")
            edited = pattern.sub(lambda match: f"{quote}{match.group(1)}X{quote}", source, count=1)
            if edited != source:
                mutations.append((f"edit_{quote}_string", edited))
                break
    append = manifest.get("append_statement")
    if append:
        mutations.append(("append_statement", source.rstrip("\n") + "\n" + append + "\n"))
    return mutations



def _mutation_source_extent(old_source: str, new_source: str) -> dict:
    """Record the actual contiguous edit as UTF-8 source positions, not parser claims.

    Corpus mutations change one site (or append one statement). The edited
    bytes are independently derived from the two supplied source texts, so
    native and Python cannot agree on an unrelated or zero-width changed tree.
    """
    assert old_source != new_source
    prefix = 0
    while (prefix < min(len(old_source), len(new_source))
           and old_source[prefix] == new_source[prefix]):
        prefix += 1
    suffix = 0
    limit = min(len(old_source) - prefix, len(new_source) - prefix)
    while (suffix < limit
           and old_source[len(old_source) - suffix - 1]
           == new_source[len(new_source) - suffix - 1]):
        suffix += 1
    old_end = len(old_source) - suffix
    new_end = len(new_source) - suffix
    assert new_source[prefix:new_end].strip(), "mutation has no new semantic content"

    def point(source: str, index: int) -> list[int]:
        preceding = source[:index]
        return [
            preceding.count("\n"),
            len(preceding.rsplit("\n", 1)[-1].encode("utf-8")),
        ]

    return {
        "old": {"start": point(old_source, prefix),
                "end": point(old_source, old_end),
                "token": old_source[prefix:old_end]},
        "new": {"start": point(new_source, prefix),
                "end": point(new_source, new_end),
                "token": new_source[prefix:new_end]},
    }


_RELEASE_CORPUS_LANGUAGES = frozenset("""
    abap adf asciidoc asm assemblyscript astro bash c clojure cmake cpp csharp css dart
    databricks-workflow databricks dax delphi dockerfile elixir generic gitignore go
    gomod graphql groovy haskell hcl html ini java javascript json kotlin latex lua m
    make markdown mdx mfl ocaml odin perl php plsql po postscript powershell proto puppet
    python qsharp r reasonml ruby rust sas scala scss sql squirrel svelte swift toml
    tsql tsx typescript vbnet vue wast wat xml yaml zig
""".split())

def full_corpus_cases() -> list[dict]:
    """Require every packaged corpus language and independently meaningful source edits.

    This is not a Python semantic oracle: the edits come from corpus source and
    each native/Python result must pass source-derived expectations separately.
    """
    root = Path(__file__).resolve().parents[1] / "tests/fixtures/corpus"
    assert root.is_dir(), "75-language corpus directory is missing"
    directories = sorted(p for p in root.iterdir() if p.is_dir())
    actual_languages = {directory.name for directory in directories}
    assert actual_languages == _RELEASE_CORPUS_LANGUAGES, (
        f"missing: {sorted(_RELEASE_CORPUS_LANGUAGES - actual_languages)}; "
        f"unexpected: {sorted(actual_languages - _RELEASE_CORPUS_LANGUAGES)}"
    )
    cases = []
    for language_dir in directories:
        manifest_path = language_dir / "playground.expect.json"
        assert manifest_path.is_file(), f"missing {manifest_path}"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        language = manifest["language"]
        assert language == language_dir.name, (language_dir, language)
        assert manifest.get("filename"), manifest_path
        assert not manifest.get("mutation_xfail"), (
            f"{language}: no 0.0.2 content-mutation exemptions permitted"
        )
        # Every language's addition needs an independent source-content oracle.
        # An empty list silently allows mutually agreeing fabricated Rust/C ABI/
        # Python labels to pass the visible-token gate (SAS, #230).
        visible_tokens = manifest.get("visible_tokens")
        assert (isinstance(visible_tokens, list) and visible_tokens
                and all(isinstance(token, str) and token.strip()
                        for token in visible_tokens)), (
            f"{language}: missing nonempty source-judged visible_tokens ratchet"
        )
        sources = [
            path for path in language_dir.glob("playground.*")
            if not path.name.endswith(".expect.json")
        ]
        assert len(sources) == 1, f"expected exactly one playground source for {language}"
        source = sources[0].read_text(encoding="utf-8")
        assert source.strip(), f"empty corpus source for {language}"
        cases.append({
            "id": f"corpus-{language}-addition",
            "old": "",
            "new": source,
            "filename": manifest["filename"],
            "mode": "sources",
            "corpus_language": language,
            "forbid_ignored_style": True,
            "required_visible_tokens": list(visible_tokens),
        })
        for mutation_name, edited in corpus_mutations(source, manifest):
            assert edited != source, (language, mutation_name)
            cases.append({
                "id": f"corpus-{language}-{mutation_name}",
                "old": source,
                "new": edited,
                "filename": manifest["filename"],
                "mode": "sources",
                "corpus_language": language,
                "mutation_source_extent": _mutation_source_extent(source, edited),
                # These edits change semantic content, never just formatting.
                # Do not accept a false style reduction even when the same
                # result also contains a real semantic change.
                "forbid_ignored_style": True,
            })
    assert {case["corpus_language"] for case in cases} == {
        directory.name for directory in directories
    }
    return cases



def _node_source_text(source: str, position: dict) -> str:
    """Read exactly the supplied source bytes at a Rust SourceSpan.

    This is test-only source evidence, not a Python semantic parser. The
    separate UTF-8 boundary validator runs before these content assertions.
    """
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line.encode("utf-8")))
    start = offsets[position["start_line"]] + position["start_col"]
    end = offsets[position["end_line"]] + position["end_col"]
    raw = source.encode("utf-8")
    assert 0 <= start <= end <= len(raw), ("non-source byte extent", position)
    return raw[start:end].decode("utf-8")


def check_mutation_source_evidence(case: dict, diff: dict) -> None:
    """Require source-bearing changed labels at independently edited bytes.

    Overlap alone lets all three Rust/C ABI/Python routes agree on invented
    labels. Permit enclosing and normalized parser labels (e.g.
    charset=UTF-9 for charset="UTF-9"), but require every lexical atom of a
    witnessing label to occur in that node's own UTF-8 source extent and
    require changed source content to be represented in the label. These
    assertions judge the Rust output, never synthesize semantic nodes.
    """
    import re

    expected = case.get("mutation_source_extent")
    if expected is None:
        return
    for side in ("old", "new"):
        region = expected[side]
        start, end = region["start"], region["end"]
        if start == end:
            continue  # No edited bytes on this side (pure insertion).
        source = case[side]
        nodes = [
            change.get(f"{side}_node") for change in diff["changes"]
            if change.get(f"{side}_node") is not None
        ]
        stack = nodes[:]
        found_overlap = False
        found_content = False
        while stack:
            node = stack.pop()
            span = node["position"]
            node_start = [span["start_line"], span["start_col"]]
            node_end = [span["end_line"], span["end_col"]]
            if node_start < end and start < node_end and node_start < node_end:
                found_overlap = True
                label = node.get("label") or ""
                source_text = _node_source_text(source, span).casefold()
                lexical_atoms = re.findall(r"\w+", label.casefold())
                edit = region["token"].casefold()
                # Append-only statements contain several changed tokens,
                # not one monolithic AST label. A content-bearing descendant
                # may represent a concrete subset of the changed statement.
                edit_atoms = re.findall(r"[\w.\-]{2,}", edit)
                edit_in_label = edit in label.casefold() or any(
                    atom in label.casefold() for atom in edit_atoms
                )
                if (lexical_atoms and all(atom in source_text for atom in lexical_atoms)
                        and edit_in_label):
                    found_content = True
                    break
            stack.extend(node.get("children") or [])
        assert found_overlap, (
            case["id"], side, "changed subtree misses source-edited bytes",
            region, [(node["label"], node["position"]) for node in nodes],
        )
        assert found_content, (
            case["id"], side, "changed subtree lacks source-anchored edited content",
            region, [(node["label"], node["position"]) for node in nodes],
        )


def check_visible_corpus_tokens(case: dict, diff: dict) -> None:
    """Require real, nonempty source-anchored token evidence for every addition.

    Token presence in labels without a byte extent is vacuous: a fabricated
    single zero-width node can concatenate all manifest tokens and pass route
    parity. Bounds are checked separately; the source slice must also contain
    the represented token (case-insensitive for case-normalizing grammars).
    """
    expected = case.get("required_visible_tokens")
    if expected is None:
        return
    roots = [
        change["new_node"] for change in diff["changes"]
        if change.get("new_node") is not None
    ]
    labels: list[str] = []
    anchored: set[str] = set()
    stack = roots[:]
    while stack:
        node = stack.pop()
        label = node.get("label") or ""
        if label:
            labels.append(label)
            span = node["position"]
            if ((span["start_line"], span["start_col"])
                    < (span["end_line"], span["end_col"])):
                slice_text = _node_source_text(case["new"], span).casefold()
                for token in expected:
                    if token in label and token.casefold() in slice_text:
                        anchored.add(token)
        stack.extend(node.get("children") or [])
    missing = [token for token in expected if token not in anchored]
    assert not missing, (
        case["id"], "missing source-ratcheted semantic tokens or source-anchored extents",
        missing, "labels seen", "\n".join(labels)[:2000],
    )


def check_available_corpus_parser(
    case: dict, *, system: str | None = None, machine: str | None = None,
    wasm_dir: Path | None = None,
) -> None:
    """Only Rust may lift a platform restriction, using pinned staged bytes.

    This is a release gate, not a Python fallback. A missing manifest, missing
    artifact, unavailable C ABI or digest mismatch keeps the 75-language gate
    blocked. No language can be silently waived.
    """
    from intentumdiff.rust_core import _c_abi_call

    system = system if system is not None else platform.system()
    machine = machine if machine is not None else platform.machine()
    status = _c_abi_call("parser_availability", case["corpus_language"], case["filename"], system, machine)
    assert isinstance(status, dict) and "reason" in status and "unavailable" in status, (
        case["id"], "malformed Rust parser availability contract", status,
    )
    if status["reason"] is not None and wasm_dir is not None:
        # Manifest lookup and SHA-256 are host I/O only. The Rust ABI evaluates
        # the platform/component policy; the manifest alone never authorizes.
        manifest_path = wasm_dir / "parser_manifest.json"
        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            entry = manifest.get("parsers", {}).get(case["corpus_language"])
            if isinstance(entry, dict) and isinstance(entry.get("wasm"), str):
                component = wasm_dir / entry["wasm"]
                try:
                    digest = hashlib.sha256(component.read_bytes()).hexdigest()
                except OSError:
                    digest = ""  # Rust must deny absent/unreadable component bytes.
                status = _c_abi_call(
                    "parser_availability_with_digest",
                    case["corpus_language"], case["filename"], system, machine, digest,
                )
                assert isinstance(status, dict) and "reason" in status and "unavailable" in status, (
                    case["id"], "malformed Rust digest availability contract", status,
                )
    assert status["reason"] is None and status["unavailable"] is None, (
        case["id"], f"semantic parser unavailable on {system}/{machine}", status,
        "0.0.2 parser blocker: https://github.com/buchochelliq-labs/intentumdiff-powershell-parser/issues/4; Rust host contract: https://github.com/buchochelliq-labs/intentumdiff-core/issues/183",
    )


def check_source_spans(case: dict, diff: dict) -> None:
    """Check every exposed changed-tree span against actual UTF-8 source bytes.

    Equality across Rust and Python alone is insufficient: both could agree on
    the same invalid offsets. This catches non-source-grounded synthetic nodes.
    """
    for change in diff["changes"]:
        for side, source_key in (("old_node", "old"), ("new_node", "new")):
            node = change.get(side)
            if node is None:
                continue
            # SourceSpan byte columns must land on UTF-8 character boundaries.
            # Newlines are not part of a source line's column space: counting
            # keepends=True allows offsets into CRLF or past the visible text.
            source_text = case[source_key]
            lines = source_text.splitlines()
            # A virtual terminal row at len(lines) is valid only for an empty
            # source or when the source ends with a line terminator. Otherwise
            # (last_row + 1, 0) is not a position in the supplied source bytes.
            permits_terminal_row = not source_text or source_text.endswith(("\n", "\r"))
            stack = [node]
            while stack:
                current = stack.pop()
                position = current["position"]
                start = (position["start_line"], position["start_col"])
                end = (position["end_line"], position["end_col"])
                assert start <= end, (case["id"], side, current.get("label"), position)
                for line_number, column in (start, end):
                    assert type(line_number) is int and type(column) is int, (
                        case["id"], side, position
                    )
                    assert (
                        0 <= line_number < len(lines)
                        or (line_number == len(lines) and permits_terminal_row and column == 0)
                    ), (case["id"], side, "non-source row or terminal column", position, len(lines))
                    line = lines[line_number] if line_number < len(lines) else ""
                    boundaries = {0}
                    offset = 0
                    for char in line:
                        offset += len(char.encode("utf-8"))
                        boundaries.add(offset)
                    assert column in boundaries, (
                        case["id"], side, current.get("label"), position,
                        f"line {line_number} invalid UTF-8 byte boundary {column}; "
                        f"valid columns: {sorted(boundaries)}"
                    )
                stack.extend(current.get("children") or [])


def check_vbnet_declaration_extent(case: dict, diff: dict) -> None:
    """Source-judge the full VB.NET declaration span, including End Function.

    The previous pinned Wasm used the last body child's end line with the
    opening declaration's byte width (e.g. row 10, column 60 for a 21-byte
    line). Merely bounding column values is weaker than checking this
    exact fixture against the actual closing source line.
    """
    if case["id"] != "corpus-vbnet-addition":
        return
    lines = case["new"].splitlines()
    opening = next(i for i, line in enumerate(lines)
                   if line.strip().startswith("Function Multiply("))
    closing = next(i for i in range(opening + 1, len(lines))
                   if lines[i].strip().lower() == "end function")
    start_col = len(lines[opening].encode("utf-8")) - len(lines[opening].lstrip().encode("utf-8"))
    expected = (opening, start_col, closing, len(lines[closing].encode("utf-8")))
    found = []
    for change in diff["changes"]:
        root = change.get("new_node")
        if root is None:
            continue
        stack = [root]
        while stack:
            node = stack.pop()
            if node.get("label") == "Multiply" and node.get("node_type") == "function_statement":
                pos = node["position"]
                found.append(tuple(pos[k] for k in
                                   ("start_line", "start_col", "end_line", "end_col")))
            stack.extend(node.get("children") or [])
    assert found and set(found) == {expected}, (
        case["id"], "VB.NET Multiply full declaration span", expected, found
    )


def check_tsx_literal_exact(case: dict, diff: dict) -> None:
    """Independently pin the source-judged TSX react -> reactX leaf span, on the first line.

    Bounds and cross-API agreement do not establish the right start or end.
    """
    if case["id"] != 'corpus-tsx-edit_"_string':
        return
    changes = diff["changes"]
    assert len(changes) == 1 and changes[0]["change_type"] == "MODIFICATION", (
        case["id"], "expected one semantic literal edit", diff
    )
    for side, label, end_col in (("old_node", "react", 31), ("new_node", "reactX", 32)):
        node = changes[0][side]
        assert node["label"] == label, (case["id"], side, "incorrect literal", diff)
        assert node["position"] == {
            "start_line": 0, "start_col": 26, "end_line": 0, "end_col": end_col
        }, (case["id"], side, "incorrect exact UTF-8 source span", diff)
    assert not diff.get("metadata", {}).get("ignored_style_changes"), (
        case["id"], "literal modification falsely classified as formatting", diff
    )
    assert all(group["kind"] != "IGNORED_STYLE" for group in diff["change_groups"]), (
        case["id"], "false formatting group", diff
    )


def check_tsx_jsx_text_exact(case: dict, diff: dict) -> None:
    """Source-judge rendered JSX text itself, not adjacent TS string literals.

    This independently checks the known UTF-8 byte location of Alïcë -> AlïcëX
    on every Rust-native, C ABI and public Python route.
    """
    if case["id"] != "corpus-tsx-jsx-text":
        return
    for side, label, end_col in (("old", "Alïcë", 22), ("new", "AlïcëX", 23)):
        expected_position = {
            "start_line": 1, "start_col": 15, "end_line": 1, "end_col": end_col,
        }
        stack = [
            c[f"{side}_node"] for c in diff["changes"]
            if c.get(f"{side}_node") is not None
        ]
        found = False
        while stack:
            node = stack.pop()
            if (node["node_type"] == "jsx_text"
                    and node["label"] == label
                    and node["position"] == expected_position):
                found = True
                break
            stack.extend(node.get("children") or [])
        assert found, (
            case["id"], side, "missing edited source-anchored JSX text node",
            label, expected_position, diff,
        )



def check_astro_interpolation_exact(case: dict, diff: dict) -> None:
    """Require the actual Rust interpolation, including comment/regex-sensitive braces.

    The input edit and expected UTF-8 byte positions are source-judged, not
    inferred from agreement between native, direct C ABI and public Python.
    """
    if case["id"] != "corpus-astro-interpolation-lexical-brace":
        return
    for side, label, end_col in (
        ("old", "/* don't } remove */ café", 30),
        ("new", "/* don't } remove */ caféX", 31),
    ):
        expected_position = {
            "start_line": 0, "start_col": 4, "end_line": 0, "end_col": end_col,
        }
        stack = [
            c[f"{side}_node"] for c in diff["changes"]
            if c.get(f"{side}_node") is not None
        ]
        found = False
        while stack:
            node = stack.pop()
            if (node["node_type"] == "interpolation"
                    and node["label"] == label
                    and node["position"] == expected_position):
                found = True
                break
            stack.extend(node.get("children") or [])
        assert found, (
            case["id"], side, "missing complete source-anchored Astro expression",
            label, expected_position, diff,
        )


def requires_direct_c_abi_review(case: dict) -> bool:
    """All 75 language additions and every source-derived mutation require C ABI parity."""
    return 'corpus_language' in case


def run_direct_c_abi_source_review(case: dict, repo: Path, wasm: Path) -> dict:
    """Exercise the six-argument exported Rust C ABI independently of the public Python API.

    The C ABI success envelope embeds parseable engine JSON as structured
    data; _c_abi_call already decodes that envelope. Never decode it twice.
    This is a transport conformance gate, not a Python semantic evaluator.
    """
    from intentumdiff.rust_core import _c_abi_call

    config = json.dumps({"language_hint": case["corpus_language"], "strict_plugins": True})
    result = _c_abi_call(
        "live_diff_contents", str(repo), case["filename"],
        case["old"], case["new"], config, str(wasm),
    )
    assert isinstance(result, dict) and "fallback" not in result, (
        case["id"], "C ABI source review missing/declined", result
    )
    assert isinstance(result.get("diff"), dict), (
        case["id"], "C ABI source review missing diff", result
    )
    return result["diff"]


def run_native_probe(native: Path, request: dict, case_id: str) -> dict:
    """Run native parity with a bounded, attributable Rust failure diagnostic."""
    result = subprocess.run(
        [str(native)], input=json.dumps(request), text=True, encoding="utf-8",
        capture_output=True, check=False,
        env={**os.environ, "RUST_BACKTRACE": "1"},
    )
    if result.returncode != 0:
        stderr = result.stderr.strip()
        if len(stderr) > 12000:
            stderr = stderr[:6000] + "\n...[truncated]...\n" + stderr[-6000:]
        raise RuntimeError(
            f"{case_id}: Rust migration_probe exited {result.returncode}; "
            f"stderr:\n{stderr or '(empty)'}"
        )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"{case_id}: Rust migration_probe emitted invalid JSON; "
            f"stderr: {result.stderr[:2000]!r}"
        ) from exc


def dedicated_source_cases() -> list[dict]:
    """Additional source-judged Rust/C ABI/Python cases beyond the 75 languages.

    Keep these mandatory in release acceptance. Unit tests that only exercise
    locale transport may replace this explicit fixture factory, not the gate.
    """
    cases = []
    # Dedicated TSX rendered-text case. The ordinary TSX corpus case edits a
    # string literal, so it does not exercise JSX text at all. A change
    # inside <span> must remain Rust-owned semantic evidence, not IGNORED_STYLE.
    jsx_old = "export function Hello() {\n  return <span>Alïcë</span>;\n}\n"
    jsx_new = jsx_old.replace("Alïcë", "AlïcëX")
    cases.append({
        "id": "corpus-tsx-jsx-text",
        "old": jsx_old,
        "new": jsx_new,
        "filename": "view.tsx",
        "mode": "sources",
        "corpus_language": "tsx",
        "mutation_source_extent": _mutation_source_extent(jsx_old, jsx_new),
        "forbid_ignored_style": True,
    })
    # The ordinary Astro fixture cannot establish whether a '}' inside a JS
    # comment is erroneously treated as the end of the semantic interpolation.
    # This single-byte change must have Rust-owned, complete UTF-8 source spans.
    astro_old = "<p>{/* don't } remove */ café}</p><p id=\"after\"/>\n"
    astro_new = astro_old.replace("café}", "caféX}", 1)
    cases.append({
        "id": "corpus-astro-interpolation-lexical-brace",
        "old": astro_old,
        "new": astro_new,
        "filename": "Page.astro",
        "mode": "sources",
        "corpus_language": "astro",
        "mutation_source_extent": _mutation_source_extent(astro_old, astro_new),
        "forbid_ignored_style": True,
    })
    return cases


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--core-dir', type=Path, required=True)
    parser.add_argument('--native', type=Path, required=True)
    parser.add_argument('--wasm-dir', type=Path, required=True)
    parser.add_argument('--evidence', type=Path)
    args = parser.parse_args()
    core, native, wasm = args.core_dir.resolve(), args.native.resolve(), args.wasm_dir.resolve()
    cases = json.loads((core / 'tests/fixtures/migration/markdown.json').read_text(encoding='utf-8'))
    cases = [dict(c, filename='doc.md', mode='text') for c in cases]
    schema = json.loads((core / 'tests/corpus/schema_custom_identity.json').read_text(encoding='utf-8'))
    cases.append(dict(schema, id='schema-custom-identity', mode='sources'))
    corpus_cases = full_corpus_cases()
    cases.extend(corpus_cases)
    cases.extend(dedicated_source_cases())
    # full_corpus_cases independently enforces the exact 75-language inventory.
    records = []
    original = Path.cwd()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        schemas = root / '.intentumdiff/schemas'
        schemas.mkdir(parents=True)
        (schemas / 'acme.json').write_text(json.dumps(schema['descriptor']), encoding='utf-8')
        os.chdir(root)
        try:
            with closing(SemanticDiffer(DiffConfig(strict_plugins=True))) as differ:
                for case in cases:
                    request = dict(case, repo=str(root), wasm=str(wasm))
                    if 'corpus_language' in case:
                        check_available_corpus_parser(case, wasm_dir=wasm)
                        # Extensions such as .yml and .json are intentionally shared by
                        # multiple parsers (e.g. Databricks Workflow/YAML and ADF/JSON).
                        # Pin the corpus language in BOTH native and Python requests:
                        # filename-only selection can silently exercise the wrong parser.
                        request['handler'] = 'native_selection_diff'
                        request['config'] = {'language_hint': case['corpus_language'], 'strict_plugins': True}
                    native_result = run_native_probe(native, request, case['id'])
                    if 'corpus_language' in case:
                        assert isinstance(native_result, dict) and 'fallback' not in native_result, (
                            case['id'], 'native parser declined', native_result
                        )
                        assert isinstance(native_result.get('diff'), dict), (
                            case['id'], 'native review response missing diff', native_result
                        )
                        rust = native_result['diff']
                    else:
                        rust = native_result
                    python = (review_text(case['old'], case['new'], filename=case['filename']) if case['mode'] == 'text' else differ.diff_strings(case['old'], case['new'], case['filename'], language_hint=case.get('corpus_language'))).model_dump(mode='json')
                    check_expectations(case, rust)
                    check_expectations(case, python)
                    if 'corpus_language' in case:
                        for origin, output in (('native', rust), ('python', python)):
                            assert output['language'] == case['corpus_language'], (
                                case['id'], origin, output['language'])
                            assert output['changes'], (case['id'], origin, 'zero changes')
                            check_source_spans(case, output)
                            check_mutation_source_evidence(case, output)
                            check_visible_corpus_tokens(case, output)
                            check_vbnet_declaration_extent(case, output)
                            check_tsx_literal_exact(case, output)
                            check_tsx_jsx_text_exact(case, output)
                            check_astro_interpolation_exact(case, output)
                    assert projection(rust) == projection(python), (case['id'], projection(rust), projection(python))
                    record = dict(case, rust=rust, python=python)
                    # Every corpus addition AND source-derived content mutation
                    # must independently exercise native Rust, direct C ABI and
                    # public Python. No language, mutation, or style exemption.
                    if requires_direct_c_abi_review(case):
                        abi = run_direct_c_abi_source_review(case, root, wasm)
                        check_expectations(case, abi)
                        assert abi['language'] == case['corpus_language'], (
                            case['id'], 'c_abi', 'selected wrong language', abi['language']
                        )
                        assert abi['changes'], (case['id'], 'c_abi', 'zero semantic changes')
                        check_source_spans(case, abi)
                        check_mutation_source_evidence(case, abi)
                        check_visible_corpus_tokens(case, abi)
                        check_vbnet_declaration_extent(case, abi)
                        check_tsx_literal_exact(case, abi)
                        check_tsx_jsx_text_exact(case, abi)
                        check_astro_interpolation_exact(case, abi)
                        assert projection(abi) == projection(rust) == projection(python), (
                            case['id'], 'direct C ABI / native / Python disagreement',
                            projection(abi), projection(rust), projection(python)
                        )
                        record['c_abi'] = abi
                    records.append(record)
        finally:
            os.chdir(original)
    from intentumdiff.rust_core import _c_abi_call
    for case in json.loads((core / 'tests/fixtures/migration/utilities.json').read_text(encoding='utf-8')):
        rust = json.loads(subprocess.run([str(native)], input=json.dumps(case), text=True, encoding='utf-8', capture_output=True, check=True).stdout)
        if case['handler'] == 'infer_file_lifecycle':
            python = _c_abi_call(case['handler'], *case['args'])
        else:
            profile = _c_abi_call('schema_profiles', json.dumps({'operation': 'validate', 'document': {
                'language_id': 'test', 'match': {'filename_patterns': [case['pattern']]}, 'identity_fields': ['key']},
                'path': 'profile.json', 'raw_text': ''}))['profile']
            python = _c_abi_call('schema_profiles', json.dumps({'operation': 'match', 'profiles': [profile],
                'filename': case['filename'], 'content': '{}'})) is not None
        assert rust == python == case['expected'], (case, rust, python)
        records.append(dict(case, rust=rust, python=python))
    if args.evidence:
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(json.dumps(records, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'{len(records)} source-judged native Rust/Python cases passed')


if __name__ == '__main__':
    main()
