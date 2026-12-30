"""
intentumdiff.core.models
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

All public and internal data models.  Every model uses ``frozen=True`` so
instances are immutable and hashable — safe to use as dict keys / in sets.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from enum import Enum, IntEnum
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    field_serializer,
    model_serializer,
    field_validator,
    model_validator,
)

# ---------------------------------------------------------------------------
# Fuel
# ---------------------------------------------------------------------------

FUEL_UNLIMITED: int = -1
"""Sentinel for ``DiffConfig.plugin_fuel`` that disables the Wasm fuel cap.

Passing this value means plugins run without an instruction budget.  Use with
care — a buggy plugin can spin forever.  The CLI accepts ``--fuel inf`` as a
human-readable alias.
"""


# ---------------------------------------------------------------------------
# Position
# ---------------------------------------------------------------------------


class NodePosition(BaseModel, frozen=True):
    """Source-level span for a semantic node."""

    start_line: int = Field(ge=0)
    start_col: int = Field(ge=0)
    end_line: int = Field(ge=0)
    end_col: int = Field(ge=0)

    @model_validator(mode="after")
    def _end_after_start(self) -> NodePosition:
        if (self.end_line, self.end_col) < (self.start_line, self.start_col):
            raise ValueError("end position must be >= start position")
        return self


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


class DetectionResult(BaseModel, frozen=True):
    """
    Result of a content-based language detection query.

    Returned by :meth:`~intentumdiff.SemanticDiffer.detect_language` and
    :meth:`~intentumdiff.SemanticDiffer.detect_all`.
    """

    language: str = Field(min_length=1, description="Language ID (e.g. 'python', 'typescript').")
    grammar_id: str = Field(min_length=1, description="Grammar ID of the matching parser plugin.")
    confidence: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description=(
            "Reciprocal rank from Rust content detection order, rounded to three decimals. "
            "1.0 for the first match; this is not a measured probability."
        ),
    )


class LanguagePluginInfo(BaseModel, frozen=True):
    """Metadata for one parser plugin's handling of one language ID."""

    model_config = ConfigDict(populate_by_name=True)

    language_id: str = Field(alias="languageId", min_length=1)
    language_name: str = Field(alias="languageName", min_length=1)
    language_short_name: str = Field(alias="languageShortName", min_length=1)
    monaco_language: str = Field(alias="monacoLanguage", min_length=1)
    default_filename: str = Field(alias="defaultFilename", min_length=1)
    language_file_extensions: list[str] = Field(
        alias="languageFileExtensions", default_factory=list
    )
    author: str = ""
    plugin_version: str = Field(alias="pluginVersion", default="")
    last_updated: str = Field(alias="lastUpdated", default="")
    plugin_id: str = Field(alias="pluginId", min_length=1)
    grammar_id: str = Field(alias="grammarId", min_length=1)
    priority: int = 0
    is_trusted: bool = Field(alias="isTrusted", default=False)
    provenance: str = ""


class LanguageInfoGroup(BaseModel, frozen=True):
    """Grouped parser-plugin metadata for a language ID."""

    model_config = ConfigDict(populate_by_name=True)

    language: str = Field(min_length=1)
    selected_plugin_id: str = Field(alias="selectedPluginId", min_length=1)
    plugins: list[LanguagePluginInfo] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Semantic tree
# ---------------------------------------------------------------------------


