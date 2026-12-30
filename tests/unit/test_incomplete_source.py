"""Incomplete syntax must not erase changes to whitespace or literal values."""
import pytest
from intentumdiff._differ_presentation import _token_fallback_diff

@pytest.mark.parametrize('old,new', [
    ('def broken(:\n x = "hello  world"\n', 'def broken(:\n x = "hello world"\n'),
    ('def broken(:\n    x = 1\n', 'def broken(:\n  x = 1\n'),
    ('é\r\n"unfinished  ', 'é\r\n"unfinished '),
    ('', 'def broken('), ('def broken(', ''),
])
def test_fallback_preserves_source_changes(old, new):
    diff = _token_fallback_diff(old, new, 'a.py', 'a.py', 'python')
    assert len(diff.changes) == 1
    assert diff.is_fallback and not diff.is_style_only
    assert diff.metadata['engine_owner'] == 'rust'
    r = diff.metadata['source_ranges']
    a, b = old.encode(), new.encode()
    assert a[:r['old_start_byte']] + b[r['new_start_byte']:r['new_end_byte']] + a[r['old_end_byte']:] == b
    assert diff.change_groups[0].kind.value == 'MEANINGFUL_CHANGE'
    assert diff.changes[0].confidence < 1

@pytest.mark.parametrize('diagnostics', [False, True], ids=['native', 'routed'])
def test_live_edit_sequence_recovers_semantic_analysis(diagnostics, monkeypatch):
    from contextlib import closing
    from intentumdiff import DiffConfig, SemanticDiffer
    monkeypatch.setenv('INTENTUMDIFF_ENFORCE_RUST_ONLY_ENGINE', '1')
    valid = 'def value():\n    return 1\n'
    with closing(SemanticDiffer(DiffConfig(diagnostics=diagnostics))) as differ:
        for current in ['def value(', 'def value(:\n    return "hello  world"\n', 'def value(:\n    return "hello world"\n']:
            diff = differ.diff_strings(valid, current, 'edit.py')
            # With nothing after the error there is no rest to review.
            assert diff.is_fallback == (current == 'def value(')
            assert diff.has_semantic_changes and not diff.is_style_only and diff.parse_errors
            assert diff.is_fallback or (diff.completeness, diff.incomplete.reason) == ('incomplete', 'unread_parts')
            assert diff.metadata['engine_owner'] == 'rust'
            assert all(c.refactoring_kind is None for c in diff.changes)
        restored = differ.diff_strings(valid, valid.replace('1', '2'), 'edit.py')
        assert restored.has_semantic_changes and not restored.is_fallback


def test_unchanged_incomplete_source_has_no_changes():
    diff = _token_fallback_diff('def broken(', 'def broken(', 'a.py', 'a.py', 'python')
    assert diff.is_fallback and not diff.has_semantic_changes
    assert not diff.changes and not diff.change_groups

@pytest.mark.parametrize('diagnostics', [False, True])
def test_unchanged_invalid_source_is_not_style_only(diagnostics):
    from contextlib import closing
    from intentumdiff import DiffConfig, SemanticDiffer
    with closing(SemanticDiffer(DiffConfig(diagnostics=diagnostics))) as differ:
        diff = differ.diff_strings('def broken(', 'def broken(', 'a.py')
    assert not diff.has_semantic_changes
    assert diff.is_fallback and not diff.is_style_only

@pytest.mark.parametrize('filename,old,new', [
    ('a.py', 'def broken(', 'def broken(x'),
    ('a.js', 'function f( { return "hello  world";', 'function f( { return "hello world";'),
])
def test_native_live_protocol_rejects_incomplete_syntax(filename, old, new, tmp_path):
    """The Rust native live protocol must not certify a token fallback as a semantic diff."""
    import json
    from pathlib import Path
    import intentumdiff
    from intentumdiff.rust_core import _load_backend
    wasm = str(Path(intentumdiff.__file__).parent / 'wasm')
    result = json.loads(_load_backend().live_diff_contents_json(
        str(tmp_path), filename, old, new, '{}', wasm))

    # Rust's live_server::certified_live_diff_response deliberately declines
    # incomplete parses, even though the separate, explicit source-fallback
    # API can still describe raw changed bytes for editor recovery.
    assert result['fallback_code'] == 'native_parse_incomplete'
    assert 'diff' not in result, 'incomplete syntax cannot be certified as a semantic diff'
    assert result['fallback'].startswith(f'{filename}: ')
    assert result['fallback'][len(filename) + 2:].strip(), 'retain the Rust parser diagnostic'


@pytest.mark.parametrize('filename,old,new', [
    ('a.py', 'def value():\n    return 1\n', 'def value():\n    return 2\n'),
    ('a.js', 'function value() { return 1; }', 'function value() { return 2; }'),
])
def test_native_live_protocol_certifies_valid_syntax(filename, old, new, tmp_path):
    """A declined malformed parse must not turn all native semantic results into failures."""
    import json
    from pathlib import Path
    import intentumdiff
    from intentumdiff.rust_core import _load_backend
    wasm = str(Path(intentumdiff.__file__).parent / 'wasm')
    result = json.loads(_load_backend().live_diff_contents_json(
        str(tmp_path), filename, old, new, '{}', wasm))

    assert 'fallback' not in result
    assert 'fallback_code' not in result
    diff = result['diff']
    assert not diff['is_fallback'] and not diff['parse_errors']
    assert diff['has_semantic_changes'] and diff['changes']
    assert not diff['is_style_only']
