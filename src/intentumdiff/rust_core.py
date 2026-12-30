"""Thin transport adapter over the authoritative Rust engine's C ABI.

Maturin packages the cffi wheel. Python marshals public DTOs and host inputs;
shared decisions belong to Rust, never a Python fallback correctness engine.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from intentumdiff.core.models import (
    FUEL_UNLIMITED,
    Change,
    ChangeGroup,
    ChangeType,
    DiffConfig,
    SemanticDiff,
    SemanticNode,
)

logger = logging.getLogger(__name__)

_COMPLETE_STATUS = "complete"
_BATCH_ENGINE = "rust_core_batch_v4"
@dataclass(frozen=True)
class RustCoreBatchAttempt:
    diff: SemanticDiff | None = None
    fallback_reason: str = ""
    backend_version: str = ""
    invalid_output: bool = False  # An invalid claimed-success Rust DTO is never a normal decline.

    @property
    def used(self) -> bool:
        return self.diff is not None


@dataclass(frozen=True)
class RustCoreBatchDiffsAttempt:
    diffs: dict[int, SemanticDiff] = field(default_factory=dict)
    fallback_reasons: dict[int, str] = field(default_factory=dict)
    batch_metadata: dict[str, Any] = field(default_factory=dict)
    adapter_phase_timings: list[dict[str, Any]] = field(default_factory=list)
    backend_version: str = ""
    fallback_reason: str = ""
    invalid_output: bool = False

    @property
    def used(self) -> bool:
        return bool(self.diffs)


def _pyo3_extension_module_name() -> str | None:
    """Return the importable name of the compiled PyO3 extension, or ``None``.

    Uses ``find_spec`` (never ``import``) and requires the spec's ``origin`` to be a compiled
    extension file (``.pyd``/``.so``), so it detects the real PyO3 build (dev / maturin) while
    NOT executing anything in the PyO3-free cdylib wheel — where ``intentumdiff.intentumdiff_rust_core``
    is a package (its ``__init__`` is the unused cffi wrapper), not an extension module.
    """
    import importlib.machinery  # noqa: PLC0415
    import importlib.util  # noqa: PLC0415

    ext_suffixes = tuple(importlib.machinery.EXTENSION_SUFFIXES)
    # Cover both layouts: the .pyd bundled inside the `intentumdiff` package (release pyo3 wheel:
    # `intentumdiff.intentumdiff_rust_core`) and the standalone maturin package whose extension is the
    # like-named submodule (dev: `intentumdiff_rust_core.intentumdiff_rust_core`).
    for module_name in (
        "intentumdiff.intentumdiff_rust_core",
        "intentumdiff_rust_core.intentumdiff_rust_core",
        "intentumdiff_rust_core",
    ):
        try:
            spec = importlib.util.find_spec(module_name)
        except (ModuleNotFoundError, ValueError, ImportError):
            continue
        if spec is not None and spec.origin and spec.origin.endswith(ext_suffixes):
            return module_name
    return None


def _load_backend() -> Any:
    # Maturin packages a plain C-ABI cdylib. A .so suffix does not make it
    # a Python extension; importing it would require a nonexistent PyInit export.
    return _ctypes_backend()



# ── Stateless C-ABI accessor (intentumdiff_call) ───────────────────────────────────────────────
# The compiled core exports the language-agnostic C ABI (`intentumdiff_call`/`intentumdiff_free`,
# ungated) alongside the PyO3 module, so the SAME artifact serves both. Handlers reachable ONLY
# over the C ABI (the stateless `cache_*` store surface — there is no PyO3 pyfunction for them)
# are driven through here. This is also the seam the full ctypes binding (B.5) grows from as the
# remaining stateless functions migrate off PyO3.
_C_ABI_LIB: Any = None


def _extension_path() -> str:
    """Filesystem path to the compiled core that exports the C ABI (`intentumdiff_call`).

    Handles both shapes: the PyO3 extension (dev / maturin build — a ``.pyd``/``.so`` module) and
    the bare cdylib shipped as a data file in the PyO3-free wheel
    (``intentumdiff/intentumdiff_rust_core/intentumdiff_rust_core.{dll,so,dylib}``). Uses ``find_spec``
    throughout — never ``import`` — so the cdylib wheel's cffi wrapper ``__init__`` never runs.
    """
    import importlib.machinery  # noqa: PLC0415
    import importlib.util  # noqa: PLC0415

    ext_suffixes = tuple(importlib.machinery.EXTENSION_SUFFIXES)
    lib_suffixes = (".dll", ".so", ".dylib")
    # 1. The compiled PyO3 extension module — its origin IS the shared object.
    name = _pyo3_extension_module_name()
    if name is not None:
        spec = importlib.util.find_spec(name)
        if spec is not None and spec.origin:
            return spec.origin
    # 2. The bare cdylib: search the intentumdiff_rust_core subpackage dir (and the intentumdiff package
    #    dir) for `*intentumdiff_rust_core*.{dll,so,dylib}`, via find_spec locations.
    search_dirs: list[str] = []
    for package_name in ("intentumdiff.intentumdiff_rust_core", "intentumdiff_rust_core", "intentumdiff"):
        try:
            spec = importlib.util.find_spec(package_name)
        except (ModuleNotFoundError, ValueError):
            continue
        if spec is None:
            continue
        locations = list(spec.submodule_search_locations or [])
        if locations:
            search_dirs.extend(locations)
        elif spec.origin and spec.origin not in ("built-in", "namespace"):
            search_dirs.append(os.path.dirname(spec.origin))
    for directory in search_dirs:
        try:
            entries = sorted(os.listdir(directory))
        except OSError:
            continue
        for entry in entries:
            if "intentumdiff_rust_core" in entry and (
                entry.endswith(lib_suffixes) or entry.endswith(ext_suffixes)
            ):
                return os.path.join(directory, entry)
    raise RuntimeError("intentumdiff_rust_core compiled core not found for the C ABI")


def _c_abi_lib() -> Any:
    global _C_ABI_LIB
    if _C_ABI_LIB is None:
        import ctypes  # noqa: PLC0415

        lib = ctypes.CDLL(_extension_path())
        lib.intentumdiff_call.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        lib.intentumdiff_call.restype = ctypes.c_void_p
        lib.intentumdiff_free.argtypes = [ctypes.c_void_p]
        lib.intentumdiff_free.restype = None
        _C_ABI_LIB = lib
    return _C_ABI_LIB


class _InvalidNativeCAbiEnvelope(RuntimeError):
    """Corrupted C ABI response: a different Rust route must not mask the failure."""


class _NativeCAbiOperationFailure(Exception):
    """Rust returned an operation error, not a Rust-controlled fallback status.

    This marker preserves each historical Python exception category via the
    subclasses below while preventing the adapter from mistaking raised native
    failures for an explicit status="fallback" result (#219).
    """


class _NativeCAbiNotFoundError(FileNotFoundError, _NativeCAbiOperationFailure):
    """Native not_found error with its existing FileNotFoundError contract."""


class _NativeCAbiValueError(ValueError, _NativeCAbiOperationFailure):
    """Native input error with its existing ValueError contract."""


class _NativeCAbiInternalError(RuntimeError, _NativeCAbiOperationFailure):
    """Native internal/panic error with its existing RuntimeError contract."""


class CoreSizeLimitError(_NativeCAbiValueError):
    """Core refused an input, tree or parser output over a configured byte limit.

    Core reports these as ``error_type: "size_limit"`` and its message names the diff-config
    setting that raises the limit (``max_cst_bytes`` / ``max_plugin_output_bytes``). It
    subclasses the ``ValueError`` these errors raised before core #308, so existing
    ``except ValueError`` callers keep working.
    """


def _c_abi_call(name: str, *args: Any) -> Any:
    """Invoke a C-ABI handler by name; return its ``result`` or re-raise the classified error.

    `error_type` maps to the exception the PyO3 wrappers raised: ``not_found`` →
    ``FileNotFoundError`` (the git readers' only non-``ValueError``), ``size_limit`` →
    ``CoreSizeLimitError`` (a ``ValueError``), everything else → ``ValueError``. Panics
    surface as ``RuntimeError``.
    """
    import ctypes  # noqa: PLC0415

    lib = _c_abi_lib()
    # `bytes` args cross the ABI as a JSON array of byte values (the C ABI's `Vec<u8>` shape —
    # e.g. detect_content_type's head slice), since raw bytes are not JSON-serialisable.
    payload = [list(a) if isinstance(a, (bytes, bytearray)) else a for a in args]
    ptr = lib.intentumdiff_call(
        name.encode("utf-8"), json.dumps(payload).encode("utf-8")
    )
    if not ptr:
        raise _InvalidNativeCAbiEnvelope(
            f"intentumdiff_call({name!r}) returned NULL (allocation failure)"
        )
    try:
        raw = ctypes.cast(ptr, ctypes.c_char_p).value
    finally:
        lib.intentumdiff_free(ptr)
    try:
        envelope = json.loads((raw or b"").decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError) as exc:
        raise _InvalidNativeCAbiEnvelope(
            f"invalid C ABI envelope for {name!r}: malformed JSON: {exc}"
        ) from exc
    # Only the Rust ABI can certify success. A malformed envelope must not
    # manufacture a None (or other truthy) result for a successful operation.
    if not isinstance(envelope, dict) or type(envelope.get("ok")) is not bool:
        raise _InvalidNativeCAbiEnvelope(
            f"invalid C ABI envelope for {name!r}: expected a boolean 'ok'"
        )
    if envelope["ok"]:
        if "result" not in envelope:
            raise _InvalidNativeCAbiEnvelope(
                f"invalid C ABI envelope for {name!r}: success missing 'result'"
            )
        return envelope["result"]
    # The current Rust Core C ABI always emits both fields on a decline.
    # Missing or incorrectly typed errors are corrupted transport, not an
    # explicit decline that Python may route around.
    message = envelope.get("error")
    kind = envelope.get("error_type")
    if not isinstance(message, str) or not isinstance(kind, str) or kind not in (
        "not_found", "internal", "value_error", "bad_request", "size_limit"
    ):
        raise _InvalidNativeCAbiEnvelope(
            f"invalid C ABI envelope for {name!r}: malformed error fields"
        )
    if kind == "not_found":
        raise _NativeCAbiNotFoundError(message)
    if kind == "internal":
        raise _NativeCAbiInternalError(message)
    if kind == "size_limit":
        raise CoreSizeLimitError(message)
    raise _NativeCAbiValueError(message)


class _CtypesBackend:
    """Pure-ctypes stand-in for the PyO3 module (#B.5): every attribute is a function that routes
    through the C ABI. `getattr(backend, fn)` returns a callable — the code's ``getattr(..., None)``
    guards always take the present-branch, which is correct since the C ABI covers the full
    stateless pyfunction surface.

    Naming: the C-ABI handler names dropped the Python-transport ``_json`` suffix (``finalize_review``
    for the pyfunction ``finalize_review_json``), so a trailing ``_json`` is stripped.

    Result encoding: ``_c_abi_call`` returns the *parsed* ``result``. The PyO3 pyfunctions were
    heterogeneous — some returned native values used directly (``supports_language`` -> bool,
    ``validate_dep_hashes`` -> list, ``version`` -> str), others returned a JSON *string* the caller
    ``json.loads``/``model_validate_json`` (``changed_sources_json``, ``diff_batch``, every ``*_json``
    review/diff). The parsed value is already correct for the former; the latter are re-serialized
    with ``json.dumps`` so the caller's parse still works. ``_RAW_HANDLERS`` is the (small) native set.
    """

    _RAW_HANDLERS = frozenset({
        "version",
        "supports_language",
        "git_repo_toplevel",
        "cache_make_key",
        "cache_parse_key",
        "cache_diff_key",
        "cache_hover_map_key",
        "validate_registry_ref",
        "validate_dep_hashes",
        "find_intentumdiff_config_path",
        "vcs_backend_resolve_root",
        "vcs_backend_merge_base",
    })

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        handler = name[:-5] if name.endswith("_json") else name
        if handler == "vcs_backend_get_blob":
            # The C ABI wraps blob content in {"content": …} so JSON-valued content is not
            # re-parsed by the envelope; the caller wants the bare string.
            def _blob(*args: Any) -> str:
                return _c_abi_call("vcs_backend_get_blob", *args)["content"]

            return _blob
        if handler == "register_user_xml_dialects":
            # The pyfunction takes a JSON *string*; the C-ABI handler takes the parsed array.
            def _register(dialects_json: str) -> Any:
                return _c_abi_call("register_user_xml_dialects", json.loads(dialects_json))

            return _register
        raw = handler in self._RAW_HANDLERS

        def _call(*args: Any, _handler: str = handler, _raw: bool = raw) -> Any:
            result = _c_abi_call(_handler, *args)
            return result if _raw else json.dumps(result)

        return _call


_CTYPES_BACKEND: _CtypesBackend | None = None


def _ctypes_backend() -> _CtypesBackend:
    global _CTYPES_BACKEND
    if _CTYPES_BACKEND is None:
        _CTYPES_BACKEND = _CtypesBackend()
    return _CTYPES_BACKEND


def enrich_node_facts(tree: SemanticNode) -> SemanticNode:
    """Request authoritative language-agnostic NodeFacts enrichment from Rust.

    Rust supplies structural facts for every shipped parser. Returning the input
    tree after an engine error can silently lose intent evidence, so the 0.0.2
    boundary rejects missing handlers and malformed responses instead of
    manufacturing successful un-enriched output. A valid no-op is supported.
    """
    try:
        enrich = getattr(_load_backend(), "enrich_node_facts_json", None)
        if not callable(enrich):
            raise RuntimeError("required Rust node facts handler is unavailable")
        return SemanticNode.model_validate_json(enrich(tree.model_dump_json()))
    except Exception as exc:  # noqa: BLE001 - native failures must never become success.
        raise RuntimeError(f"Rust node facts enrichment failed: {exc}") from exc


def collect_lsp_hover_targets(root: SemanticNode, source: str) -> list[tuple[str, int, int]]:
    """Rust-owned selection and UTF-8 byte to UTF-16 protocol conversion."""
    data = _required_engine_json(
        "lsp_collect_utf16_hover_targets_json", root.model_dump_json(), source, result_type=list,
    )
    return _hover_target_dtos(data)


def attach_lsp_type_map(root: SemanticNode, type_map: dict[str, str]) -> SemanticNode:
    """Attach host-observed LSP type DTOs using the Rust C ABI, never Python tree mutation."""
    response = _required_engine_json(
        "lsp_attach_type_map_json",
        root.model_dump_json(),
        json.dumps(type_map, sort_keys=True),
        result_type=dict,
    )
    try:
        return SemanticNode.model_validate(response)
    except ValidationError as exc:
        raise RuntimeError("Rust LSP type-map attachment returned invalid tree DTO") from exc


def _hover_target_dtos(data: list[Any]) -> list[tuple[str, int, int]]:
    targets = []
    for item in data:
        if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                or type(item.get("line")) is not int or type(item.get("col")) is not int
                or item["line"] < 0 or item["col"] < 0):
            raise RuntimeError("Rust hover-target response has an invalid target DTO")
        targets.append((item["id"], item["line"], item["col"]))
    return targets


def try_rust_finalize_review(
    *,
    old_tree: SemanticNode,
    new_tree: SemanticNode,
    old_source: str,
    new_source: str,
    language: str,
    config: DiffConfig,
    collect_trace: bool = False,
) -> dict[str, Any] | None:
    """Route the per-stage draft finalization through the Rust core (issue #57).

    Runs the SAME refine+finalize pipeline as the certified batch from the provided
    semantic trees. Only an explicit Rust tree-size guard may decline.
    """
    try:
        backend = _load_backend()
        finalize_fn = getattr(backend, "finalize_review_json", None)
        if not callable(finalize_fn):
            raise RuntimeError("required Rust finalize_review_json handler is unavailable")
        config_json = json.dumps(
            {
                "min_height": config.min_height,
                "min_similarity": config.min_similarity,
                "max_nodes": config.max_nodes,
                "collect_trace": collect_trace,
                "fallback_to_token_diff": config.fallback_to_token_diff,
                "ignore_style": config.ignore_style,
                "detect_refactorings": config.detect_refactorings,
                "approx_move_threshold": config.approx_move_threshold,
                "leaf_text_diff": config.leaf_text_diff,
                "extra_trivia_types": config.extra_trivia_types,
            }
        )
        data = json.loads(
            finalize_fn(
                old_tree.model_dump_json(),
                new_tree.model_dump_json(),
                old_source,
                new_source,
                language,
                config_json,
            )
        )
        # The authoritative Rust finalize_review_impl emits explicit arrays and
        # booleans on every successful response. Never turn a missing or malformed
        # field into an empty/style-only result: that silently discards engine
        # evidence and can misclassify meaningful edits.
        if not isinstance(data, dict) or type(data.get("used")) is not bool:
            raise ValueError("invalid Rust finalize response: 'used' must be a boolean")
        if not data["used"]:
            # The only explicit Rust decline is the max-nodes guard.
            if data.get("reason") != "tree_too_large":
                raise ValueError("invalid Rust finalize response: unexpected decline")
            return None

        for key in ("changes", "change_groups", "ignored_style_changes"):
            if not isinstance(data.get(key), list):
                raise ValueError(f"invalid Rust finalize response: '{key}' must be an array")
        for key in ("is_style_only", "no_surviving_changes"):
            if type(data.get(key)) is not bool:
                raise ValueError(f"invalid Rust finalize response: '{key}' must be a boolean")

        ignored = data["ignored_style_changes"]
        if any(not isinstance(item, dict) for item in ignored):
            raise ValueError("invalid Rust finalize response: malformed ignored-style item")
        # Trace is optional: Rust omits it for parse-error/source-lifecycle
        # responses, but when present it must be a well-formed array.
        trace = data.get("trace", [])
        if not isinstance(trace, list) or any(not isinstance(item, dict) for item in trace):
            raise ValueError("invalid Rust finalize response: malformed trace")
        fallback_diff = data.get("fallback_diff")
        if fallback_diff is not None and not isinstance(fallback_diff, dict):
            raise ValueError("invalid Rust finalize response: malformed fallback_diff")
        # Core #252: the proof rule and the suppression record go back to
        # complete_routed_review verbatim, so core (not Python) states completeness.
        proof = data.get("equivalence_proof")
        if proof is not None and not isinstance(proof, str):
            raise ValueError("invalid Rust finalize response: malformed equivalence_proof")
        suppression_trace = data.get("suppression_trace")
        if suppression_trace is not None and not isinstance(suppression_trace, list):
            raise ValueError("invalid Rust finalize response: malformed suppression_trace")

        return {
            "fallback_diff": (
                SemanticDiff.model_validate(_require_complete_batch_diff_dto(fallback_diff))
                if fallback_diff is not None else None
            ),
            "changes": [Change.model_validate(item) for item in
                        _require_source_anchored_changes(data["changes"], "Rust finalize review")],
            "change_groups": [ChangeGroup.model_validate(item) for item in data["change_groups"]],
            "is_style_only": data["is_style_only"],
            "no_surviving_changes": data["no_surviving_changes"],
            "ignored_style_changes": [dict(item) for item in ignored],
            "trace": [dict(item) for item in trace],
            "equivalence_proof": proof,
            "suppression_trace": suppression_trace,
        }
    except Exception as exc:  # noqa: BLE001 - an engine failure is not an unsupported decline.
        raise RuntimeError(f"Rust finalize review failed: {exc}") from exc


def complete_routed_review(*, finalized: dict[str, Any], old_tree: SemanticNode,
                           new_tree: SemanticNode, old_source: str, new_source: str,
                           old_filename: str, new_filename: str, language: str,
                           schema_metadata: dict[str, Any] | None = None,
                           compile_metadata: dict[str, Any] | None = None) -> SemanticDiff:
    """Marshal routed review inputs; the Rust engine owns final meaning and evidence."""
    payload = dict(finalized)
    for field in ("changes", "change_groups"):
        payload[field] = [item.model_dump(mode="json") for item in finalized[field]]
    # Rust owns the final inventories and semantic flags. Pydantic defaults
    # must never turn a truncated claimed-complete Rust response into a
    # successful no-change or style-only result (#208).
    response = _c_abi_call("complete_routed_review", json.dumps({
        "finalized": payload, "old_tree": old_tree.model_dump(mode="json"),
        "new_tree": new_tree.model_dump(mode="json"), "old_source": old_source,
        "new_source": new_source, "old_filename": old_filename, "new_filename": new_filename,
        "language": language, "schema_metadata": schema_metadata, "compile_metadata": compile_metadata,
    }))
    return SemanticDiff.model_validate(_require_complete_batch_diff_dto(response))


def source_fallback_diff(old: str, new: str, old_filename: str, new_filename: str,
                         language: str, reason: str = "parse_errors") -> SemanticDiff:
    """Shared source comparison; Python only marshals the C ABI."""
    # Rust owns source fallback classification, inventories, style and spans.
    # Decode before Pydantic to prevent its defaults from hiding a truncated
    # claimed-complete Rust response (#210).
    raw = _load_backend().source_fallback_diff_json(
        old, new, old_filename, new_filename, language, reason
    )
    return SemanticDiff.model_validate(_require_complete_batch_diff_dto(json.loads(raw)))


def plugin_parse_error_review(old: str, new: str, old_filename: str, new_filename: str,
                              language: str, side: str, message: str,
                              config: DiffConfig) -> SemanticDiff | None:
    """Rust's review of a pair a parser could not read (core #314); ``None`` = Rust declined."""
    raw = _c_abi_call(
        "plugin_parse_error_review", old, new, old_filename, new_filename, language, side,
        message, json.dumps(config.model_dump(mode="json")),
    )
    data = json.loads(raw) if isinstance(raw, str) else raw
    if data.get("declined") is True:
        return None
    return SemanticDiff.model_validate(_require_complete_batch_diff_dto(data["diff"]))


def _decode_rust_boolean(payload: str, handler: str) -> bool:
    """Validate Rust's boolean DTO without Python truthiness reinterpretation."""
    decoded = json.loads(payload)
    if type(decoded) is not bool:
        raise ValueError(f"Rust {handler} must return a JSON boolean, got {type(decoded).__name__}")
    return decoded


def parse_errors_present(source: str, tree_json: str, language: str) -> bool:
    return _decode_rust_boolean(
        _load_backend().parse_errors_present_json(source, tree_json, language),
        "parse_errors_present",
    )


def enrich_literal_labels(tree: SemanticNode, source: str) -> SemanticNode:
    """Source-label enrichment owned by the shared Rust engine."""
    return SemanticNode.model_validate_json(
        _load_backend().enrich_literal_labels_json(tree.model_dump_json(), source)
    )


def review_trees_equivalent(old_tree: SemanticNode, new_tree: SemanticNode) -> bool:
    """Ask core for conservative review equivalence, including literal whitespace."""
    return _decode_rust_boolean(
        _load_backend().review_trees_equivalent_json(
            old_tree.model_dump_json(), new_tree.model_dump_json()
        ),
        "review_trees_equivalent",
    )


def try_rust_profile_label_enrichment(
    tree: SemanticNode,
    source: str,
    language: str,
    identity_fields: tuple[str, ...] = (),
) -> SemanticNode:
    """Request authoritative Rust profile-label enrichment for a supported parser.

    A missing backend handler is a contract failure, not an empty/no-op
    enrichment: silently returning an un-enriched tree can alter matching and
    suppress meaningful changes in the release candidate.
    """
    try:
        backend = _load_backend()
        enrich_fn = getattr(backend, "enrich_profile_labels_json", None)
        if not callable(enrich_fn):
            raise RuntimeError("required Rust profile enrichment handler is unavailable")
        return SemanticNode.model_validate_json(
            enrich_fn(tree.model_dump_json(), source, language, list(identity_fields))
        )
    except Exception as exc:  # noqa: BLE001 - an engine failure is not an unsupported decline.
        raise RuntimeError(f"Rust profile enrichment failed: {exc}") from exc


def _required_engine_json(
    handler: str, *args: Any, result_type: type | tuple[type, ...]
) -> Any:
    """Marshal a required engine operation; failures cannot become empty success."""
    try:
        operation = getattr(_load_backend(), handler, None)
        if not callable(operation):
            raise RuntimeError("required handler is unavailable")
        result = json.loads(operation(*args))
        if isinstance(result, dict) and "error" in result:
            raise RuntimeError(str(result["error"]))
        if not isinstance(result, result_type):
            raise ValueError(f"expected {result_type} result")
        return result
    except Exception as exc:
        raise RuntimeError(f"Rust engine operation {handler} failed: {exc}") from exc


def dialect_parser(filename: str, sources: tuple[str, str], config: Any, language_hint: str | None,
                   plugin_id: str | None, wasm_path: str, language: str, known: Any) -> tuple[str, str]:
    """Transport core's second look at a file whose name several languages share, such as ``.sql``.

    Core reads both whole versions. Its answer stands if the parser is one of the *known* paths.
    """
    wasm_dir = str(Path(wasm_path).parent)
    request = {**config.model_dump(mode="json"), "language_hint": language_hint, "plugin_id": plugin_id}
    found = _required_engine_json("dialect_parser", filename, *sources, json.dumps(request),
                                  wasm_dir, language, wasm_path, result_type=dict)
    path = str(Path(found["wasm_path"]).resolve()) if found["wasm_path"] else wasm_path
    return (path, found["language"]) if path in known else (wasm_path, language)


def impact_review(repo_path: str, old_ref: str, new_ref: str, depth: int = 1) -> dict[str, Any]:
    """Transport core's impact graph for a Git change: who uses what it deleted or re-signed."""
    return _required_engine_json("impact_review", repo_path, old_ref, new_ref, depth, result_type=dict)


def mcp_answer(message: str, root: str, wasm_dir: str = "") -> str | None:
    """Transport core's reply to one Model Context Protocol message, None when it needs none."""
    reply = (str, type(None))
    return _required_engine_json("mcp_answer", message, root, wasm_dir, result_type=reply)


def review_trees(
    old_dir: str, new_dir: str, config_json: str = "{}", wasm_dir: str = ""
) -> dict[str, Any]:
    """Transport core's review of every file that differs between two folders (core #345).

    The answer has ``commit_diff`` and ``metadata``, or ``fallback`` when core declined.
    """
    return _required_engine_json(
        "review_trees", old_dir, new_dir, config_json, wasm_dir, result_type=dict
    )


def review_file_pairs(
    pairs: list[dict[str, Any]], policy_root: str, config_json: str = "{}", wasm_dir: str = ""
) -> dict[str, Any]:
    """Transport core's review of files listed as ``{old_path, new_path, old, new}`` (core #345).

    ``old`` and ``new`` are files on disk, or None. The answer is that of :func:`review_trees`.
    """
    return _required_engine_json(
        "review_file_pairs", json.dumps(pairs), policy_root, config_json, wasm_dir,
        result_type=dict,
    )


def render_cli_commit_review(review: dict[str, Any], *, as_json: bool) -> dict[str, str]:
    """Transport what core's ``tree`` and ``pairs`` commands print: ``stdout`` and ``stderr``."""
    request = json.dumps({"review": review, "json": as_json})
    return _required_engine_json("render_cli_commit_review", request, result_type=dict)


def render_cli_impact(graph: dict[str, Any], *, width: int, color: bool) -> str:
    """Transport core's terminal text for an :func:`impact_review` graph."""
    request = json.dumps({"graph": graph, "width": width, "color": color})
    return _required_engine_json("render_cli_impact", request, result_type=str)


def render_cli_review(diff: SemanticDiff, *, width: int, color: bool) -> str:
    """Transport an authoritative DTO to Rust's rs-rich presentation renderer."""
    request = {"diff": diff.model_dump(mode="json"), "width": width, "color": color}
    return _required_engine_json("render_cli_review", json.dumps(request), result_type=str)


def fuel_budget(plugin_fuel: int, content_len: int) -> int:
    """Transport core's content-scaled Wasm fuel policy (``fuel_budget``, #308).

    Core answers ``{"fuel": u64}`` or ``{"fuel": null}`` (unlimited, a negative
    ``plugin_fuel``); ``null`` is returned as the binding's ``FUEL_UNLIMITED`` (-1).
    """
    config_json = json.dumps({"plugin_fuel": plugin_fuel})
    result = _required_engine_json("fuel_budget", config_json, content_len, result_type=dict)
    fuel = result.get("fuel", ...)
    if fuel is None:
        return FUEL_UNLIMITED
    if type(fuel) is not int or fuel < 0:
        raise RuntimeError(f"Rust engine operation fuel_budget returned invalid {result!r}")
    return fuel


def try_rust_build_symbol_table(files_json: str) -> str:
    """Extract a symbol table in Rust, raising on unavailable or invalid results.

    The historical function name is retained for compatibility; failure is never None.
    """
    return json.dumps(_required_engine_json("build_symbol_table_json", files_json, result_type=dict))


def try_rust_build_reference_table(files_json: str) -> str:
    """Extract a reference table in Rust or raise an actionable engine error."""
    return json.dumps(_required_engine_json("build_reference_table_json", files_json, result_type=dict))


def try_rust_diff_symbol_tables(old_json: str, new_json: str) -> list[dict[str, Any]]:
    """Compare symbol tables in Rust; an empty list means successful no-change."""
    return _required_engine_json("diff_symbol_tables_json", old_json, new_json, result_type=list)


def commit_cross_file_index(files: list[dict[str, Any]]) -> dict[str, Any]:
    """Core's commit-wide cross-file index over host-parsed trees (core #298).

    Each file is ``{old_filename, new_filename, language, old_tree, new_tree, old_error,
    new_error}``. Core decides which files are indexable, reports the rest in
    ``index_errors`` and owns ``cross_file_index_status``.
    """
    return _required_engine_json(
        "commit_cross_file_index_json", json.dumps(files), result_type=dict
    )


def load_project_diff_config_data(
    start_path: str | None, explicit_path: str | None
) -> dict[str, Any]:
    """Resolve the ``intentumdiff.yaml`` ``config`` section in the Rust core (#99, A2.1).

    Returns the validated config mapping (empty when there is no file/section).
    Rust-authoritative: the file walk, YAML parse, and unsupported-key rejection run
    in the core. A ``ValueError`` raised by the core (malformed file / unsupported
    keys) propagates unchanged, matching the retired Python behaviour.
    """
    backend = _load_backend()
    load_fn = getattr(backend, "load_project_diff_config_json", None)
    if not callable(load_fn):
        raise RuntimeError("backend does not expose load_project_diff_config_json")
    return json.loads(load_fn(start_path, explicit_path))


def resolve_intentumdiff_config_path(
    start_path: str | None, explicit_path: str | None
) -> str | None:
    """Find the nearest ``intentumdiff.yaml`` in the Rust core (#99, A2.1)."""
    backend = _load_backend()
    find_fn = getattr(backend, "find_intentumdiff_config_path", None)
    if not callable(find_fn):
        raise RuntimeError("backend does not expose find_intentumdiff_config_path")
    return find_fn(start_path, explicit_path)


# ── Cache key generation (Rust-authoritative, #101, A2.2) ──────────────────
# Deterministic SHA-256 cache keys computed in the core so every binding agrees.


def cache_make_key(parts: list[str]) -> str:
    """SHA-256 hex of length-prefixed parts (Rust ``store._make_key``)."""
    return _load_backend().cache_make_key(list(parts))


def cache_parse_key(filtered_cst_or_content: str, grammar_id: str, wasm_hash: str) -> str:
    """Cache key for a single-file parser result (Rust)."""
    return _load_backend().cache_parse_key(filtered_cst_or_content, grammar_id, wasm_hash)


def cache_diff_key(
    old_preprocessed: str, new_preprocessed: str, grammar_id: str, wasm_hash: str
) -> str:
    """Cache key for a full-pipeline SemanticDiff result (Rust)."""
    return _load_backend().cache_diff_key(
        old_preprocessed, new_preprocessed, grammar_id, wasm_hash
    )


def cache_hover_map_key(content: str, language: str) -> str:
    """Cache key for a file's LSP hover-type map (Rust)."""
    return _load_backend().cache_hover_map_key(content, language)


class _RustCacheStore:
    """Stateless proxy over the disk-cache C ABI (`cache_*` handlers, #B.5).

    Holds only ``(path, ttl_days, max_mb)`` — no live object crosses the boundary. Each method
    calls the corresponding `cache_*` handler, which resolves a warm ``SqliteStore`` from the
    Rust-side registry keyed on that tuple, so the connection is reused across calls even though
    the API is stateless. Return shapes match the retired PyO3 ``SqliteCacheStore`` pyclass
    exactly, so the Python ``cache.sqlite_store.SqliteCacheStore`` delegator is unchanged: the
    admin methods return JSON *strings* (the delegator ``json.loads`` them); ``get_*`` return the
    stored string or ``None``.
    """

    __slots__ = ("_p", "_t", "_m")

    def __init__(self, path: str, ttl_days: int, max_mb: int) -> None:
        self._p, self._t, self._m = str(path), int(ttl_days), int(max_mb)
        # Open-on-construct parity with the retired pyclass: creates the DB file + schema and
        # runs eviction eagerly, so constructing a store persists an (empty) cache.
        _c_abi_call("cache_open", self._p, self._t, self._m)

    def get_parse(self, key: str) -> str | None:
        return _c_abi_call("cache_get_parse", self._p, self._t, self._m, key)

    def put_parse(self, key: str, value: str, grammar_id: str = "") -> None:
        _c_abi_call("cache_put_parse", self._p, self._t, self._m, key, value, grammar_id)

    def get_diff(self, key: str) -> str | None:
        return _c_abi_call("cache_get_diff", self._p, self._t, self._m, key)

    def put_diff(
        self, key: str, value: str, language: str, old_filename: str, new_filename: str
    ) -> None:
        _c_abi_call(
            "cache_put_diff", self._p, self._t, self._m, key, value, language, old_filename, new_filename
        )

    def get_symbol_index(self, cache_key: str) -> tuple[str, str] | None:
        result = _c_abi_call("cache_get_symbol_index", self._p, self._t, self._m, cache_key)
        return tuple(result) if result is not None else None

    def put_symbol_index(
        self, cache_key: str, symbols_json: str, refs_json: str, file_count: int
    ) -> None:
        _c_abi_call(
            "cache_put_symbol_index", self._p, self._t, self._m, cache_key, symbols_json, refs_json, file_count
        )

    def get_hover_map(self, key: str) -> str | None:
        return _c_abi_call("cache_get_hover_map", self._p, self._t, self._m, key)

    def put_hover_map(self, key: str, value_json: str) -> None:
        _c_abi_call("cache_put_hover_map", self._p, self._t, self._m, key, value_json)

    def stats(self) -> str:
        return json.dumps(_c_abi_call("cache_stats", self._p, self._t, self._m))

    def metrics(self) -> str:
        return json.dumps(_c_abi_call("cache_metrics", self._p, self._t, self._m))

    def list_entries(
        self,
        table: str,
        language: str | None,
        since: int | None,
        before: int | None,
        min_size: int | None,
        max_size: int | None,
        limit: int,
        with_glob: bool,
    ) -> str:
        return json.dumps(
            _c_abi_call(
                "cache_list_entries",
                self._p, self._t, self._m,
                table, language, since, before, min_size, max_size, limit, with_glob,
            )
        )

    def list_entries_filtered(
        self,
        table: str,
        language: str | None,
        since: int | None,
        before: int | None,
        min_size: int | None,
        max_size: int | None,
        limit: int,
        file_glob: str | None,
    ) -> str:
        return json.dumps(
            _c_abi_call(
                "cache_list_entries_filtered",
                self._p, self._t, self._m,
                table, language, since, before, min_size, max_size, limit, file_glob,
            )
        )

    def get_entry_metadata(self, key: str, table: str) -> str | None:
        result = _c_abi_call("cache_get_entry_metadata", self._p, self._t, self._m, key, table)
        return json.dumps(result) if result is not None else None

    def get_entry_payload(self, key: str, table: str) -> str | None:
        return _c_abi_call("cache_get_entry_payload", self._p, self._t, self._m, key, table)

    def export_entries(self, table: str) -> str:
        return json.dumps(_c_abi_call("cache_export_entries", self._p, self._t, self._m, table))

    def clear(self, parse: bool, diff: bool, index: bool, hover: bool) -> None:
        _c_abi_call("cache_clear", self._p, self._t, self._m, parse, diff, index, hover)

    def close(self) -> None:
        _c_abi_call("cache_close", self._p, self._t, self._m)


def sqlite_cache_store(path: str, ttl_days: int, max_mb: int) -> Any:
    """Return a stateless proxy over the native SQLite cache store (#101, A2.2; #B.5).

    Rust-internal caching: the store logic + persistent connection live in the core (a warm
    `SqliteStore` in the process-global registry, keyed by ``(path, ttl_days, max_mb)``); this
    returns a stateless C-ABI proxy, so no PyO3 pyclass object crosses the boundary.
    """
    return _RustCacheStore(path, ttl_days, max_mb)


class _RustAnalyticsStore:
    """Stateless proxy over the analytics C ABI (`analytics_*` handlers, #B.5).

    Holds only the store ``path``; each method resolves a warm ``AnalyticsStore`` from the
    Rust-side registry (engine auto-selected at open). Return shapes match the retired PyO3
    ``AnalyticsStore`` pyclass exactly, so the Python ``cache.duckdb_store.DuckDBAnalyticsStore``
    delegator is unchanged: the query methods return JSON *strings* (the delegator ``json.loads``
    them), ``backend`` is a plain string, and ``record_diagnostics_run`` returns the run-id string.
    """

    __slots__ = ("_p",)

    def __init__(self, path: str) -> None:
        self._p = str(path)
        # Open-on-construct parity with the retired pyclass (creates the DB file + schema).
        _c_abi_call("analytics_open", self._p)

    @property
    def backend(self) -> str:
        return _c_abi_call("analytics_backend", self._p)

    def record_diff(self, diff_json: str) -> None:
        _c_abi_call("analytics_record_diff", self._p, diff_json)

    def record_diagnostics_run(
        self,
        diffs_json: list[str],
        command: str,
        repo: str,
        argv_json: str,
        run_id: str | None,
    ) -> str:
        return _c_abi_call(
            "analytics_record_diagnostics_run", self._p, diffs_json, command, repo, argv_json, run_id
        )

    def query(self, sql: str) -> str:
        return json.dumps(_c_abi_call("analytics_query", self._p, sql))

    def query_readonly(self, sql: str) -> str:
        return json.dumps(_c_abi_call("analytics_query_readonly", self._p, sql))

    def most_changed_files(self, limit: int) -> str:
        return json.dumps(_c_abi_call("analytics_most_changed_files", self._p, limit))

    def changes_by_language(self) -> str:
        return json.dumps(_c_abi_call("analytics_changes_by_language", self._p))

    def recent_diagnostic_runs(self, limit: int) -> str:
        return json.dumps(_c_abi_call("analytics_recent_diagnostic_runs", self._p, limit))

    def fuel_by_language(self, limit: int) -> str:
        return json.dumps(_c_abi_call("analytics_fuel_by_language", self._p, limit))

    def top_fuel_hotspots(self, limit: int) -> str:
        return json.dumps(_c_abi_call("analytics_top_fuel_hotspots", self._p, limit))

    def close(self) -> None:
        _c_abi_call("analytics_close", self._p)


def analytics_store(path: str) -> Any:
    """Return a stateless proxy over the native analytics store (#101, A2.2; #B.5).

    Rust-internal: the store logic + connection live in the core (a warm ``AnalyticsStore`` in
    the process-global registry, keyed by path; engine — provided-DuckDB vs bundled-SQLite —
    auto-selected at open), so no PyO3 pyclass object crosses the boundary.
    """
    return _RustAnalyticsStore(path)


# ── Registry-client security validators (Rust-authoritative, #97, A2.3) ────


def validate_registry_ref(git_ref: str, strict: bool = False) -> None:
    """Validate a registry Git ref in the Rust core (path-traversal guard, #88/#97).

    Raises ``ValueError`` when the ref is unsafe for URL-path interpolation (or, in
    ``strict`` mode, is not a full 40-char commit SHA).
    """
    backend = _load_backend()
    fn = getattr(backend, "validate_registry_ref", None)
    if not callable(fn):
        raise RuntimeError("backend does not expose validate_registry_ref")
    fn(git_ref, strict)


def validate_dep_hashes(
    dep_hashes: list[tuple[str, str]],
    allowed_dependencies: list[str],
    package_name: str,
    install_target: str | None,
) -> list[str]:
    """Validate a plugin's ``dep_hashes`` (format + coverage) in the Rust core (#88/#97).

    Returns human-readable error strings ([] = well-formed, hash-pinned install).
    """
    backend = _load_backend()
    fn = getattr(backend, "validate_dep_hashes", None)
    if not callable(fn):
        raise RuntimeError("backend does not expose validate_dep_hashes")
    return fn(dep_hashes, allowed_dependencies, package_name, install_target)


def validate_registry_manifest(manifest_json: str) -> list[dict[str, str]]:
    """Transport core's registry-manifest validator (``validate_registry_manifest``, #329).

    Returns core's errors unchanged (``[]`` = valid), each ``{"path", "message"}``. A response
    whose ``ok`` disagrees with its errors, or any other shape, raises.
    """
    result = _required_engine_json(
        "validate_registry_manifest", manifest_json, result_type=dict
    )
    errors = result.get("errors")
    if (
        type(result.get("ok")) is not bool
        or not isinstance(errors, list)
        or result["ok"] is not (not errors)
        or not all(
            isinstance(e, dict) and set(e) == {"path", "message"}
            and all(isinstance(v, str) for v in e.values())
            for e in errors
        )
    ):
        raise RuntimeError(f"Rust engine operation validate_registry_manifest returned {result!r}")
    return errors


def parser_allowlist_matches(
    allowed_plugins: list[str] | None, identity: dict[str, Any]
) -> dict[str, Any]:
    """Transport core's parser-allowlist rule (``parser_allowlist_matches``, #311).

    *identity* is ``{"plugin_id", "grammar_id", "languages", "aliases"}`` (all optional).
    Returns core's ``{"matches": bool, "matched_by": str | None}`` unchanged; core's rule is
    ``None`` = every parser, ``[]`` = none, else an exact grammar/plugin/alias/language id.
    """
    result = _required_engine_json(
        "parser_allowlist_matches", allowed_plugins, json.dumps(identity), result_type=dict
    )
    matches, matched_by = result.get("matches"), result.get("matched_by", ...)
    if type(matches) is not bool or not (
        isinstance(matched_by, str) if matches else matched_by is None
    ):
        raise RuntimeError(f"Rust engine operation parser_allowlist_matches returned {result!r}")
    return result


# ── Git source-collection read ops (Rust-authoritative, #98, A2.4) ──────────


def git_source_content(
    repo_path: str, file_path: str, old_ref: str, new_ref: str
) -> tuple[str, str]:
    """Read ``(old_content, new_content)`` of *file_path* at *old_ref*/*new_ref*.

    Delegates the git object-model work (resolve ref, read blob) to the Rust core
    (shelling to the git CLI). Raises ``FileNotFoundError`` when the path is absent
    on either side, ``ValueError`` for an unresolvable ref.
    """
    backend = _load_backend()
    fn = getattr(backend, "git_source_content_json", None)
    if not callable(fn):
        raise RuntimeError("backend does not expose git_source_content_json")
    data = json.loads(fn(repo_path, file_path, old_ref, new_ref))
    return data["old_content"], data["new_content"]


def working_tree_source_content(
    repo_path: str, file_path: str, ref: str
) -> tuple[str, str]:
    """Read ``(old_content, new_content)`` where old = *file_path* blob at *ref* and
    new = the working-tree file on disk. Raises ``FileNotFoundError`` for a missing
    blob or working-tree file, ``ValueError`` for a bare repo / unresolvable ref.
    """
    backend = _load_backend()
    fn = getattr(backend, "working_tree_source_content_json", None)
    if not callable(fn):
        raise RuntimeError("backend does not expose working_tree_source_content_json")
    data = json.loads(fn(repo_path, file_path, ref))
    return data["old_content"], data["new_content"]


def git_repo_toplevel(repo_path: str) -> str:
    """Return the working-tree root for *repo_path*, raising ``ValueError`` when it is
    not inside a git work tree (replaces GitPython's InvalidGitRepositoryError)."""
    backend = _load_backend()
    fn = getattr(backend, "git_repo_toplevel", None)
    if not callable(fn):
        raise RuntimeError("backend does not expose git_repo_toplevel")
    return fn(repo_path)


def changed_sources(
    repo_path: str, old_ref: str, new_ref: str
) -> list[tuple[str, str, str, str, str | None]]:
    """Yield changed-source rows for any diff mode via the Rust core (the full
    ``iter_changed_sources`` dispatcher).

    Each row is ``(old_content, new_content, old_path, new_path, staging_status)``.
    ``new_ref`` sentinels: ``""`` = working tree (per-file "staged"/"unstaged" +
    "untracked"), ``":staged"`` = the index, ``":unpushed"`` = commits not yet pushed;
    anything else is a commit-to-commit diff (``staging_status`` is ``None``).
    """
    backend = _load_backend()
    fn = getattr(backend, "changed_sources_json", None)
    if not callable(fn):
        raise RuntimeError("backend does not expose changed_sources_json")
    return [tuple(row) for row in json.loads(fn(repo_path, old_ref, new_ref))]


# ── VCS backend ops (Rust-authoritative, #98, A2.4.4) ───────────────────────
# `vcs` is one of "git" / "hg" / "svn" / "p4"; the core shells to that CLI.


def vcs_backend_resolve_root(vcs: str, repo_path: str) -> str:
    """Work-tree root for *repo_path* under *vcs* (raises ValueError on failure)."""
    return _load_backend().vcs_backend_resolve_root(vcs, repo_path)


def p4_policy_path(client_root: str, depot_path: str) -> str:
    """Resolve a depot path's physical policy context in the shared Rust host."""
    return json.loads(_load_backend().p4_policy_path_json(client_root, depot_path))["path"]


def vcs_backend_get_blob(
    vcs: str, repo_path: str, path: str, ref: str, svn_repo_url: str | None = None
) -> str:
    """Content of *path* at *ref* ("" when absent).

    *svn_repo_url* (svn only) targets a repository URL instead of the working copy.
    """
    return _load_backend().vcs_backend_get_blob(vcs, repo_path, path, ref, svn_repo_url)


def vcs_backend_changed_files(
    vcs: str, repo_path: str, ref_a: str, ref_b: str, svn_repo_url: str | None = None
) -> list[dict[str, Any]]:
    """Changed files between two refs as dicts (old_path/new_path/change_type/is_binary).

    *svn_repo_url* (svn only) targets a repository URL instead of the working copy.
    """
    return json.loads(
        _load_backend().vcs_backend_changed_files_json(
            vcs, repo_path, ref_a, ref_b, svn_repo_url
        )
    )


def vcs_backend_working_tree_changes(
    vcs: str, repo_path: str, ref: str
) -> list[dict[str, Any]]:
    """Uncommitted working-tree changes vs *ref* (binaries skipped)."""
    return json.loads(
        _load_backend().vcs_backend_working_tree_changes_json(vcs, repo_path, ref)
    )


def vcs_backend_merge_base(vcs: str, repo_path: str, ref_a: str, ref_b: str) -> str:
    """Common ancestor of two refs (raises ValueError when none)."""
    return _load_backend().vcs_backend_merge_base(vcs, repo_path, ref_a, ref_b)


# --- Live-server protocol layer (#100, A2.5) -------------------------------


def live_error_response(
    seq: int, code: str, message: str, op: str = "error"
) -> dict[str, Any]:
    """The protocol-v2 error envelope (`LiveServer._error_response`)."""
    return json.loads(_load_backend().live_error_response_json(seq, code, message, op))


def live_limits() -> dict[str, Any]:
    """The wire limits advertised in ready/hello (`LiveServer._limits`)."""
    return json.loads(_load_backend().live_limits_json())


def live_capabilities() -> dict[str, Any]:
    """The capability set advertised in ready/hello (`LiveServer._capabilities`)."""
    return json.loads(_load_backend().live_capabilities_json())


def live_normalise_request_path(path: str) -> dict[str, Any]:
    """Repo-relative path guard: `{ok, path}` or `{ok: False, code, message}`."""
    return json.loads(_load_backend().live_normalise_request_path_json(path))


def live_request_seq(request: dict[str, Any]) -> dict[str, Any]:
    """Validate the `seq` field: `{seq}` or `{error}` (`LiveServer._request_seq`)."""
    return json.loads(_load_backend().live_request_seq_json(json.dumps(request)))


def live_parse_diff_request(request: dict[str, Any], default_ref: str) -> dict[str, Any]:
    """Validate a diff request: `{parsed}` or `{error}` (`LiveServer._parse_diff_request`)."""
    return json.loads(
        _load_backend().live_parse_diff_request_json(json.dumps(request), default_ref)
    )


def live_parse_review_request(
    request: dict[str, Any], default_ref: str, seq: int
) -> dict[str, Any]:
    """Validate a review request's refs/stream: `{parsed}` or `{error}`."""
    return json.loads(
        _load_backend().live_parse_review_request_json(
            json.dumps(request), default_ref, seq
        )
    )


def live_handle_diff(
    repo_path: str,
    path: str,
    ref: str,
    content: str,
    config_json: str,
    wasm_dir: str = "",
) -> dict[str, Any]:
    """Native single-file diff (Phase A1/R): certified DTO or decline.

    The Rust handler uses bundled-parser manifests (native Python parser and
    other languages' Wasm parsers). A fallback marker is NOT a certified
    semantic diff: live transports must return a typed error, not recover via
    a second success path.
    """
    return json.loads(
        _load_backend().live_handle_diff_json(
            repo_path, path, ref, content, config_json, wasm_dir
        )
    )


def live_handle_review(
    repo_path: str, old_ref: str, new_ref: str, config_json: str, wasm_dir: str = ""
) -> dict[str, Any]:
    """Native commit review (Phase A2 + d2-review): certified DTO or decline.

    Rust resolves changed files via the bundled-parser manifest in *wasm_dir*.
    Missing or non-certified results are declines, not permission for a live
    transport to manufacture a successful Python-path review.
    """
    return json.loads(
        _load_backend().live_handle_review_json(repo_path, old_ref, new_ref, config_json, wasm_dir)
    )


def live_handle_request(
    repo_path: str, default_ref: str, request: dict[str, Any], seq: int
) -> dict[str, Any]:
    """Core's whole response to a live request with a single answer, e.g. ``asset_diff``.

    Unlike the other ``live_*`` handlers this returns a finished response envelope — success or
    error — because a malformed request is an answer to send, not a call that failed.
    """
    return json.loads(
        _load_backend().live_handle_request_json(
            repo_path, default_ref, json.dumps(request, separators=(",", ":")), int(seq)
        )
    )


_registered_xml_dialects_fingerprint: str | None = None


def try_register_user_xml_dialects(dialects: list[dict[str, Any]]) -> bool:
    """Marshal user XML dialect specs (issue #86) into the Rust registry.

    Idempotent per successfully registered payload. Backend and registration
    failures propagate: configured matching rules must never be silently ignored.
    An empty payload clears the native registry.
    """
    global _registered_xml_dialects_fingerprint
    payload = json.dumps(dialects, sort_keys=True)
    if payload == _registered_xml_dialects_fingerprint:
        return True
    backend = _load_backend()
    register_fn = getattr(backend, "register_user_xml_dialects_json", None)
    if not callable(register_fn):
        raise RuntimeError("backend does not expose register_user_xml_dialects_json")
    register_fn(payload)
    _registered_xml_dialects_fingerprint = payload
    return True


def try_rust_core_batch_diff(
    *,
    old_source: str,
    new_source: str,
    old_filename: str,
    new_filename: str,
    parser_wasm_path: str,
    language: str,
    parser_plugin_id: str | None,
    config: DiffConfig,
    file_lifecycle: str | None = None,
) -> RustCoreBatchAttempt:
    """Try the planned Rust V4 batch boundary and fall back unless final output is ready."""
    if language != "python":
        return RustCoreBatchAttempt(fallback_reason="unsupported language")
    if config.diagnostics:
        return RustCoreBatchAttempt(fallback_reason="diagnostics require Python pipeline")

    batch = try_rust_core_batch_diffs(
        files=[
            {
                "old_source": old_source,
                "new_source": new_source,
                "old_filename": old_filename,
                "new_filename": new_filename,
                "language": language,
                "parser_plugin_id": parser_plugin_id or "",
                "parser_wasm_path": parser_wasm_path,
                "file_lifecycle": file_lifecycle or "",
            }
        ],
        config=config,
    )
    if batch.diffs:
        return RustCoreBatchAttempt(
            diff=batch.diffs[0],
            backend_version=batch.backend_version,
        )
    return RustCoreBatchAttempt(
        fallback_reason=batch.fallback_reasons.get(0)
        or batch.fallback_reason
        or "batch item is incomplete",
        backend_version=batch.backend_version,
        invalid_output=batch.invalid_output,
    )


def _normalize_builtin_change_type_enums(diff: SemanticDiff) -> SemanticDiff:
    """Normalize known Rust JSON change types to public ChangeType enums."""

    normalized_changes: list[Change] = []
    changed = False
    for change in diff.changes:
        change_type = change.change_type
        if isinstance(change_type, str):
            try:
                enum_change_type = ChangeType(change_type)
            except ValueError:
                normalized_changes.append(change)
                continue
            normalized_changes.append(
                change.model_copy(update={"change_type": enum_change_type})
            )
            changed = True
        else:
            normalized_changes.append(change)
    if not changed:
        return diff
    return diff.model_copy(update={"changes": normalized_changes})


_REQUIRED_RUST_CHANGE_NODES: dict[str, tuple[str, ...]] = {
    # Structural DTO invariants only: never infer changes, spans or style in Python.
    "ADDITION": ("new_node",),
    "DELETION": ("old_node",),
    "MODIFICATION": ("old_node", "new_node"),
    "MOVE": ("old_node", "new_node"),
    "REORDER": ("old_node", "new_node"),
}


def _require_source_anchored_changes(changes: Any, context: str) -> list[dict[str, Any]]:
    """Reject truncated Rust change DTOs before Pydantic supplies nullable nodes.

    Rust omits the *inapplicable* side of additions and deletions. The source
    side that proves the reported change is mandatory. STYLE_ONLY and other
    extension kinds retain their existing DTO contract; no semantic decision
    or source-span inference takes place in this adapter (#228).
    """
    if not isinstance(changes, list):
        raise ValueError(f"{context} requires changes array")
    for index, change in enumerate(changes):
        if not isinstance(change, dict):
            raise ValueError(f"{context} change[{index}] must be an object")
        for node_field in _REQUIRED_RUST_CHANGE_NODES.get(change.get("change_type"), ()):
            if not isinstance(change.get(node_field), dict):
                raise ValueError(
                    f"{context} change[{index}] {change.get('change_type')!r} "
                    f"requires {node_field} source-node object"
                )
    return changes


def _require_complete_batch_diff_dto(payload: Any) -> dict[str, Any]:
    """Reject incomplete Rust success before Python DTO defaults can hide omissions.

    Rust supplies the change inventory and semantic flags. This adapter checks
    their presence and types only; it never recomputes semantic meaning (#198).
    """
    if not isinstance(payload, dict):
        raise ValueError("Rust complete batch diff must be an object")
    for field in ("changes", "change_groups", "parse_errors", "guardrail_violations"):
        if not isinstance(payload.get(field), list):
            raise ValueError(f"Rust complete batch diff requires {field} array")
    _require_source_anchored_changes(payload["changes"], "Rust complete batch diff")
    for field in ("has_semantic_changes", "is_style_only", "is_fallback"):
        if type(payload.get(field)) is not bool:
            raise ValueError(f"Rust complete batch diff requires {field} boolean")
    if not isinstance(payload.get("metadata"), dict):
        raise ValueError("Rust complete batch diff requires metadata object")
    # Core #252: a stated completeness verdict travels with its `incomplete` field (object
    # or null); the typed DTO checks both. Echo ops given a DTO without a verdict (one not
    # served by core) return none, which stays None rather than being invented here.
    if payload.get("completeness") is not None:
        if payload["completeness"] not in ("complete", "equivalent", "incomplete"):
            raise ValueError("Rust complete batch diff requires completeness "
                             "'complete', 'equivalent' or 'incomplete'")
        if "incomplete" not in payload:
            raise ValueError("Rust complete batch diff requires incomplete (object or null)")
    return payload


def _stamp_certified_rust_diff(metadata: dict[str, Any]) -> dict[str, Any]:
    """Stamp accepted Rust provenance, never overriding contradictory ownership."""

    stamped = dict(metadata)
    owner = stamped.get("engine_owner")
    if owner is not None and owner != "rust":
        raise ValueError(f"Rust complete batch diff contradicts engine ownership: {owner!r}")
    stamped.setdefault("engine_owner", "rust")
    stamped.setdefault("semantic_contract", "rust_finalized_v1")
    return stamped


def _copy_diff_with_metadata(diff: SemanticDiff, metadata: dict[str, Any]) -> SemanticDiff:
    payload = diff.model_dump(mode="json")
    payload["metadata"] = metadata
    return SemanticDiff.model_validate(payload)


def try_rust_core_batch_diffs(
    *,
    files: list[dict[str, Any]],
    config: DiffConfig,
    parallel: bool = False,
    max_workers: int | None = None,
    python_parser_backend: str = "native",
) -> RustCoreBatchDiffsAttempt:
    """Try the Rust V4 batch boundary for multiple certified Python file pairs."""
    if config.diagnostics:
        return RustCoreBatchDiffsAttempt(
            fallback_reason="diagnostics require Python pipeline"
        )
    if not files:
        return RustCoreBatchDiffsAttempt()

    adapter_phase_timings: list[dict[str, Any]] = []

    def _record_adapter_phase(
        name: str, started: float, *, summary_exclude: bool = False
    ) -> None:
        phase = {
            "name": name,
            "duration_ms": round((time.perf_counter() - started) * 1000, 3),
            "shared": True,
        }
        if summary_exclude:
            phase["summary_exclude"] = True
        adapter_phase_timings.append(phase)

    try:
        backend = _load_backend()
    except (RuntimeError, OSError):
        # Missing Rust runtime is not an explicit Rust decline.
        raise
    except Exception as exc:  # noqa: BLE001 - optional accelerator must never break diffing.
        logger.debug("Rust core unavailable: %s", exc)
        return RustCoreBatchDiffsAttempt(fallback_reason=f"unavailable: {exc}")

    try:
        supports = getattr(backend, "supports_language", None)
        if callable(supports) and not supports("python"):
            return RustCoreBatchDiffsAttempt(
                fallback_reason="backend does not support python"
            )
        backend_version = str(getattr(backend, "version", lambda: "")())
        diff_batch = getattr(backend, "diff_batch", None)
        if not callable(diff_batch):
            return RustCoreBatchDiffsAttempt(
                fallback_reason="backend does not expose diff_batch",
                backend_version=backend_version,
            )
        phase_started = time.perf_counter()
        request = {
            "schema_version": 1,
            "mode": "commit_batch",
            "python_parser_backend": python_parser_backend,
            "config": config.model_dump(mode="json"),
            "parallel": parallel,
            "max_workers": max_workers,
            "files": files,
        }
        _record_adapter_phase("rust_core_request_construction", phase_started)
        phase_started = time.perf_counter()
        request_json = json.dumps(request)
        _record_adapter_phase("rust_core_request_json_encode", phase_started)
        phase_started = time.perf_counter()
        raw_payload = diff_batch(request_json)
        _record_adapter_phase("rust_core_batch_execution", phase_started)
        phase_started = time.perf_counter()
        data = _load_tree_payload(raw_payload)
        _record_adapter_phase("rust_core_response_json_decode", phase_started)
        phase_started = time.perf_counter()
        engine = str(data.get("engine") or "")
        if engine != _BATCH_ENGINE:
            _record_adapter_phase("rust_core_response_validation", phase_started)
            return RustCoreBatchDiffsAttempt(
                fallback_reason=f"unexpected engine: {engine or '<missing>'}",
                invalid_output=True,
                adapter_phase_timings=adapter_phase_timings,
                backend_version=backend_version,
            )
        # Rust's batch contract has exactly four outer statuses. A malformed
        # envelope is not a legitimate Rust decline, even if a later Rust
        # finalizer could produce an otherwise valid result.
        batch_status = data.get("status")
        if type(batch_status) is not str or batch_status not in (
            _COMPLETE_STATUS, "candidate", "partial", "fallback"
        ):
            raise ValueError(f"Rust batch response status is invalid: {batch_status!r}")
        diff_items = data.get("diffs")
        if not isinstance(diff_items, list):
            # Core's C ABI emits an explicit item inventory for every declared
            # batch status, even when all files are Rust-declined. Omitting the
            # array is corrupted transport, not a valid fallback.
            raise ValueError("Rust batch response requires diffs array")
        # Rust always emits one indexed result per requested file, including
        # explicit candidate/fallback outcomes. A missing record is corrupted
        # transport, not an implicit Rust decline (or an empty success).
        if len(diff_items) != len(files):
            raise ValueError(
                f"Rust batch response has {len(diff_items)} items "
                f"for {len(files)} requested files"
            )
        batch_metadata = dict(data.get("metadata") or {})
        fallback_reasons: dict[int, str] = {}
        validated_diffs: list[tuple[int, str, SemanticDiff]] = []
        seen_indices: set[int] = set()
        for item in diff_items:
            if not isinstance(item, dict):
                # Rust never emits a non-object item; interpreting one as a
                # normal decline hides invalid native success behind rerouting.
                raise ValueError("Rust batch diff item must be an object")
            # Rust always sends an explicit file index, including on declines.
            # Inferring a missing index from response order can certify a diff
            # for the wrong requested file after transport damage.
            if "index" not in item:
                raise ValueError("Rust batch response item requires index")
            index = item["index"]
            if type(index) is not int or not 0 <= index < len(files):
                raise ValueError(f"Rust batch response index is invalid: {index!r}")
            if index in seen_indices:
                raise ValueError(f"Rust batch response repeats file index {index}")
            seen_indices.add(index)
            status = item.get("status")
            # Candidate is a real, explicitly uncertified Rust benchmark
            # outcome; both it and fallback may route to Rust finalization.
            if type(status) is not str or status not in (
                _COMPLETE_STATUS, "candidate", "fallback"
            ):
                raise ValueError(f"Rust batch item status is invalid: {status!r}")
            if (batch_status == _COMPLETE_STATUS and status != _COMPLETE_STATUS) or (
                batch_status == "fallback" and status != "fallback"
            ):
                raise ValueError(
                    f"Rust batch envelope status {batch_status!r} "
                    f"contradicts item status {status!r}"
                )
            if status == _COMPLETE_STATUS and "diff" not in item:
                raise ValueError("Rust complete batch item requires diff")
            if status != _COMPLETE_STATUS:
                fallback_reasons[index] = str(
                    item.get("reason") or status or "batch item is incomplete"
                )
                continue
            diff = _normalize_builtin_change_type_enums(
                SemanticDiff.model_validate(_require_complete_batch_diff_dto(item["diff"]))
            )
            validated_diffs.append((index, status, diff))
        _record_adapter_phase("rust_core_response_validation", phase_started)
        phase_started = time.perf_counter()
        diffs: dict[int, SemanticDiff] = {}
        for index, status, diff in validated_diffs:
            metadata = dict(diff.metadata)
            rust_metadata = dict(metadata.get("rust_core") or {})
            rust_metadata.update(
                {
                    "status": status,
                    "used": True,
                    "backend_version": backend_version,
                    "engine": _BATCH_ENGINE,
                    "stage": "batch_final_diff",
                    "boundary": "source_batch_to_final_diff",
                    "cache_policy": "python_diff_cache_skipped",
                }
            )
            metadata["rust_core"] = rust_metadata
            if batch_metadata:
                metadata["rust_core_batch"] = batch_metadata
            diffs[index] = _copy_diff_with_metadata(
                diff,
                _stamp_certified_rust_diff(metadata),
            )
        _record_adapter_phase("rust_core_result_assembly", phase_started)
        if adapter_phase_timings:
            batch_metadata = {
                **batch_metadata,
                "adapter_phase_timings": adapter_phase_timings,
            }
            for index, diff in list(diffs.items()):
                metadata = dict(diff.metadata)
                metadata["rust_core_batch"] = batch_metadata
                diffs[index] = _copy_diff_with_metadata(
                    diff,
                    _stamp_certified_rust_diff(metadata),
                )
        return RustCoreBatchDiffsAttempt(
            diffs=diffs,
            fallback_reasons=fallback_reasons,
            batch_metadata=batch_metadata,
            adapter_phase_timings=adapter_phase_timings,
            backend_version=backend_version,
        )
    except _InvalidNativeCAbiEnvelope as exc:
        logger.debug("Rust core batch ABI integrity failure: %s", exc)
        return RustCoreBatchDiffsAttempt(
            fallback_reason=f"invalid native transport: {exc}",
            invalid_output=True,
            adapter_phase_timings=adapter_phase_timings,
        )
    except _NativeCAbiOperationFailure as exc:
        # A raised Rust error is not a Rust response with status="fallback".
        # The public batch and commit callers must reject this result rather
        # than executing another route and publishing manufactured success.
        logger.debug("Rust core batch operation failed: %s", exc)
        return RustCoreBatchDiffsAttempt(
            fallback_reason=f"native operation failed: {exc}",
            invalid_output=True,
            adapter_phase_timings=adapter_phase_timings,
        )
    except (ValidationError, ValueError, TypeError) as exc:
        logger.debug("Rust core batch output rejected: %s", exc)
        return RustCoreBatchDiffsAttempt(
            fallback_reason=f"invalid output: {exc}",
            invalid_output=True,
            adapter_phase_timings=adapter_phase_timings,
        )
    except (RuntimeError, OSError):
        # Rust failures cannot be treated as successful alternate routes.
        raise
    except Exception as exc:  # noqa: BLE001 - optional accelerator must fall back.
        logger.debug("Rust core batch path failed: %s", exc, exc_info=True)
        return RustCoreBatchDiffsAttempt(
            fallback_reason=f"failed: {exc}",
            adapter_phase_timings=adapter_phase_timings,
        )


class _InvalidNativeCommitDto(RuntimeError):
    """Native claimed complete output but sent an invalid public commit DTO."""


def _require_native_commit_diff_json(payload: bytes, operation: str) -> None:
    """Validate Rust-authored commit bytes before exposing a successful adapter attempt."""
    from intentumdiff.core.models import CommitDiff

    try:
        # Reject malformed Rust-authored semantic flags *before* Pydantic's
        # non-strict bool fields can coerce strings or integers (#201).
        # Both certified commit adapters return the original JSON bytes, so
        # validating the normalized model alone cannot certify those bytes.
        raw = json.loads(payload)
        if not isinstance(raw, dict) or not isinstance(raw.get("file_diffs"), list):
            raise ValueError("Rust commit JSON requires a file_diffs array")
        for index, file_diff in enumerate(raw["file_diffs"]):
            if not isinstance(file_diff, dict):
                raise ValueError(f"Rust commit JSON file_diffs[{index}] must be an object")
            metadata = file_diff.get("metadata")
            if not isinstance(metadata, dict):
                raise ValueError(
                    f"Rust commit JSON file_diffs[{index}] requires metadata object"
                )
            if metadata.get("engine_owner") != "rust":
                raise ValueError(
                    f"Rust commit JSON file_diffs[{index}] requires Rust-owned metadata"
                )
            for flag in ("has_semantic_changes", "is_style_only", "is_fallback"):
                if type(file_diff.get(flag)) is not bool:
                    raise ValueError(
                        f"Rust commit JSON file_diffs[{index}] requires {flag} boolean"
                    )
            # Reject truncated Rust change evidence before Pydantic normalises it.
            _require_source_anchored_changes(
                file_diff.get("changes"), f"Rust commit JSON file_diffs[{index}]"
            )
        result = CommitDiff.model_validate_json(payload)
        # A successful Rust commit must explicitly carry its file inventory.
        # Pydantic otherwise supplies [] for omitted arrays, manufacturing an
        # empty successful review from a truncated native response (#199).
        mandatory_arrays = {
            "file_diffs", "cross_file_changes", "parse_errors",
            "guardrail_violations",
        }
        omitted = mandatory_arrays - result.model_fields_set
        if omitted:
            raise ValueError(f"Rust commit JSON omitted required arrays: {sorted(omitted)}")
        # A valid top-level file_diffs array does not certify the nested files:
        # SemanticDiff has default empty arrays and false flags. Without this
        # check a truncated Rust per-file result becomes a successful no-change
        # diff when Pydantic fills those defaults (#200).
        mandatory_file_fields = {
            "changes", "change_groups", "parse_errors", "guardrail_violations",
            "has_semantic_changes", "is_style_only", "is_fallback", "metadata",
        }
        for index, file_diff in enumerate(result.file_diffs):
            omitted_file_fields = mandatory_file_fields - file_diff.model_fields_set
            if omitted_file_fields:
                raise ValueError(
                    f"Rust commit JSON file_diffs[{index}] omitted required fields: "
                    f"{sorted(omitted_file_fields)}"
                )
            if file_diff.metadata.get("engine_owner") != "rust":
                raise ValueError(
                    f"Rust commit JSON file_diffs[{index}] lacks certified Rust ownership"
                )
    except (ValidationError, ValueError, TypeError) as exc:
        raise _InvalidNativeCommitDto(f"Rust {operation} returned malformed CommitDiff JSON: {exc}") from exc


def _load_tree_payload(payload: Any) -> dict[str, Any]:
    if isinstance(payload, str):
        import json

        data = json.loads(payload)
    else:
        data = payload
    if not isinstance(data, dict):
        raise ValueError("Rust core tree payload must be a JSON object")
    return data