class NodeFacts(BaseModel, frozen=True):
    # Unknown Rust-authored facts must fail validation rather than disappear
    # through Pydantic's extra=ignore (0.0.2 thin-wrapper contract, #226).
    model_config = ConfigDict(extra="forbid")

    """
    Privacy-safe structural facts about an entity or keyed/resource node,
    computed by the Rust parser from the full CST before pruning. Only counts,
    enums, and flags — never source text, identifiers, or literals — so they can
    describe a change's shape ("no parameters", "returns nothing", "no-op body")
    without revealing code. The host carries this through unchanged.
    """

    #: Which derivation passes produced these facts, e.g. ``"cst,enrich(derived=14,added=5)"``.
    #: Populated only when ``INTENTUMDIFF_TRACE_FACTS=1``; ``None`` in normal operation.
    #: Diagnostic provenance, never source — safe to paste into a bug report.
    facts_trace: str | None = None

    param_count: int | None = None
    #: ``"none"`` | ``"value"`` | ``"literal"`` (constant) | ``"unknown"``.
    returns: str | None = None
    #: The KIND of constant returned when ``returns == "literal"`` —
    #: ``"int"`` | ``"float"`` | ``"str"`` | ``"bool"`` | ``"none"`` | ``"mixed"``.
    #: The kind only, never the literal value (privacy-safe).
    return_kind: str | None = None
    #: ``"empty"`` | ``"stub"`` | ``"substantive"``.
    body: str | None = None
    #: True when the body has a bare call statement (a side effect / output). Flag only.
    side_effects: bool | None = None
    #: Behavior classification (#69-H) — control-flow shape, flags/enum only.
    has_conditional: bool | None = None
    has_loop: bool | None = None
    has_error_handling: bool | None = None
    #: The body raises/throws an exception. Flag only.
    throws: bool | None = None
    #: Cross-language structural facts, derived from the pruned canonical tree (#9) rather
    #: than from any one grammar — so they are available for EVERY language, not just the
    #: ones with a bespoke fact extractor.
    #:
    #: These are counts and flags only, in keeping with the rest of NodeFacts: no source, no
    #: identifiers, no literals.
    #:
    #: `has_guard_clause` is deliberately tri-state. The pruned tree can prove a guard is
    #: present, but cannot prove one is absent — statement order survives pruning, operators
    #: do not. So `None` means "not determinable here", NOT "no guard". Omitting beats
    #: claiming; see uast.rs for the reasoning.
    early_exit_count: int | None = None
    negated_condition_count: int | None = None
    has_guard_clause: bool | None = None
    #: The canonical kind of the changed node, in the same words for every language:
    #: ``"call"`` | ``"assignment"`` | ``"parameter"`` | ``"binary_operation"`` | ``"literal"``
    #: | ``"identifier"`` | ``"function"`` | ``"class"`` | ``"key_value"`` | … (the
    #: intentumdiff-ast vocabulary). Set only on a change's own old/new node, not its
    #: subtree, and ``None`` where the vocabulary has no category for the grammar's node
    #: type — absent, never ``"unknown"``. An enum: no source, no identifiers, no literals.
    construct_kind: str | None = None
    #: The body mutates state — an augmented assignment or an assignment to an
    #: attribute/subscript (``self.x = …``, ``a[i] = …``). Flag only, no target name.
    mutates: bool | None = None
    #: The body returns a freshly-built collection/object (list/dict/set/tuple/new/…).
    #: A factory signal. Flag only, never the constructed value.
    constructs: bool | None = None
    #: Whether a *substantive* body performs actual computation (operators/comprehensions/
    #: ternary) vs only calling out and returning. Explicit ``False`` is the #68 antidote —
    #: it lets the explainer say "performs no computation" instead of inventing it. Emitted
    #: only for substantive bodies; ``None`` for stub/empty bodies (nothing to assess).
    has_computation: bool | None = None
    #: ``"linear"`` | ``"branching"`` | ``"looping"`` — rollup of the above.
    control_shape: str | None = None
    #: Coarse "what kind of function" rollup — ``"accessor"`` | ``"transformer"`` |
    #: ``"validator"`` | ``"io"`` | ``"mutator"`` | ``"factory"``. Purpose signal only.
    behavior_category: str | None = None
    is_async: bool | None = None
    is_generator: bool | None = None
    decorator_count: int | None = None
    #: Class facts (#69 catalog D) — shape counts, from the class definition. Counts only.
    method_count: int | None = None
    field_count: int | None = None
    base_count: int | None = None
    #: Class kind, inferred from base classes (never the base NAME): an enumeration
    #: (Enum/IntEnum/…) or an exception (Exception/BaseException/`*Error`/`*Warning`). Flags only.
    is_enum: bool | None = None
    is_exception: bool | None = None
    #: Decorator semantics (#69 catalog C/D), inferred from decorator names but emitted as flags
    #: only (never the decorator name): read-only property, static/class method, abstract member,
    #: cached/memoized, and the dataclass class kind.
    is_property: bool | None = None
    is_staticmethod: bool | None = None
    is_classmethod: bool | None = None
    is_abstract: bool | None = None
    is_cached: bool | None = None
    is_dataclass: bool | None = None
    #: Param kinds (#69 catalog C) — counts/flags only, never a parameter name: params with a
    #: default (optional), keyword-only params (after `*`/`*args`), and variadic `*args`/`**kwargs`.
    default_count: int | None = None
    keyword_only_count: int | None = None
    has_variadic: bool | None = None
    has_kwargs: bool | None = None
    #: Coupling (#69-J) — outbound-call fan-out count (call sites, no callee names) and whether the
    #: function calls itself (recursion). Count/flag only.
    call_count: int | None = None
    recursive: bool | None = None

    # Rust-owned keyed/collection/resource NodeFacts (#179, Core #203,
    # Python #226). These are DTO fields only: the Python host must preserve
    # Rust's privacy-safe counts, flags and shape categories without deriving
    # them or silently dropping them through Pydantic's extra=ignore.
    shape: str | None = None
    child_count: int | None = None
    value_kind: str | None = None
    item_count: int | None = None
    nesting: int | None = None
    is_leaf: bool | None = None
    attribute_count: int | None = None
    nested_block_count: int | None = None
    has_nested_block: bool | None = None

    # Declaration facts (Core #308, for vscode#132). Closed enums only, never source text.
    #: Declared visibility, decided by core's per-language rules; ``"unknown"`` when the
    #: rules cannot decide.
    visibility: Literal[
        "public", "internal", "private", "protected", "special", "unknown"
    ] | None = None
    #: What makes a ``body == "stub"`` body a placeholder; set only for stub bodies.
    stub_sentinel: Literal[
        "pass", "ellipsis", "not_implemented", "docstring_only", "todo_macro", "panic"
    ] | None = None


