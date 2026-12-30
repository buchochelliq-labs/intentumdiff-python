# Changelog

## Unreleased

`CORE_REF` pins core `15f7e06ec2e7d9b411150f32432c92b61b8da2d7` (core #391 to #437) and
`REGISTRY_REF` pins registry `ab170e29337963b86146a1196ae9ab348d5206f3` (registry #38 to #46).

- **A syntax error or an unknown macro no longer stops the review of the whole file.** The rest is reviewed, the lines that
  could not be read are named, and an edit there is listed as changed text. Such a review is marked
  `partially_reviewed`, never says "equivalent" and does not ask for a bug report.
- **Changes are described in plain words, with their place**: `Change server.retries from 3 to 5` in place of
  `Update integer_scalar('3') -> integer_scalar('5') in block_mapping_pair('retries')`. Do not parse `description`.
- **dbt models and macros can be reviewed.** An edit of a `ref()`, a `config()` argument or a macro is reported.
- A `.sql` file in the dialect of SQL Server or Oracle is read by the parser of that dialect.
- Two functions or classes that trade places are reported as a move, in 20 languages.
- `DiffConfig.max_nodes` is 200,000 by default, as in core, so that larger files are reviewed. It was 50,000.
- 26 parsers are updated: PowerShell reads scripts with nested blocks, OCaml has a real grammar, Java keeps its types.
- Reviewing a file that no parser knows takes about a third of the memory.
- `intentumdiff mcp` lets a coding agent ask what a change does, what it broke and what uses a function, over the Model Context
  Protocol. It only reads, and only the project it is started with. `rust_core.mcp_answer` gives the same to a host of your own.
- `intentumdiff impact` and `rust_core.impact_review` follow JavaScript and TypeScript too, JSX included.
- Another spelling of the same value is not a change: `1.0` and `1e0`, `0xff` and `255`, `"\u0061"` and `"a"`. Values are
  compared exactly, so `1` and `1.0` in Python still differ.
- Edits to the `%sql`, `%run`, `%pip` and Markdown cells of a Databricks notebook are reported. They were called style only.
- Statements that changed places are reported in T-SQL and CMake, and a moved SQL statement is one change.
- DAX: a measure written as Power BI shows it, `Total Sales = SUM(Sales[Amount])`, is read as a measure.
- `Change.fact_delta` lists the facts that changed, such as a signature's `param_count` and `default_count`, so a new
  required parameter differs from a new optional one.
- `intentumdiff tree OLD NEW` reviews two folders and `intentumdiff pairs LIST` a list of files, both without git. They take the
  options of core's native commands and print the same. From Python: `rust_core.review_trees` and `rust_core.review_file_pairs`.
- Python: a file that a formatter such as Black changed, quotes and spacing together, is equivalent. It was "incomplete".
- Removing a `# type: ignore` is reported when its line only got other quotes or spaces. It was hidden.
- Edits of text that a parser gives no node were called equivalent. They are reported now: `entity "A"` to
  `dimension "A"` in MetaForge, `val a = 1` to `val a = 2` in Kotlin, `EXPOSE 3000` to `EXPOSE 7000` in a
  Dockerfile, a DAX measure written as `Name = expression`, a renamed alias of a SCSS `@use`, and more.
- "Parser payload changed in block("A")" now says what changed: "Change 'entity' to 'dimension' in block('A')".
- T-SQL: re-wrapping a script is not a change, and a stored procedure is read as statements.
- T-SQL follows the same rules as SQL: `INNER JOIN` to `JOIN` or `<>` to `!=` is not a change, and a renamed table
  alias is one change.
- Each review says how well its language has been measured, in `metadata["language_support"]`: `measured`, `limited`,
  `unmeasured`, or `text_comparison` when the parser was not used. The counts come from core's accuracy scorecard.
- A MetaForge block that moved to another file is reported as a move, in `CommitDiffer` too.
- JSON and CMake: a file that no JSON dialect allows, or that CMake refuses to read, is a parse error.
- HTML: an edit of text beside a nested tag is reported. Changing `Hello` in
  `<p>Hello <b>world</b></p>`, an `<option>` with no end tag, or anything in or after an unclosed
  `<script>` or `<style>` was called style-only. Each piece of text is reported by itself. Tag case
  (`<p>` to `<P>`) and the order of attributes are not changes.
- JSX: text that is only indented again, as Prettier does, is no longer reported.
- A comment that instructs a tool is no longer style-only. Changing a Go build tag, a shebang, a
  Dockerfile `# syntax=`, a database hint or `coding:` is a change with node type `directive`.
  `# type: ignore` and `@ts-ignore` give `check_directive`. Other comments are style-only as before.
- C and C++: changing `#ifdef` to `#ifndef` is reported. It was called style-only.
- These edits are reported. They were called style-only:
  - TypeScript and JavaScript: removing `readonly` or `static`, `key?` to `key`, `let` to `const`.
  - C and C++: `unsigned` to `signed`, `a.b` to `a->b`, `delete[]` to `delete`.
  - YAML: any edit inside a `run: | # comment` block, and `|2` to `|3`.
  - Python, in the live server and whole-commit reviews: a change to a string or docstring that has an
    escape such as `\n`, for example `'a\nb'` to `'a\nc'`.
- A comment after a C macro, between the statements of a loop or condition, or inside a long call is no
  longer reported as a change. Nor are spaces at the end of a folded YAML line.
- A moved list item in JSON, YAML, TOML or XML is one change that names it, such as "Move number('2')
  from position 2 to 1". It was often missed, or hidden beside another edit. An item that was also
  edited gives the edit and the move, if it has a unique identity such as an `id` or `name`. This
  includes the identity field of a schema you registered.
- JSON, YAML and TOML: reordering the keys of an object inside a list no longer gives false changes.
- YAML: `null`, `~` and an empty value are the same value.
- A changed file with a syntax error no longer stops the whole live-server review
  (`{"op": "review"}`). The other files are reviewed as usual. The broken one is served as a text
  comparison with `metadata.review_status = "not_reviewed"`, is named in the review's
  `parse_errors`, and is left out of the cross-file analysis.
- SQL: changing only the letter case of keywords, or adding a comment, is no longer reported.
  Changes made only of keywords now are: removing `NOT NULL`, `PRIMARY KEY` or `DISTINCT`, and
  `UNION ALL` to `UNION`, were called style-only. A renamed table alias is one change.
- SQL for Databricks, Spark and Snowflake is reviewed in detail: Delta table clauses, `CLUSTER BY`,
  `OPTIMIZE ... ZORDER BY`, `COPY INTO`, `QUALIFY`, `PIVOT`, `UNPIVOT`, `TABLESAMPLE`,
  `VERSION AS OF`, `SELECT * EXCEPT`, paths such as `raw:a.b[1]` and `|>` pipes. They gave a vague
  change or a text comparison. Files of 200 statements are read, where the limit was about 36. An
  unquoted table alias named `qualify` is no longer read.
- SQL: renaming a column is one change, where it was up to four.
- SQL: `INNER JOIN` and `JOIN`, `LEFT OUTER JOIN` and `LEFT JOIN`, `<>` and `!=`, `ORDER BY a ASC`
  and `ORDER BY a`, and `a AS x` and `a x` are equivalent.
- T-SQL: a clause is found anywhere on a line, and the letter case of keywords is ignored.
- TOML and YAML: a file that could not be read in full is reported as a parse error, instead of
  being compared from the part that was read.
- `Gemfile` and `Rakefile` are read as Ruby.
- The first edit to a C or C++ header, or a `.cc`, `.gradle`, `.csproj`, `.svg`, `.tfvars` or
  similar file, no longer takes about 11 seconds in the native engine. The packaged list did not
  name these 55 file types, so every parser was loaded to find the right one. The Python engine now
  reads the same list instead of a second, shorter one.

## v0.0.3b6 — pre-release (2026-12-25)

`CORE_REF` pins core `357dee953cec5c5cf54fe1bb110c6ff8349ab2a8` (core #369 to #390) and
`REGISTRY_REF` pins registry `eb878efcf73e9659bd9dd57528bfc1d613acd57d` (registry #32).

Fixed:

- Python: a method is no longer compared with methods of the same name in other classes. 0.0.3b5
  reported a five-line edit to `click` as 69 changes, most of them false `Change signature` and
  `Rename variable` reports; it is now 4.
- A formatting-only Python file no longer fails the whole live-server workspace review
  (`{"op": "review"}`) with `native_review_uncertified: working tree: Rust batch did not
  complete every file`. That broke the VS Code extension's review of any workspace holding
  one. The file is now reviewed as style-only (`generic.style_only_shortcut.source_equivalence`),
  as `intentumdiff git` already reported it, and every other changed file is reviewed with it.
- `SemanticDiffer.parse()` scales its Wasm fuel budget with the size of the file, as a diff
  already does. It used the flat default, so ordinary Python files of about 8 KB and up failed
  with `FUEL_EXCEEDED`. A commit review and `intentumdiff index` parse through it, so those files
  were left out of the cross-file index and moves between them could be missed.
- A commit review no longer hangs when it reads a very large number of files from Git.
- `intentumdiff index --lsp` asks the language server about function and type declarations, not
  only parameters: the hover-target walk looked for node types no current parser emits.
  Measured against real servers on the playground examples, answered targets go from 0 to 5
  (Python, `pylsp`), 0 to 5 (Go, `gopls`) and 1 to 5 (Rust, `rust-analyzer`). Diffs do not run
  enrichment, so diff output is unchanged.
- Groovy:
  - typing a `def` method is one signature update
    (`Update signature function('greet'): 'def greet(name)' -> 'String greet(String name)'`)
    instead of a deleted method plus an inserted one;
  - a type given to a `def` local or field is named
    (`Add type annotation 'int' to local_variable_declaration('int count = 1')`), not a bare insert;
  - every method node is a `method_declaration`; a `def` method was a `function_definition`;
  - moving a typed method next to a `def` one is a move, not a deleted method plus an inserted one.
- A T-SQL select-list edit is reported by column.

New:

- `intentumdiff impact` shows what else uses the functions, methods and classes a Git change
  deleted, renamed, moved or gave a different signature, including in files the change did not
  touch. `--depth N` goes on to the users of those, and `--format json` prints the graph. Python
  only; it lists what it did not follow.
- `rust_core.impact_review(repo_path, old_ref, new_ref, depth=1)` returns the same graph.
- The live server answers two more operations: `impact`, and `rename_check`, which says which
  places that still use a renamed symbol's old name need a look. Every request with a single
  answer goes to core's `live_handle_request`, so an operation core adds works here without a
  change.
- A change's own old and new node carry the `construct_kind` fact: the canonical kind of the
  changed node (`"call"`, `"assignment"`, `"parameter"`, `"literal"`, ...).

Changed:

- Descriptions name the kind of thing that changed in place of the grammar's node type where
  that is the plainer word: `Insert -> preproc_include('<stdbool.h>')` reads
  `Insert -> import('<stdbool.h>')`, and `method_declaration('add')` reads `function('add')`.
  **Anything that matches description text on a node type name must follow the new wording**;
  `node_type` on the nodes is unchanged.
- `rust_core.live_handle_request` replaces `rust_core.live_handle_asset_diff`.

## v0.0.3b5 — pre-release (2026-12-21)

- `.mfl` files (Metaforge Modelling Language) are reviewed with the bundled MetaForge parser
  instead of as plain text. `mfl` is the 75th shipped language: it has a parser entry point, a
  manifest route, a corpus fixture and a construct-edit matrix like every other language.
- `CORE_REF` pins core `05bbdab9445f88996754cc39d41a43ac5186af0f` (core #354, #362 to #367). Change
  descriptions say more about what happened:
  - rewrites are named: a concatenation turned into an interpolated string (now also in Kotlin,
    Swift, VB.NET and Dart) or a format call, a block body turned into an expression body, an
    inlined variable, a shorthand property, a wrapped expression, a `var` -> `const` keyword
    change, a function turned into an arrow function, an added type annotation (including a
    declared type on an untyped Groovy parameter or definition), `n * n` -> `n.pow(2)`, a C++
    parameter taken by const reference, a Delphi parameter made `const`;
  - a changed signature shows the old and new header, and an edited call argument names its call;
  - a value update names its key, and in block-structured models its field
    (`... in assignment('max_length') of block('sales.lead.company')`);
  - one edit is reported once: a rename is no longer repeated per use, and an update in place is
    not called moved;
  - swapping two named blocks (MetaForge options, Terraform resources) is a move instead of an
    incomplete review, and an MFL block's `attribute_count` is the same on every entry point;
  - a truncated statement that loses its value (`return 1;` -> `return`) reports the deleted value
    instead of an incomplete review;
  - string interpolation counts as computation in the `has_computation` fact.
  The Go parameter-rename scenario and the assembly `rename_entity` matrix cell were expected
  failures and now pass. Core's external benchmark inventory includes MetaForge, so the
  external-binding check expects a 75-language report, and core's benchmark lock follows the same
  registry commit as `REGISTRY_REF`.
- The reviewed registry is `62e0833f3d34dece2aa17058ff853b032e76df7f` (registry #30, #31). It
  re-pins:
  - Dart (dart-parser#5), which keeps the `${...}` substitutions of an interpolated string, so a
    concatenation rewritten as interpolation is named instead of shown as a plain edit;
  - Groovy (groovy-parser#7 to #10): every untyped parameter is kept (`def add(a, b)` lost `a`),
    and declared types are projected, so `name` -> `String name` is reported;
  - Odin (odin-parser#10): calls are labelled by their callee;
  - T-SQL (tsql-parser#13): one `select_item` per column in multi-line select lists.

## v0.0.3b4 — pre-release (2026-12-10)

- Build-input provisioning finds a parser's CI run when GitHub's `status=success` run listing
  leaves it out: as a last lookup it lists runs at the exact pinned commit with no status filter
  and keeps only those that concluded `success`. The pin and checksum checks are unchanged.
- `CORE_REF` pins core `90852b43e2ddf8a96ba0c1508acffd56c8bda786` (core #353). Since core #335:
  - declarative-block fixes from MetaForge dogfooding: block renames, cross-parent moves,
    reshaped values and attribute facts; a block that is moved and edited is a MOVE plus its
    edits (core #338); files with no bundled parser are reviewed as text (core #343) (core #346);
  - a local variable rename inside a block or a C/C++ function is one rename (core #317, #348);
  - a same-position leaf edit under a flattened wrapper is one MODIFICATION, not a deletion plus
    an addition (core #350);
  - a string whose only change is its quote character, with a plain body, is proved
    equivalent for Puppet, Python, JavaScript, TypeScript, Ruby, PHP and Perl (core #352).
  - Windows ARM64 admits the registry #28 PowerShell component (`e665b329…`), which its parser's
    CI compiled on real Windows ARM64 with fuel-metered Wasmtime 48.0.7 (core #353).
- The reviewed registry is `8e1f63819755b1b6b528807f3c2b8049e564ce8b` (registry #27, #28, #29). It
  pins batches 1 to 7 of the parsers migrated to plugin-sdk v0.0.3-beta.1, which run the SDK's
  compliance suite in CI, and
  the Puppet parser that hashes `"a"` and `'a'` the same way (puppet-parser#4). Batch 7 adds
  nesting-depth guards (clojure, css, dart, elixir, go, lua, ruby, scala, squirrel, zig) and
  empty-input roots (delphi, dart, elixir, squirrel, xml). The registry also lists the MetaForge
  (MFL) parser; it is bundled but not yet wired into language discovery.
- The `serve` extra no longer caps `opentelemetry-api` below 1.46. It excludes only 1.46.0, the one
  release whose changed private `_logs.get_logger` signature made FastAPI fail every request;
  1.46.1 works with FastAPI 0.162, 0.164, 0.165.1 and 0.165.2.

## v0.0.3b3 — pre-release (2026-12-07)

- The `serve` extra caps `opentelemetry-api` below 1.46. FastAPI 0.165 calls a private
  OpenTelemetry function whose signature changed in 1.46.0, which made every `intentumdiff serve`
  request fail with HTTP 500.
- `CORE_REF` pins core `1ef6183f4cc90bf874da25e7c7cd2dc71770359b` (core #335):
  - text edits inside HTML elements whose end tag is omitted, such as `<p>foo<p>bar` or `<li>a`,
    are reported instead of style-only (html-parser#4);
  - a Markdown heading text edit is "Change section title", not a section rename, and a setext
    level change (`===` → `---`) is reported (markdown-parser#4).
- The reviewed registry is `5a91639eb533ccb88fa544c1b73890fe54e50830` (registry #25, #26). The parser
  fixes it re-pins:
  - JSON whose recovery lost content is a parse error (json-parser#7);
  - YAML quoted scalars are labelled and compared by their value, so escapes and line folding
    don't create false changes (yaml-parser#8, #11);
  - Astro `<style>`/`<script>` bodies are content, and multi-line braced attribute values are
    layout-independent (astro-parser#24, #23);
  - a LaTeX `\section` → `\subsection` change is an update at the command (latex-parser#8);
  - Markdown front matter is kept (markdown-parser#4);
  - CMake argument whitespace and escapes are kept, and an unclosed `${` inside an argument is
    not a file syntax error (cmake-parser#5, #9);
  - `// indirect` changes in go.mod are reported (gomod-parser#4);
  - SCSS `@include` arguments are represented (scss-parser#4);
  - `CREATE DOMAIN`/`CREATE OPERATOR` are kept, and `HAVING` without `GROUP BY` no longer
    exhausts fuel (sql-parser#6, #7);
  - T-SQL statements are separated and grouped by `GO` batch; removing a `GO` between statements
    is reported (tsql-parser#8, #10).

- The release-mode decision moves out of this repository: `scripts/release_mode.py` is gone,
  and `publish.yml` only reads the tag's `Release-Orchestrator:` line in a shell step.
  `intentumdiff-release` owns orchestrated releases and their pins; orchestrated runs never
  read repository variables. Repo releases are unchanged.

## v0.0.3b2 — pre-release (2026-11-29)

- Releases can be orchestrated from `buchochelliq-labs/intentumdiff-release` as well as from a
  tag pushed here. `publish.yml` first decides its release mode (`repo`, `orchestrated`,
  `deferred`, `orchestrated-dry-run` or `rehearsal`) and names the run after it. A repo
  release is unchanged; an orchestrated one takes every pin as a dispatch input, never from
  repository variables, and publishes only on a tag the orchestrator created.
- `CORE_REF` pins core `97bb60cf98e4155c2a7e5fec6404432a89c4aede`: repeated Terraform blocks
  that share a key are matched in order, so an identical file no longer reports
  `Update attribute("x")`, and an edit stays at its own block (terraform-parser#4).
- The reviewed registry is `187eded1030f5f2d5925cf0035d430496a7d5314` (registry #23, #24): the
  CMake parser no longer reports additions for identical `${…}` references and reports broken
  input as a parse error (cmake-parser#4); JSON numbers with an explicit `+` exponent keep
  their value (json-parser#6). The renderer bundle moves to core `97bb60c` because the
  previous artifact expired; the four renderer checksums are unchanged.
- `CORE_REF` pins core `7e898b4a146a94264f3b68471bb00eceea4bf10a`:
  - a reference swap such as `max_depth -= 1` → `depth -= 1` is a modification, not a variable
    rename, and the JavaScript form of it is no longer lost (core #316);
  - a LaTeX or AsciiDoc section retitle is a content change (core #166);
  - parser errors on incomplete input are typed `plugin_parse_error`, with the new
    `plugin_parse_error_review` operation (core #314).
- A file the parser cannot read mid-edit no longer makes `intentumdiff diff` exit 1 with
  `Plugin 'yaml' returned invalid output: Empty semantic tree` (core #314, yaml-parser#9). A
  parser's in-band error now raises `PluginParseError` (a `PluginOutputError` subclass that
  carries the parser's `detail`). The differ relays it, with the side and the configuration,
  to core's `plugin_parse_error_review`, and core decides:
  - with `fallback_to_token_diff` (the default), core's source fallback, with
    `fallback_reason = "plugin_parse_error"`, the parser's message and side, and the edit
    preserved;
  - otherwise the parser error is raised as before.

  Python makes no fallback decision. The three source-fallback exits in `differ.py` share
  one helper. Needs a core pin that includes `plugin_parse_error_review`.

## v0.0.3b1 — pre-release (2026-11-18)

A pre-release: install it with `pip install --pre intentumdiff-python`.

### Core 1c4bdbc and registry eb02686 (registry #20/#21) parser components

- `CORE_REF` pins core `1c4bdbc5dfbe6e738b3d70d8964e7f148d711821` (core #323): Windows ARM64
  admits the registry #20 PowerShell component, which its CI compiled there under metered
  Wasmtime 48.0.7 (core #323); the certified native Python route ids operator leaves by
  child index, like the component (core #321); and number respellings are proved
  equivalent (core #320).
- `REGISTRY_REF` pins registry `eb02686ba69eb8d03e751977ee3a4c9a84fae8a0` (registry #21),
  which keeps registry #20's re-pin of 41 parser components to their reviewed
  `release/v0.0.3-rc` CI builds and adds make-parser#9 (whitespace inside a make value is
  data again).
  The previous wheel staged components from registry `8911328` (#17), which predates
  registry #18/#19 and every parser fix merged since, including the complete-literal
  JS/TS/JSON/SQL/YAML components.
- With these components and core 8898e3f, the 760-case language assessment passes all
  682 oracle-judged probes (previously 591 with the stale components), with no regressions.

### Core 74618c3 (core #312) adoption

- `CORE_REF` pins core `74618c311836983b4f60ae2d8389edfdd14f7793` (merge of core #312,
  review completeness, core #252).
- `SemanticDiff` carries core's `completeness` (`"complete"` | `"equivalent"` |
  `"incomplete"`) and `incomplete` (`IncompleteReview`: `reason`, `message`, `report_url`,
  `language`, `core_version`, `source_ranges[]`, `source_ranges_truncated`,
  `source_ranges_available` and `report` = `IncompleteReport` with `title`,
  `body_markdown`, `truncated`, `issue_url` and the sanitised `outline`). Both are
  marshalled verbatim (strict types; unknown keys kept; JSON output is core's DTO) and never
  derived in Python. `IncompleteReview` and `IncompleteReport` are exported from
  `intentumdiff`. A malformed verdict (an unknown `completeness`, a verdict without the
  `incomplete` key, `incomplete` set on any other state, or a mistyped report field) raises
  the DTO translation error (`ValueError`). `completeness` is `None` only on a DTO core did
  not serve (e.g. a `SemanticDiff` built by the caller).
- Member reorders inside JSON objects, YAML mappings and TOML tables are now `equivalent`
  with `metadata.equivalence_proof = "keyed_data.unordered_mapping_member_order"`.
  `try_rust_finalize_review` previously dropped finalize's `equivalence_proof` (and the
  `suppression_trace` the bug report's outline uses) before `complete_routed_review`; both
  are now transported unchanged.
- CLI: an incomplete review shows core's `incomplete.message` verbatim (core's terminal
  panel replaces "No changes detected", and the message is repeated on stderr). On an
  interactive terminal, or with the new `--report-bug` flag on `git`, `file`, `patch` and
  `string`, the CLI prints core's `report.title` and `report.body_markdown` for preview and
  asks `[y/N]`; only an explicit `y`/`yes` calls `webbrowser.open(report.issue_url)`. When
  `report.truncated` is true it says the URL was shortened and that the printed body is the
  full report to paste. Without a TTY nothing is ever opened; the CLI prints the message and
  how to report. All of this is on stderr, so JSON and other machine output is unchanged.
- `intentumdiff watch` renders an incomplete review through core's renderer instead of
  printing "no changes".

### Core 9b46bfb (core #310) adoption

- Wasm fuel budgets (parser full-parse and renderer, API and CLI) come from core's
  `fuel_budget` operation; the Python `_fuel_budget` helper and its formulas are gone (#308).
  **Behaviour change:** core scales the configured `plugin_fuel` floor to
  `20M + 20,000 × content bytes` (the renderer used `20M + 100 × bytes`, the full-parse path
  `50M + 150,000 × the larger side`); a pair parse counts both sides' bytes. `-1` (or any
  negative `plugin_fuel`) stays unlimited and a budget below 1M is kept exactly.
- Registry manifests are validated by core's `validate_registry_manifest` operation; the
  Python field, pattern and enum checks are gone (#329). `RegistryManifestError.errors`
  carries core's `{"path", "message"}` errors (RFC 6901 paths) and `validate_registry()`
  returns them as `"<path>: <message>"`. **Behaviour change:** official entries (the default
  tier) now need an immutable 40-hex git `ref` (or an exact PyPI version), `wasm_checksums`,
  `capabilities` and `abi_target`; capabilities must be unique and one of `diff-analyzer`,
  `enricher`, `index-engine`, `parser`, `renderer`; `abi_target` must be `MAJOR.MINOR.PATCH`
  in every tier. The published registry (f95ceaa) passes. Error strings changed.
- An invalid registry manifest no longer blocks loading (#309). Core's validator still judges
  it, but entries it reports under `/plugins/<name>` are skipped and every other entry loads;
  a manifest whose top level is unusable (not a mapping, or `plugins` missing or not a
  mapping) loads no entries. Either way a `RegistryManifestWarning` (a `UserWarning`, exported
  from `intentumdiff.plugins.exceptions`) lists core's `"<path>: <message>"` errors and names
  the skipped entries; it is also logged, and `intentumdiff plugins add` prints it once on
  stderr. **Behaviour change:** `parse_registry_manifest` / `fetch_official_registry` raise
  `RegistryManifestError` only for text that is not YAML or has no JSON form. Strict
  validation is unchanged: `check_registry_manifest`, `validate_registry()` and
  `python -m intentumdiff.plugins.registry_schema` still fail on any error.
- `DiffConfig.allowed_plugins` has one rule, core's `parser_allowlist_matches`, in parser
  discovery (`language_ids`, `language_info`), actual selection and the certified Python batch
  (#311). `None` allows every parser and `[]` none; otherwise an entry must exactly equal a
  parser's grammar id, plugin id (e.g. `intentumdiff-python:python:python`), catalogue alias
  or declared language id. **Behaviour change:** plugin ids and language ids (e.g.
  `typescript`) now select their parser, and `python-parser` / `python_parser`, which only the
  batch gate accepted, select nothing anywhere.

### Core 0877c75 (core #308) adoption

- `NodeFacts` carries core's new `visibility` (`public|internal|private|protected|special|unknown`)
  and `stub_sentinel` (`pass|ellipsis|not_implemented|docstring_only|todo_macro|panic`) facts;
  `SemanticDiff` carries `content_class` (`code|docs|config|data|text`). All three are closed
  enums validated as given; Python never derives them.
- Core size-limit failures (C-ABI `error_type: "size_limit"`) raise
  `intentumdiff.CoreSizeLimitError`, a `ValueError` subclass, so existing `except ValueError`
  handlers keep working. The message names the diff-config setting to raise.

### Changed: `--strict` guardrail checks fail on any violation

- The guardrail check verdict (counts and pass/fail) now comes from core's
  `guardrail_check_result` operation, the same function the native CLI uses; the Python
  package no longer has its own copy of the rule (#296).
- **Behaviour change:** under `intentumdiff guardrails check --strict` and
  `--guardrails-strict`, an `important` violation now fails the check (exit 2), not only an
  `immutable` one. Core's rule is `passed = not strict or no violations`. Non-strict checks are
  still advisory and always pass.

### Fixed and changed in the binding and CLI shells

- `SemanticDiffer.render("terminal")` uses core's terminal renderer, the same output as the
  CLI; filenames and descriptions containing `[...]` are shown literally (#306).
- `intentumdiff git --repo REPO` reviews every changed file of another repository (#317).
  Extra positionals (#318) and conflicting `--staged` / `--unpushed` / `--new` (#319) are usage
  errors instead of being ignored.
- `plugins add/install --skip-verify` takes the `--yes` confirmation its message asks for;
  `plugins install --strict-registry`, which had no effect, is rejected (#314).
- A malformed plugin registry manifest is reported with every violation: strict validation
  raises `RegistryManifestError`, loading warns and skips the rejected entries (#309); the
  validator accepts the published `renderer_components` bundle (#330), never raises on wrong
  types and matches whole strings (#329).
- `lsp_servers.json` with two entries for one language is rejected (#312).
- `intentumdiff serve`: escaped lone surrogates get a 422 (#316), the language catalog loads off
  the event loop (#320), and `--host ::1` binds IPv6 (#323).
- Renderer fuel `-1` stays unlimited in the CLI (#308); non-finite image budgets are usage
  errors (#315); webhook signatures and PR numbers are strictly validated (#321, #322).
- Watcher: style-only saves say so (#310); a deleted file is reported, not reviewed (#326).
- Corrupt schema-cache records are cache misses (#307); LSP start/send failures release every
  resource (#313); named-pipe writes are completed or fail visibly (#327).

## v0.0.2b2 — 2026-11-05 (pre-release)

A pre-release (beta), following the release rule that a version is a pre-release until it
has been used in anger. 0.0.2b2 moves all semantic judgement into the shared Rust engine
(IntentumDiff Core).
The Python package is now a thin wrapper around it, so the CLI, the VS Code
extension and the native live-server give the same answer for the same change.
Where the engine cannot give a complete, trustworthy answer, 0.0.2 now says so
instead of guessing.

### Upgrading from 0.0.2b1

- **`intentumdiff git --format json` output changed shape**: see *CLI output
  contract* below.
- **Wheels are platform-specific**: manylinux x86-64, macOS, Windows x64 and
  Windows ARM64. Each bundles the same pinned, checksum-verified parser
  components, so no separate component download is needed.

### Fixed: changes that were reported as formatting-only

These changes alter behaviour, but 0.0.2b1 could report them as "style only" with
no changes listed. They are now reported as real changes:

- **Operators:** `a + b` → `a - b`, `<` → `>`, `and` → `or`, `is` → `is not`,
  `+=` → `-=`, across the supported languages (Core #229).
- **Iteration keywords:** `for await (…)` → `for (…)` and `for (k in o)` →
  `for (k of o)` in JavaScript and TypeScript, and an `async` comprehension
  clause in Python (`[x async for x in xs]`) (Core #237).
- **Python `async for` / `async with`** dropping `async`.

Comment-only and whitespace-only edits are still reported as formatting-only.
Follow-up fixes from the operator work: Bash assignment changes are classified
as modifications again, Dart function renames no longer report a spurious
return-statement deletion, and C# null-coalescing guards are semantic
modifications (Core #232, #233, #234).

### Fixed: reliability ("fail closed")

When the engine's answer is incomplete or malformed, IntentumDiff now reports
an error rather than a partial or silently simplified review:

- **Git input:** incomplete Git inventories, unreadable or lossily-decoded
  sources, missing baselines and truncated name-status output are rejected,
  not half-reviewed. Binary blobs are recognised before text decoding.
- **Guardrails:** a missing or broken guardrail policy fails the run instead of
  being skipped. Policies are found from the file's real repository location
  (including across moves and symlinks), not from the current directory.
- **Plugins and parsers:** a parser component or plugin that fails to load is
  an error, not a silent fallback to a different parser.
- **LSP:** a failed review clears stale semantic results instead of leaving
  them on screen.

### Security

- **GitHub App webhooks** are rejected unless signed. Previously an
  unconfigured secret accepted unsigned deliveries (#283).
- **Parser components** run with Wasm fuel metering, and a run fails if
  metering cannot be installed (#281).
- **Schema fetching** fails closed on DNS errors and refuses redirects to
  private network addresses.

### Fixed: CLI output

- `intentumdiff git` with no changes now writes valid empty JSON, SARIF and
  `--output` files instead of printing text (#280).
- Guardrail SARIF regions use correct 1-based positions (#284).
- `[staged]` labels and bracketed file names are no longer swallowed by Rich
  markup in terminal output (#285).

### Release process

- Published wheels are the exact bytes CI built and tested on all four
  platforms. They are promoted, not rebuilt from the tag (#279).

### CLI output contract

- `intentumdiff git --format json` now returns **one JSON array** for zero, one, or
  multiple changed files. The former single-file bare JSON object is replaced by
  a one-element array; consumers of this format must handle the uniform array schema.
- `intentumdiff git --output` writes all changed files rather than repeatedly
  overwriting the report with the final diff. Multi-file HTML output is one
  document with isolated renderer frames, not concatenated HTML pages.

## v0.0.2b1 — 2026-08-09 (not published to PyPI)

A beta, because 0.0.1 was published without anyone installing it and using it. That release
was pulled from PyPI within a day; this one fixes what it got wrong.

### Fixed

- **Every run printed ~69 "Failed to catalog parser plugin" errors.** The package omitted its
  own distribution name from its first-party trust list, so all 78 bundled parsers were
  refused as untrusted third-party code. Results were still correct, which is why exit code 0
  said nothing was wrong.
- **`python -m intentumdiff` failed.** There was no `__main__.py`. Only the console script
  worked, despite the docs reaching for `python -m` throughout.
- **Error messages linked to pages that did not exist.** 0.0.1 pointed at an unregistered
  domain; its replacement pointed at a file that was not in the repository. Both now point at
  the documentation site, and CI follows every URL we ship so a third cannot go unnoticed.
- **The SARIF reports we emit named a repository that does not exist.** Anyone following the
  `informationUri` from a code-scanning result got a 404.
- **`intentumdiff file a.py b.py` labelled both sides with the NEW filename**, and reported a
  "working tree" scope for diffs where no working tree was involved.
- **An OSV advisory notice was printed to stderr on every invocation**, naming an
  "allow vulnerable" override. It is a debug detail, not something to act on.
- **Intent facts were computed and then thrown away.** The engine derives structural facts —
  early exits, negated conditions, guard clauses — and the Python layer dropped three of them
  at the boundary because the model did not declare them. Explanations were built from a
  smaller picture than the engine actually had.
- **Renderers could be absent and the run still looked healthy.** A missing renderer component
  was silent, so output could quietly fall back rather than say what was missing.
- **Refusing to read a file outside the workspace was logged as an internal error.** It is a
  deliberate refusal, and now reads as one instead of looking like a crash.
- **The certified engine path was never taken.** The wheel publishes as `intentumdiff-python`
  while the import package is `intentumdiff`, so the parser id arrived distribution-qualified
  and failed an allowlist that did not recognise it. Diffs were still correct and still Rust,
  so nothing looked wrong — but the certification, and the intent facts only that path
  derives, were silently missing.

### Added

- `scripts/smoke_published_wheel.py` — installs the built artefact into a clean virtualenv and
  does what a new user does in their first five minutes: install, import, console script,
  `python -m`, a real diff, **clean stderr**, and every URL in the output resolving. It exists
  because every 0.0.1 defect passed CI and was obvious within a minute of installing the wheel.
- Documentation at https://buchochelliq-labs.github.io/intentumdiff-docs/, where every example
  is executed in CI against a real installed wheel and compared with its documented output.

### Known limitations

- Requires **Python 3.12 or newer**. On older interpreters pip reports "could not find a
  version that satisfies the requirement", which reads as a missing package but is not.

## v0.0.1

First stable release.

- Promotes the `0.0.1b1` beta unchanged in behaviour; the version is the change.
- `__version__` now resolves the `intentumdiff-python` distribution. It previously
  looked up `intentumdiff`, which finds no metadata in a release install, so the
  reported version was pinned to a literal regardless of what was installed.

## v0.0.1b1 — 2026-07-27

Initial import from the IntentumDiff monorepo (files-only; the monorepo remains the archive of
record). The thin Python binding + `intentumdiff` PyPI package: public API, CLI, and ecosystem
glue over the engine's C ABI via ctypes. Full unit suite green (2182 passed) against a
provisioned engine build.
