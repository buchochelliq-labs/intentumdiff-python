from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


def _load_namespace_check():
    script = Path(__file__).resolve().parents[2] / "scripts" / "check_release_namespaces.py"
    spec = importlib.util.spec_from_file_location("check_release_namespaces", script)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_default_probes_use_intentumdiff_identity() -> None:
    helper = _load_namespace_check()

    probes = {probe.id: probe for probe in helper.default_probes()}

    assert probes["github-owner"].url == "https://github.com/buchochelliq-labs"
    assert probes["github-owner"].visible_statuses == (200,)
    assert probes["pypi-project"].url == "https://pypi.org/pypi/intentumdiff/json"
    assert probes["github-repo"].url == "https://github.com/buchochelliq-labs/intentumdiff"
    assert probes["github-repo"].visible_statuses == (200,)
    assert (
        probes["github-plugin-repo"].url
        == "https://github.com/buchochelliq-labs/intentumdiff-registry"
    )
    assert probes["github-plugin-repo"].visible_statuses == (200,)
    assert (
        probes["vs-marketplace-extension"].url
        == "https://marketplace.visualstudio.com/items?itemName=buchochelliq-labs.intentumdiff"
    )
    assert probes["open-vsx-extension"].url == "https://open-vsx.org/api/buchochelliq-labs/intentumdiff"


def test_collect_results_classifies_available_taken_and_unknown() -> None:
    helper = _load_namespace_check()
    probes = [
        helper.NamespaceProbe(
            "owner",
            "Visible owner",
            "https://example.test/owner",
            visible_statuses=(200,),
            taken_statuses=(),
        ),
        helper.NamespaceProbe("missing", "Missing name", "https://example.test/missing"),
        helper.NamespaceProbe("existing", "Existing name", "https://example.test/existing"),
        helper.NamespaceProbe("odd", "Odd response", "https://example.test/odd"),
    ]

    def fake_status(url: str, timeout: float) -> int:
        assert timeout == 0.25
        return {
            "https://example.test/owner": 200,
            "https://example.test/missing": 404,
            "https://example.test/existing": 200,
            "https://example.test/odd": 403,
        }[url]

    results = {result.id: result for result in helper.collect_results(probes, timeout=0.25, get_status=fake_status)}

    assert results["owner"].status == "visible"
    assert "confirm ownership" in results["owner"].detail
    assert results["missing"].status == "available"
    assert "no public listing" in results["missing"].detail
    assert results["existing"].status == "taken"
    assert "already visible" in results["existing"].detail
    assert results["odd"].status == "unknown"
    assert "manual review" in results["odd"].detail


def test_collect_results_marks_network_failures_unknown() -> None:
    helper = _load_namespace_check()
    probes = [helper.NamespaceProbe("offline", "Offline name", "https://example.test/offline")]

    def failing_status(url: str, timeout: float) -> int:
        raise OSError("offline")

    result = helper.collect_results(probes, get_status=failing_status)[0]

    assert result.status == "unknown"
    assert "offline" in result.detail


def test_main_json_reports_results_and_nonzero_for_taken(monkeypatch, capsys) -> None:
    helper = _load_namespace_check()

    def fake_collect_results(probes, *, timeout=10.0, get_status=helper.http_status):
        return [
            helper.NamespaceResult(
                id="pypi-project",
                label="PyPI project intentumdiff",
                status="taken",
                detail="HTTP 200: public listing or namespace is already visible.",
                url="https://pypi.org/pypi/intentumdiff/json",
                note="",
            )
        ]

    monkeypatch.setattr(helper, "collect_results", fake_collect_results)

    exit_code = helper.main(["--json"])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 1
    assert payload[0]["id"] == "pypi-project"
    assert payload[0]["status"] == "taken"


def test_publish_workflow_has_testpypi_trusted_publisher_lane() -> None:
    """Promotion publishes previously tested bytes; manual runs cannot reach production."""
    workflow = (
        Path(__file__).resolve().parents[2] / ".github" / "workflows" / "publish.yml"
    ).read_text()
    import yaml
    jobs = yaml.safe_load(workflow)["jobs"]
    production = jobs["publish"]
    testpypi = jobs["publish-testpypi"]

    # Production publishes only from a tag: a repo release's own tag push, or the
    # orchestrator's dispatch on its tag. Rehearsals and deferred tag pushes never do.
    assert production["needs"] == ["mode", "promote"]
    assert production["if"] == (
        "startsWith(github.ref, 'refs/tags/v') "
        "&& ((github.event_name == 'push' && needs.mode.outputs.mode == 'repo') "
        "|| (github.event_name == 'workflow_dispatch' && needs.mode.outputs.mode == 'orchestrated'))"
    )
    assert testpypi["needs"] == ["mode", "promote"]
    assert testpypi["if"] == (
        "github.event_name == 'workflow_dispatch' && inputs.publish_testpypi && !inputs.dry_run "
        "&& needs.mode.outputs.mode == 'rehearsal'"
    )
    assert jobs["promote"]["if"] == (
        "needs.mode.outputs.mode != 'deferred' && needs.mode.outputs.mode != 'none'"
    )
    # The release mode is the orchestrator's decision (intentumdiff-release). This
    # repository only reads the tag's marker, in shell: no Python release logic here.
    assert "intentumdiff-release-contract: 1" in workflow
    assert "Release-Orchestrator:" in workflow
    assert "release_mode.py" not in workflow
    assert not (Path(__file__).resolve().parents[2] / "scripts" / "release_mode.py").exists()
    for name in ("RUN_ID", "SOURCE_SHA", "CORE_SHA", "WHEELS_JSON"):
        assert f"inputs.orchestrator_run == '' && (inputs." in workflow
        assert f"|| vars.INTENTUMDIFF_PYPI_{name}) ||" in workflow, name
    assert "name: testpypi" in workflow
    assert "repository-url: https://test.pypi.org/legacy/" in workflow
    assert "dry_run:" in workflow and "default: true" in workflow

    assert "python scripts/promote_reviewed_wheels.py metadata" in workflow
    assert "python scripts/promote_reviewed_wheels.py wheels" in workflow
    assert "artifact-ids: ${{ steps.candidate.outputs.artifact_ids }}" in workflow
    assert "run-id: ${{ env.REVIEWED_RUN_ID }}" in workflow
    assert "REVIEWED_SOURCE_SHA:" in workflow
    assert "REVIEWED_CORE_SHA:" in workflow
    assert "REVIEWED_WHEELS_JSON:" in workflow
    assert "sha256sum --check reviewed-wheels.sha256" in workflow
    assert "name: reviewed-pypi-wheels" in workflow
    for tag in (".*manylinux.*x86_64.*", "macosx_.*", "win_amd64", "win_arm64"):
        assert f'--expected-platform-pattern "{tag}"' in workflow
    assert "maturin build" not in workflow
    assert "pip wheel " not in workflow
    assert "python scripts/set_release_version.py" not in workflow
    assert "attest-build-provenance" not in workflow
    assert "attestations: write" not in workflow
    assert "attestations: true" not in workflow
    assert workflow.count("attestations: false") == 2