class SemanticNode(BaseModel, frozen=True):
    """
    A node in the language-specific semantic tree produced by a parser plugin.

    ``structural_hash`` is computed by the host (via the WIT host-import
    ``structural-hash``) so it is consistent across all plugins.
    """

    id: str = Field(min_length=1)
    node_type: str = Field(min_length=1)
    label: str
    position: NodePosition
    structural_hash: str = Field(min_length=1)
    children: list[SemanticNode] = Field(default_factory=list)
    # Class name that directly owns this node (set by parsers for methods).
    # Used by PULL_UP / PUSH_DOWN refactoring detection.
    parent_type: str | None = None
    # Resolved type string from an LSP hover query (e.g. ``"int"``, ``"str | None"``).
    # ``None`` when no LSP server is configured or the server has no info.
    type_info: str | None = None
    # Privacy-safe structural facts for definition nodes (functions/methods/classes),
    # emitted by the Rust parser. Carried through unchanged to the extension.
    facts: NodeFacts | None = None

    # Memoisation caches — not part of the frozen public fields
    _height_cache: int | None = PrivateAttr(default=None)
    _descendants_cache: list[SemanticNode] | None = PrivateAttr(default=None)

    def is_leaf(self) -> bool:
        return len(self.children) == 0

    def height(self) -> int:
        if self._height_cache is None:
            h = 0 if self.is_leaf() else 1 + max(c.height() for c in self.children)
            object.__setattr__(self, "_height_cache", h)
        return self._height_cache  # type: ignore[return-value]

    def descendants(self) -> list[SemanticNode]:
        if self._descendants_cache is None:
            result: list[SemanticNode] = []
            for child in self.children:
                result.append(child)
                result.extend(child.descendants())
            object.__setattr__(self, "_descendants_cache", result)
        return self._descendants_cache  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Reference taxonomy
# ---------------------------------------------------------------------------


class ReferenceKind(str, Enum):
    """The kind of usage a ``ReferenceUsage`` represents."""

    CALL = "CALL"
    IMPORT = "IMPORT"
    TYPE_USAGE = "TYPE_USAGE"


# ---------------------------------------------------------------------------
# Change taxonomy
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Streaming change events
# ---------------------------------------------------------------------------


class ChangeStreamPhase(IntEnum):
    """Phase of the analysis pipeline that produced a streaming event."""

    STRUCTURAL = 1
    """After edit-script computation and move promotion (stage 11)."""
    REFINED = 2
    """After refactoring detection (stage 12)."""
    FINAL = 3
    """After classification and diff-analyzer passes (stages 13–13.5)."""


class ChangeType(str, Enum):
    ADDITION = "ADDITION"
    DELETION = "DELETION"
    MODIFICATION = "MODIFICATION"
    MOVE = "MOVE"
    REORDER = "REORDER"
    STYLE_ONLY = "STYLE_ONLY"
    REFACTORING = "REFACTORING"
    # Cross-file change types (populated by CommitDiffer / SemanticIndex)
    MOVE_TO_MODULE = "MOVE_TO_MODULE"
    CROSS_FILE_RENAME = "CROSS_FILE_RENAME"
    SPLIT_MODULE = "SPLIT_MODULE"


class GuardrailSeverity(str, Enum):
    """Severity for project-level protected semantic changes."""

    IMPORTANT = "important"
    IMMUTABLE = "immutable"


class RefactoringKind(str, Enum):
    RENAME_SYMBOL = "RENAME_SYMBOL"
    RENAME_CLASS = "RENAME_CLASS"
    RENAME_METHOD = "RENAME_METHOD"
    RENAME_VARIABLE = "RENAME_VARIABLE"
    EXTRACT_FUNCTION = "EXTRACT_FUNCTION"
    INLINE_FUNCTION = "INLINE_FUNCTION"
    CHANGE_SIGNATURE = "CHANGE_SIGNATURE"
    PULL_UP = "PULL_UP"
    PUSH_DOWN = "PUSH_DOWN"
    EXTRACT_CLASS = "EXTRACT_CLASS"
    INLINE_CLASS = "INLINE_CLASS"
    INLINE_VARIABLE = "INLINE_VARIABLE"
    EXTRACT_VARIABLE = "EXTRACT_VARIABLE"
    MERGE_METHOD = "MERGE_METHOD"
    INTRODUCE_PARAMETER_OBJECT = "INTRODUCE_PARAMETER_OBJECT"
    REPLACE_CONDITIONAL_WITH_POLYMORPHISM = "REPLACE_CONDITIONAL_WITH_POLYMORPHISM"
    REPLACE_LOOP_WITH_PIPELINE = "REPLACE_LOOP_WITH_PIPELINE"


