"""An exact engine SHA, not a moving branch, must be provisionable for CI."""
import runpy
import subprocess
import json
import hashlib
from pathlib import Path
import pytest


def test_stage_core_accepts_immutable_commit(tmp_path, monkeypatch):
    script = Path(__file__).resolve().parents[2] / "scripts" / "provision_build_inputs.py"
    stage = runpy.run_path(str(script))["stage_core"]
    source = tmp_path / "source"
    source.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(source), *args], text=True).strip()
    git("init")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    manifest = source / "crates/rust-core-host/Cargo.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("candidate one")
    git("add", ".")
    git("commit", "-m", "first candidate")
    sha = git("rev-parse", "HEAD")
    manifest.write_text("candidate two")
    git("commit", "-am", "later candidate")
    destination = tmp_path / "staged"
    monkeypatch.delenv("INTENTUMDIFF_CORE_DIR", raising=False)
    monkeypatch.setitem(stage.__globals__, "CORE_REPO", str(source))
    monkeypatch.setitem(stage.__globals__, "CORE_REF", sha)
    monkeypatch.setitem(stage.__globals__, "CORE_DEST", destination)
    stage(None)
    assert (destination / "crates/rust-core-host/Cargo.toml").read_text() == "candidate one"
    assert subprocess.check_output(["git", "-C", str(destination), "rev-parse", "HEAD"], text=True).strip() == sha


def test_registry_uses_reviewed_immutable_commit():
    script = Path(__file__).resolve().parents[2] / "scripts" / "provision_build_inputs.py"
    namespace = runpy.run_path(str(script))
    expected = "ab170e29337963b86146a1196ae9ab348d5206f3"  # Registry #45: dbt, OCaml, Java types
    seen = []
    def get(url, **kwargs):
        seen.append(url)
        assert url.endswith("/registry.yaml?ref=" + expected)
        assert kwargs["accept"] == "application/vnd.github.raw"
        return b"plugins: {}"
    assert namespace["load_reviewed_registry"](get, "https://api.github.com", "buchochelliq-labs") == {"plugins": {}}
    assert len(seen) == 1


def test_mirror_component_accepts_only_exact_registry_source_and_checksum(tmp_path):
    namespace = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "provision_build_inputs.py"))
    verify = namespace["verified_mirror_component"]
    slug = "python"
    name = "python_parser.wasm"
    ref = "a" * 40
    payload = b"reviewed parser wasm"
    digest = hashlib.sha256(payload).hexdigest()
    (tmp_path / name).write_bytes(payload)
    (tmp_path / "wasm_provenance.json").write_text(json.dumps({"artifacts": {
        name: {"sha256": digest, "source": {
            "commit": ref,
            "repository": "https://github.com/buchochelliq-labs/intentumdiff-python-parser",
        }}
    }}))

    checked = verify(slug, tmp_path, ref, digest)
    assert checked[:4] == (name, ref, digest, payload)
    assert verify(slug, tmp_path, "b" * 40, digest) is None

    with pytest.raises(RuntimeError, match="source/checksum disagrees"):
        verify(slug, tmp_path, ref, "0" * 64)
    (tmp_path / name).write_bytes(b"tampered")
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        verify(slug, tmp_path, ref, digest)


def _renderer_mirror(folder):
    """Write a published wheel's four renderers, and return their registry pins."""
    payloads = {f"{n}_renderer.wasm": f"reviewed {n}".encode() for n in ("html", "llm", "patch", "terminal")}
    pins = {name: hashlib.sha256(payload).hexdigest() for name, payload in payloads.items()}
    for name, payload in payloads.items():
        (folder / name).write_bytes(payload)
    (folder / "wasm_provenance.json").write_text(json.dumps({"artifacts": {
        name: {"sha256": pin, "source": {
            "abi_target": None, "artifact": "renderer-components", "artifact_archive_sha256": "d" * 64,
            "artifact_id": 7, "commit": "c" * 40,
            "repository": "https://github.com/buchochelliq-labs/intentumdiff-core",
        }} for name, pin in pins.items()
    }}))
    return payloads, pins