class ChangeGroupKind(str, Enum):
    """Review-level grouping for related raw change events."""

    MOVED_CODE = "MOVED_CODE"
    REFACTORING = "REFACTORING"
    MEANINGFUL_CHANGE = "MEANINGFUL_CHANGE"
    IGNORED_STYLE = "IGNORED_STYLE"
    NOISE_SUPPRESSED = "NOISE_SUPPRESSED"


class Change(BaseModel, frozen=True):
    """A single semantic change between two versions of a file."""

    change_type: ChangeType | str
    old_node: SemanticNode | None = None
    new_node: SemanticNode | None = None
    refactoring_kind: RefactoringKind | None = None
    confidence: float = Field(ge=0.0, le=1.0, default=1.0)
    description: str = ""
    # Inline character-level diff for leaf MODIFICATION changes (e.g. "foo[-Bar][+Baz]")
    text_diff: str | None = None
    # Sibling indices for REORDER changes
    old_index: int | None = None
    new_index: int | None = None
    # Core's list of the node facts that changed, such as a signature's ``param_count``:
    # ``{"kind", "from", "to"}`` (core #332). None when core reports none.
    fact_delta: list[dict[str, Any]] | None = None

    @field_validator("change_type", mode="before")
    @classmethod
    def _normalise_change_type(cls, value: Any) -> ChangeType | str:
        if isinstance(value, ChangeType):
            return value
        if isinstance(value, str):
            try:
                return ChangeType(value)
            except ValueError:
                return value
        return value

    @model_validator(mode="after")
    def _node_consistency(self) -> Change:
        t = self.change_type
        if t == ChangeType.ADDITION and self.old_node is not None:
            raise ValueError("ADDITION must not have an old_node")
        if t == ChangeType.DELETION and self.new_node is not None:
            raise ValueError("DELETION must not have a new_node")
        if t == ChangeType.REFACTORING and self.refactoring_kind is None:
            raise ValueError("REFACTORING requires a refactoring_kind")
        return self


class ChangeGroup(BaseModel, frozen=True):
    """A higher-level semantic grouping backed by raw change evidence."""

    kind: ChangeGroupKind
    raw_change_indices: list[int] = Field(default_factory=list)
    old_labels: list[str] = Field(default_factory=list)
    new_labels: list[str] = Field(default_factory=list)
    old_node_ids: list[str] = Field(default_factory=list)
    new_node_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0, default=1.0)
    rule_id: str = ""
    refactoring_kind: RefactoringKind | None = None
    metadata: Mapping[str, Any] = Field(default_factory=dict)

    @field_validator("metadata", mode="before")
    @classmethod
    def _normalise_metadata(cls, v: Any) -> dict[str, Any]:
        return dict(v) if v is not None else {}

    @field_validator("metadata")
    @classmethod
    def _freeze_metadata(cls, v: Mapping[str, Any]) -> MappingProxyType:
        if isinstance(v, MappingProxyType):
            return v
        return MappingProxyType(dict(v))

    @field_serializer("metadata")
    def _serialize_metadata(self, v: Mapping[str, Any]) -> dict[str, Any]:
        return dict(v)


class ChangeStreamEvent(BaseModel, frozen=True):
    """A single event emitted by ``SemanticDiffer.diff_stream_progressive``.

    The 0.0.2 Python adapter emits FINAL add events only, after Rust has
    produced a complete diff. STRUCTURAL, REFINED, revise and remove remain in
    the DTO schema for compatibility but are not synthesized by Python.

    ``replaced_ids`` carries identifiers supplied by a backend for revising or
    removing earlier events; the 0.0.2 adapter leaves it empty.
    """

    phase: ChangeStreamPhase
    action: Literal["add", "revise", "remove"]
    change: Change | None = None
    replaced_ids: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Review completeness (core #252 / #312)
# ---------------------------------------------------------------------------


class _CoreDto(BaseModel):
    """A core-authored DTO marshalled verbatim: strict types, unknown fields kept.

    Serialisation emits exactly the keys core sent (absent optional keys stay absent),
    so JSON output passes core's DTO through unchanged.
    """

    model_config = ConfigDict(frozen=True, strict=True, extra="allow")

    @model_serializer(mode="wrap")
    def _verbatim(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        sent = self.model_fields_set
        aliases = {name: field.alias for name, field in type(self).model_fields.items()
                   if field.alias}
        keys = sent | {aliases[name] for name in sent if name in aliases}
        return {aliases.get(key, key): value for key, value in data.items() if key in keys}


class IncompleteSourceRange(_CoreDto):
    """A changed line hunk (zero-based lines, exclusive end bytes)."""

    old_start_byte: int = Field(ge=0)
    old_end_byte: int = Field(ge=0)
    new_start_byte: int = Field(ge=0)
    new_end_byte: int = Field(ge=0)
    old_start_line: int = Field(ge=0)
    old_end_line: int = Field(ge=0)
    new_start_line: int = Field(ge=0)
    new_end_line: int = Field(ge=0)


class ReproRegionSide(_CoreDto):
    start_line: int = Field(ge=0)
    start_col: int = Field(ge=0)
    end_line: int = Field(ge=0)
    end_col: int = Field(ge=0)
    bytes: int = Field(ge=0)


class ReproRegion(_CoreDto):
    index: int = Field(ge=0)
    old: ReproRegionSide
    new: ReproRegionSide
    old_skeleton: str | None = None
    old_shape: str | None = None
    new_skeleton: str | None = None
    new_shape: str | None = None


class ReproPlugin(_CoreDto):
    id: str | None
    version: str | None


class ReproSuppressedKind(_CoreDto):
    change_type: str
    node_type: str
    count: int = Field(ge=0)


class ReproSuppression(_CoreDto):
    # ``pass`` is a Python keyword; the DTO key is kept verbatim through the alias.
    pass_: str = Field(alias="pass")
    removed: list[ReproSuppressedKind]
    added: list[ReproSuppressedKind]


class ReproOutline(_CoreDto):
    """Core's sanitised structural outline: no source text, filenames or paths."""

    schema_version: int
    reason: str
    core_version: str
    language: str
    plugin: ReproPlugin | None
    regions: list[ReproRegion]
    regions_truncated: bool
    structure_available: bool
    suppressions: list[ReproSuppression] | None
    placeholder_count: int = Field(ge=0)


class IncompleteReport(_CoreDto):
    """Core's pre-built bug report. Bindings preview it and open ``issue_url`` only on
    explicit user confirmation; ``truncated`` means the URL carries a shortened body."""

    title: str
    body_markdown: str
    truncated: bool
    issue_url: str
    outline: ReproOutline


class IncompleteReview(_CoreDto):
    """Why core could not explain a source delta; ``message`` is shown verbatim."""

    reason: str
    message: str
    report_url: str
    language: str
    core_version: str
    source_ranges: list[IncompleteSourceRange]
    source_ranges_truncated: bool
    source_ranges_available: bool
    report: IncompleteReport


ReviewCompleteness = Literal["complete", "equivalent", "incomplete"]


# ---------------------------------------------------------------------------
# Diff result
# ---------------------------------------------------------------------------


class SemanticDiff(BaseModel, frozen=True):
    """The complete semantic diff between two versions of a single file."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    guardrail_violations: list[GuardrailViolation] = Field(default_factory=list)
    changes: list[Change] = Field(default_factory=list)
    change_groups: list[ChangeGroup] = Field(default_factory=list)
    old_filename: str
    new_filename: str
    language: str
    has_semantic_changes: bool = False
    is_style_only: bool = False
    parse_errors: list[str] = Field(default_factory=list)
    llm_summary: str = ""
    gitignore_excluded: bool = False
    # True when the parse step encountered errors and a token-level fallback was used
    is_fallback: bool = False
    # Describes where the change came from in the git lifecycle:
    # "unstaged" = saved but not staged, "staged" = git-add'd, "unpushed" = committed but not
    # yet pushed to the remote.  None for an ordinary commit-to-commit diff.
    staging_status: str | None = None
    #: The coarse kind of content core reviewed (Core #308, for vscode#133), from core's
    #: closed table keyed on the routed language. States what was reviewed, never a risk.
    content_class: Literal["code", "docs", "config", "data", "text"] | None = None
    #: Core's completeness verdict (core #252): ``complete``, ``equivalent`` (proved, see
    #: ``metadata.equivalence_proof``) or ``incomplete``. Never derived in Python; ``None``
    #: only on a DTO that did not come from core.
    completeness: ReviewCompleteness | None = None
    #: Set by core exactly when ``completeness == "incomplete"``; not a clean review.
    incomplete: IncompleteReview | None = None
    metadata: Mapping[str, Any] = Field(default_factory=dict)

    @field_validator("metadata", mode="before")
    @classmethod
    def _normalise_metadata(cls, v: Any) -> dict[str, Any]:
        return dict(v) if v is not None else {}

    @field_validator("metadata")
    @classmethod
    def _freeze_metadata(cls, v: Mapping[str, Any]) -> MappingProxyType:
        if isinstance(v, MappingProxyType):
            return v
        return MappingProxyType(dict(v))

    @field_serializer("metadata")
    def _serialize_metadata(self, v: Mapping[str, Any]) -> dict[str, Any]:
        return dict(v)

    @model_validator(mode="after")
    def _style_only_is_no_changes(self) -> SemanticDiff:
        if self.is_style_only and self.has_semantic_changes:
            raise ValueError(
                "is_style_only and has_semantic_changes cannot both be True"
            )
        # Shape check only: core sends ``incomplete`` exactly for an incomplete review.
        if (self.completeness == "incomplete") != (self.incomplete is not None):
            raise ValueError(
                "incomplete must be an object exactly when completeness is 'incomplete'"
            )
        return self


# ---------------------------------------------------------------------------
# Incremental parse hint
# ---------------------------------------------------------------------------


class EditDelta(BaseModel, frozen=True):
    """A single byte-range edit used to drive incremental tree-sitter parsing.

    Mirrors the arguments to ``tree_sitter.Tree.edit()`` so that a caller
    (e.g. ``LiveServer``) can pass precise edit information to the differ and
    avoid a full re-parse.

    All byte offsets are measured from the *start of the file*.  Points are
    ``(row, column)`` tuples using **0-based** row and column indices,
    consistent with the tree-sitter convention.
    """

    start_byte: int = Field(ge=0)
    old_end_byte: int = Field(ge=0)
    new_end_byte: int = Field(ge=0)
    start_point: tuple[int, int]
    old_end_point: tuple[int, int]
    new_end_point: tuple[int, int]


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


_RUST_CORE_ENV_VARS = ("INTENTUMDIFF_RUST_CORE", "INTENTUMDIFF_EXPERIMENTAL_RUST_CORE")
_RUST_CORE_ON_VALUES = frozenset({"1", "true", "yes", "on", "auto", "native"})


class RustCoreRequiredError(ValueError):
    """The configuration asked to run without the Rust core, which is mandatory."""


def _native_rust_core_default() -> bool:
    """Validate the legacy Rust-core environment switches; the core is mandatory.

    ``INTENTUMDIFF_RUST_CORE`` (and the legacy ``INTENTUMDIFF_EXPERIMENTAL_RUST_CORE``)
    may be unset, empty or an "on" value. There is no Python engine to fall back to, so
    a disable value (``0``/``false``/``off``/...) or any unrecognised value raises
    instead of silently routing every file to a fallback review.
    """

    for name in _RUST_CORE_ENV_VARS:
        raw = os.getenv(name)
        if raw is None or raw.strip() == "" or raw.strip().lower() in _RUST_CORE_ON_VALUES:
            continue
        raise RustCoreRequiredError(
            f"{name}={raw.strip()!r} is not supported: the Rust core is mandatory and cannot "
            f"be disabled (there is no Python engine). Unset {name} or set it to one of "
            f"{sorted(_RUST_CORE_ON_VALUES)}."
        )
    return True


class Match(NamedTuple):
    """A matched (old, new) node pair from the tree matcher (Rust core)."""

    old_node: SemanticNode
    new_node: SemanticNode


Matching = list[Match]


class DiffConfig(BaseModel):
    """
    Configuration for the diffing pipeline.

    Unlike result models, this is NOT frozen — callers may update it freely
    before passing to ``SemanticDiffer``.

    Compatibility-only fields in 0.0.2: ``ignore_style``, ``detect_refactorings``,
    ``approx_move_threshold``, ``leaf_text_diff`` and ``extra_trivia_types``.
    Rust accepts their existing defaults but rejects unsupported overrides.
    Configurable semantics are tracked in Core issues #220–#224.
    """

    # GumTree tuning
    min_similarity: float = Field(default=0.5, ge=0.0, le=1.0)
    approx_move_threshold: float = Field(default=0.4, ge=0.0, le=1.0)
    min_height: int = Field(default=2, ge=0)

    # Feature flags
    ignore_style: bool = True
    detect_refactorings: bool = True
    diagnostics: bool = False
    profile_phases: bool = Field(
        default_factory=lambda: os.getenv("INTENTUMDIFF_PROFILE_PHASES", "").strip().lower()
        in {"1", "true", "yes", "on"},
    )
    """Attach opt-in phase timing metadata to diff results."""
    experimental_rust_core: bool = Field(
        default_factory=_native_rust_core_default,
    )
    """Compatibility field: the Rust core is mandatory, so only ``True`` is accepted."""

    @field_validator("experimental_rust_core")
    @classmethod
    def _rust_core_is_mandatory(cls, value: bool) -> bool:
        if value is not True:
            raise RustCoreRequiredError(
                "experimental_rust_core=False is not supported: the Rust core is mandatory "
                "(there is no Python engine)."
            )
        return value
    diagnostics_max_events: int = Field(default=500, ge=0)
    guardrails_enabled: bool = True
    guardrails_strict: bool = False
    guardrail_policy_path: Path | None = None

    # Test-only override for the GumTree matching stage. Production code
    # leaves this as ``None`` and the pipeline picks the matching engine
    # based on ``experimental_rust_core`` and the certified-surfaces check.
    # Truthiness tests set this to ``"rust"`` or ``"python"`` to force one
    # matcher so the dual-run matrix can certify both contracts. See
    # ``the retired NOISE_SUPPRESSION_RETUNE doc (git history)`` and the dual-run fixture in
    # ``tests/unit/test_wild_truthiness_regressions.py``.
    test_matching_engine: Literal["rust", "python"] | None = None

    # Extra CST node types to treat as trivia (merged with plugin defaults)
    extra_trivia_types: list[str] = Field(default_factory=list)

    # Plugin control. allowed_plugins follows core's parser_allowlist_matches rule (#311):
    # None = every parser, [] = none, else exact grammar / plugin / alias / language ids.
    allowed_plugins: list[str] | None = None
    strict_plugins: bool = False

    # Safety limits
    plugin_fuel: int = Field(default=100_000_000)
    """Wasm instruction budget per plugin call.  Use ``FUEL_UNLIMITED`` (``-1``)
    to remove the cap entirely."""

    @field_validator("plugin_fuel")
    @classmethod
    def _validate_plugin_fuel(cls, v: int) -> int:
        if v == FUEL_UNLIMITED:
            return v
        if v < 1:
            raise ValueError(
                "plugin_fuel must be a positive integer or FUEL_UNLIMITED (-1)"
            )
        return v
    max_nodes: int = Field(default=200_000, ge=1)
    # Maximum CST JSON size (in characters) accepted at the Wasm boundary.
    # Files whose serialised CST exceeds this are rejected with a clear error
    # rather than silently passing megabytes into the plugin sandbox.
    max_cst_bytes: int = Field(default=4 * 1024 * 1024, ge=1)  # 4 MB
    max_plugin_output_bytes: int = Field(default=16 * 1024 * 1024, ge=1)
    """Maximum text returned by a single Wasm plugin export before rejection."""

    # Compatibility field retained for older callers. Public parser hosting is
    # Rust/Wasm FullParse-only, so Python tree-sitter grammar factories are
    # accepted in config objects but are not used by the product path.
    extra_grammars: dict[str, Any] = Field(default_factory=dict)

    # Reference resolution
    resolve_references: bool = False

    # ── Caching / persistence ────────────────────────────────────────────────
    # Set ``cache_path`` to a directory to enable the SQLite parse + diff
    # cache.  The database is written to ``<cache_path>/cache.db``.
    # Set ``analytics_path`` to also record every diff in a DuckDB history
    # table at ``<analytics_path>/analytics.duckdb`` (requires ``duckdb``).
    cache_path: Path | None = Field(default=None)
    cache_ttl_days: int = Field(default=30, ge=1)
    cache_max_mb: int = Field(default=500, ge=1)
    analytics_path: Path | None = Field(default=None)

    # ── LSP type enrichment ──────────────────────────────────────────────────
    # Map from language name to ``LspServerConfig``.  When set, the indexer
    # connects to the corresponding server and attaches ``type_info`` to
    # ``SemanticNode`` leaves before diffing.  Requires the optional
    # ``lsprotocol`` dependency and a running language server.
    #
    # Example CLI usage::
    #
    #   intentumdiff index . --lsp python=localhost:2087
    lsp_servers: dict[str, Any] | None = Field(default=None)
    """Map of language → ``LspServerConfig``.  Type is ``Any`` to avoid a
    hard dependency on the optional ``lsprotocol`` package in core models."""

    lsp_timeout: float = Field(default=5.0, gt=0.0)
    """Per-request timeout (seconds) for LSP hover calls."""

    # ── Execution ─────────────────────────────────────────────────────────────
    parallel: int | bool = False
    """Fan-out commit-wide diffs across threads.

    - ``False`` (default): sequential execution.
    - ``True``: use ``os.cpu_count()`` threads.
    - Positive ``int``: explicit worker count.
    """

    @field_validator("parallel")
    @classmethod
    def _validate_parallel(cls, v: int | bool) -> int | bool:
        if isinstance(v, bool):
            return v
        if v < 0:
            raise ValueError("parallel must be False, True, or a positive integer")
        return v

    # ── Diff quality ─────────────────────────────────────────────────────────
    leaf_text_diff: bool = True
    """Annotate leaf-node MODIFICATION changes with a character-level inline diff
    stored in ``Change.text_diff``."""

    fallback_to_token_diff: bool = True
    """When the parser produces a tree containing ERROR nodes, fall back to a
    coarse token-level diff instead of running GumTree.  The resulting
    ``SemanticDiff`` will have ``is_fallback=True``."""

    stream_analysis: bool = False
    """Legacy stream-analysis configuration flag.

    In 0.0.2, ``diff_stream_progressive`` only adapts a completed Rust diff to
    FINAL add events. This flag does not enable partial Rust phase snapshots."""


# ---------------------------------------------------------------------------
# Cross-file semantic analysis models
# ---------------------------------------------------------------------------


class SymbolDefinition(BaseModel, frozen=True):
    """A symbol (function, class, etc.) defined in a specific file."""

    qualified_name: str = Field(min_length=1)
    file: str = Field(min_length=1)
    node_type: str = Field(min_length=1)
    node_id: str = Field(min_length=1)
    start_line: int = Field(ge=0)
    start_col: int = Field(ge=0)
    end_line: int = Field(ge=0)
    end_col: int = Field(ge=0)
    language: str = ""


class ReferenceUsage(BaseModel, frozen=True):
    """A call-site, import, or type-annotation usage of a named symbol."""

    qualified_name: str = Field(min_length=1)
    file: str = Field(min_length=1)
    node_id: str = Field(min_length=1)
    reference_kind: ReferenceKind
    position: NodePosition
    language: str = ""
    # Dot-qualified name of the enclosing definition (e.g. "MyClass.method").
    # ``None`` for usages at module scope.
    enclosing_scope: str | None = None
    # Populated by ``SemanticIndex.find_references(name, resolve=True)`` when
    # exactly one matching definition is found in the same index.
    resolved_definition: SymbolDefinition | None = None


class CrossFileChange(BaseModel, frozen=True):
    """A semantic change that spans multiple files in a commit."""

    change_type: ChangeType | str
    symbol_name: str = Field(min_length=1)
    old_file: str
    new_file: str
    old_node_id: str | None = None
    new_node_id: str | None = None
    old_position: NodePosition | None = None
    new_position: NodePosition | None = None
    old_language: str = ""
    new_language: str = ""
    node_type: str = ""
    symbol_kind: str = ""
    confidence: float = Field(ge=0.0, le=1.0, default=1.0)
    description: str = ""


class CommitIndexError(BaseModel, frozen=True):
    """One changed file core could not index for cross-file analysis (#298).

    ``code`` is core's stable machine code (``fuel_exceeded``, ``output_limit_exceeded``,
    ``malformed_tree``, ``parser_error``); ``reason`` is the human-readable text.
    """

    path: str
    old_filename: str = ""
    new_filename: str = ""
    language: str = ""
    side: Literal["old", "new", "both"]
    code: str
    reason: str = ""


class GuardrailViolation(BaseModel, frozen=True):
    """A project policy rule matched a protected semantic change."""

    rule_id: str = Field(min_length=1)
    severity: GuardrailSeverity
    file: str = Field(min_length=1)
    language: str = ""
    semantic_path: str = Field(min_length=1)
    node_type: str = ""
    old_node_id: str | None = None
    new_node_id: str | None = None
    position: NodePosition | None = None
    old_value: str = ""
    new_value: str = ""
    message: str = ""


class GuardrailCheckResult(BaseModel, frozen=True):
    """CI-friendly summary of protected semantic guardrail evaluation.

    The gate (``strict``/``passed``) and the counts are evidence supplied by the producer and
    carried as given (#296): the DTO never recomputes or overrides them. Absent gate fields,
    or counts that disagree with ``violations``, are rejected.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    violations: list[GuardrailViolation] = Field(default_factory=list)
    violation_count: int = Field(ge=0, strict=True)
    immutable_count: int = Field(ge=0, strict=True)
    important_count: int = Field(ge=0, strict=True)
    checked_files: int = Field(ge=0, strict=True)
    strict: bool = Field(strict=True)
    passed: bool = Field(strict=True)
    metadata: Mapping[str, Any] = Field(default_factory=dict)

    @field_validator("metadata", mode="before")
    @classmethod
    def _normalise_metadata(cls, v: Any) -> dict[str, Any]:
        return dict(v) if v is not None else {}

    @field_validator("metadata")
    @classmethod
    def _freeze_metadata(cls, v: Mapping[str, Any]) -> MappingProxyType:
        if isinstance(v, MappingProxyType):
            return v
        return MappingProxyType(dict(v))

    @field_serializer("metadata")
    def _serialize_metadata(self, v: Mapping[str, Any]) -> dict[str, Any]:
        return dict(v)

    @model_validator(mode="after")
    def _reject_inconsistent_counts(self) -> GuardrailCheckResult:
        # Structural evidence check only: reject, never repair. The gate is not checked here.
        supplied = (self.violation_count, self.immutable_count, self.important_count)
        carried = (
            len(self.violations),
            sum(v.severity == GuardrailSeverity.IMMUTABLE for v in self.violations),
            sum(v.severity == GuardrailSeverity.IMPORTANT for v in self.violations),
        )
        if supplied != carried:
            raise ValueError(
                "guardrail check counts (violation, immutable, important) "
                f"{supplied} disagree with the carried violations {carried}"
            )
        return self


class CommitDiff(BaseModel, frozen=True):
    """
    The full semantic diff for a commit: per-file diffs plus cross-file
    changes detected by SemanticIndex comparison.
    """

    old_ref: str
    new_ref: str
    guardrail_violations: list[GuardrailViolation] = Field(default_factory=list)
    file_diffs: list[SemanticDiff] = Field(default_factory=list)
    cross_file_changes: list[CrossFileChange] = Field(default_factory=list)
    parse_errors: list[str] = Field(default_factory=list)
    # Commit cross-file index completeness, as reported by core (#298). ``None`` when the
    # producer did not run core's commit index (the fields are core's, never inferred here).
    # ``cross_file_changes`` proves "no cross-file change" only when the status is "complete".
    cross_file_index_status: Literal["complete", "partial"] | None = None
    cross_file_index_complete: bool | None = None
    indexed_file_count: int | None = None
    index_errors: list[CommitIndexError] = Field(default_factory=list)