def test_mirror_renderers_accept_only_exact_registry_source_and_checksums(tmp_path):
    namespace = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "provision_build_inputs.py"))
    verify = namespace["verified_mirror_renderers"]
    payloads, pins = _renderer_mirror(tmp_path)
    args = ("intentumdiff-core", "c" * 40, "renderer-components")

    checked = verify(tmp_path, *args, pins)
    assert {name: payload for name, (payload, _) in checked.items()} == payloads
    # Another build, or no provenance: the caller goes on to the CI artifact.
    assert verify(tmp_path, args[0], "b" * 40, args[2], pins) is None
    assert verify(tmp_path / "absent", *args, pins) is None

    with pytest.raises(ValueError, match="source/checksum disagrees"):
        verify(tmp_path, *args, {**pins, "llm_renderer.wasm": "0" * 64})
    with pytest.raises(ValueError, match="source/checksum disagrees"):
        verify(tmp_path, "intentumdiff-other", *args[1:], pins)
    with pytest.raises(ValueError, match="incomplete pin inventory"):
        verify(tmp_path, *args, {"html_renderer.wasm": pins["html_renderer.wasm"]})
    (tmp_path / "patch_renderer.wasm").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="checksum mismatch"):
        verify(tmp_path, *args, pins)
    (tmp_path / "patch_renderer.wasm").unlink()
    with pytest.raises(ValueError, match="invalid mirror provenance"):
        verify(tmp_path, *args, pins)


@pytest.mark.parametrize("tampered", [False, True])
def test_an_expired_renderer_artifact_comes_from_the_published_wheel(tmp_path, monkeypatch, capsys, tampered):
    # Core keeps renderer artifacts for 30 days. The reviewed one expired on 2026-12-27 and
    # every build of an unchanged tree failed with "no renderer-components artifact".
    import urllib.error
    import urllib.request

    namespace = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "provision_build_inputs.py"))
    stage = namespace["stage_wasm_from_artifacts"]
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    payloads, pins = _renderer_mirror(mirror)
    if tampered:
        (mirror / "html_renderer.wasm").write_bytes(b"tampered")
    registry = {
        # No parser is reviewed here, so that only the renderers decide the result.
        "plugins": {"intentumdiff-other": {"wasm_checksums": {"other.wasm": "0" * 64}}},
        "renderer_components": {"repository": "intentumdiff-core", "ref": "c" * 40,
                                "artifact": "renderer-components", "wasm_checksums": pins},
    }
    attested = []
    monkeypatch.setitem(stage.__globals__, "load_reviewed_registry", lambda get, api, org: registry)
    monkeypatch.setitem(stage.__globals__, "WASM_DEST", tmp_path / "wasm")
    monkeypatch.setitem(stage.__globals__, "write_reviewed_wasm_manifest",
                        lambda folder, parsers, renderers, sources: attested.append(sources) or folder)

    class Opener:
        def open(self, req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: Opener())

    missing = stage("token", mirror_dir=mirror)

    if tampered:
        assert missing == 1 and not attested
        assert "checksum mismatch for html_renderer.wasm" in capsys.readouterr().out
        assert not list((tmp_path / "wasm").glob("*.wasm"))
        return
    assert missing == 0
    assert {p.name: p.read_bytes() for p in (tmp_path / "wasm").glob("*.wasm")} == payloads
    assert {name: source["artifact_id"] for name, source in attested[0].items()} == dict.fromkeys(pins, 7)


def test_parser_set_comes_from_the_registry_not_the_org_listing(tmp_path, monkeypatch, capsys):
    # A parser repo created in the org before it is in the registry
    # (intentumdiff-metaforge-parser, 2026-12-06) failed every build of an unchanged
    # tree with "registry has no immutable parser source commit". The registry alone
    # decides which parsers are provisioned; the org's repo listing is never read.
    import urllib.error
    import urllib.request

    namespace = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "provision_build_inputs.py"))
    stage = namespace["stage_wasm_from_artifacts"]
    registry = {
        "plugins": {"intentumdiff-reviewed-parser": {"wasm_checksums": {"reviewed_parser.wasm": "0" * 64}}},
        "renderer_components": {
            "repository": "intentumdiff-core", "ref": "c" * 40, "artifact": "renderer-components",
            "wasm_checksums": {f"{n}_renderer.wasm": "1" * 64 for n in ("html", "llm", "patch", "terminal")},
        },
    }
    monkeypatch.setitem(stage.__globals__, "load_reviewed_registry", lambda get, api, org: registry)
    monkeypatch.setitem(stage.__globals__, "REQUIRED_RENDERER_FILES", set(registry["renderer_components"]["wasm_checksums"]))
    monkeypatch.setitem(stage.__globals__, "WASM_DEST", tmp_path / "wasm")
    requested = []

    class Opener:
        def open(self, req, timeout=None):
            requested.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: Opener())

    missing = stage("token")

    assert not [url for url in requested if "/orgs/" in url]
    out = capsys.readouterr().out
    assert "parser repos: 1 (from the registry)" in out
    # Only the registry's parser is considered; it has no pinned ref, so it is reported.
    assert "('intentumdiff-reviewed-parser', 'registry has no immutable parser source commit')" in out
    assert "metaforge" not in out
    assert missing >= 1
