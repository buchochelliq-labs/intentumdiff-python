"""Packaging catalogue completeness; semantic selection remains Rust-owned."""
import json
from pathlib import Path
import tomllib

ROOT = Path(__file__).parents[2]


def test_manifest_includes_every_enabled_parser_entry_point():
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    enabled = set(project['project']['entry-points']['intentumdiff.parsers'])
    manifest = json.loads((ROOT / 'src/intentumdiff/wasm/parser_manifest.json').read_text())
    assert enabled <= manifest['parsers'].keys(), sorted(enabled - manifest['parsers'].keys())
    assert 'freebasic' not in manifest['parsers']


def test_special_filename_and_alias_discovery_hints():
    manifest = json.loads((ROOT / 'src/intentumdiff/wasm/parser_manifest.json').read_text())
    for filename, language in [('CMakeLists.txt', 'cmake'), ('go.mod', 'gomod'),
                               ('Makefile', 'make'), ('GNUmakefile', 'make'),
                               ('.toml', 'toml'), ('.proto', 'proto'), ('.ini', 'ini'),
                               ('.wast', 'wast'), ('.tf', 'hcl')]:
        assert manifest['extension_index'][filename] == language
        assert filename in manifest['parsers'][language]['extensions']
    assert manifest['parsers']['wast']['wasm'] == manifest['parsers']['wat']['wasm']
    assert manifest['parsers']['databricks']['wasm'] == manifest['parsers']['databricks-workflow']['wasm']
    # Workflow aliases must not claim arbitrary Python or SQL notebook sources.
    assert manifest['parsers']['databricks']['extensions'] == []


def _handled(manifest, language):
    return {name.lower() for name in manifest['parsers'][language]['extensions']}


def test_common_file_types_name_their_parser():
    """The names the parsers answer to beyond their main one."""
    manifest = json.loads((ROOT / 'src/intentumdiff/wasm/parser_manifest.json').read_text())
    expected = {
        'c': '.c .h', 'cpp': '.cpp .cc .cxx .hpp .hxx', 'bash': '.sh .bash .ksh .zsh .t',
        'groovy': '.groovy .gradle', 'kotlin': '.kt .kts', 'hcl': '.tf .hcl .tfvars',
        'json': '.json .json5 .jsonc', 'html': '.html .htm .xhtml', 'scss': '.scss .sass',
        'dockerfile': 'dockerfile containerfile .dockerfile .containerfile',
        'xml': '.xml .xsd .xsl .xslt .svg .plist .csproj .vbproj .fsproj .props .targets',
        'ruby': '.rb .rake .gemspec gemfile rakefile', 'perl': '.pl .pm .t',
        'powershell': '.ps1 .psm1 .psd1', 'plsql': '.sql .pls .pck .pks .pkb',
        'clojure': '.clj .cljs .cljc .edn', 'delphi': '.pas .dpr .dpk .dfm',
        'elixir': '.ex .exs', 'haskell': '.hs .lhs', 'php': '.php .php8 .phtml',
        'scala': '.scala .sc', 'asm': '.asm .s', 'r': '.r .rmd', 'latex': '.tex .latex .ltx',
    }
    for language, names in expected.items():
        assert set(names.split()) <= _handled(manifest, language), language


def test_extension_index_agrees_with_the_parser_entries():
    manifest = json.loads((ROOT / 'src/intentumdiff/wasm/parser_manifest.json').read_text())
    for name, language in manifest['extension_index'].items():
        assert name.lower() in _handled(manifest, language), name


def test_python_discovery_reads_the_same_list():
    from intentumdiff.plugins.language_metadata import fallback_language_info

    info = fallback_language_info('hcl', plugin_id='hcl', grammar_id='hcl', priority=0,
                                  is_trusted=True, provenance='builtin')
    assert {'.tf', '.hcl', '.tfvars'} <= set(info.language_file_extensions)


def test_a_listed_name_loads_only_its_own_parser():
    from intentumdiff import SemanticDiffer
    from intentumdiff.rust_core import _required_engine_json

    registry = SemanticDiffer()._registry
    entries = registry._catalog(None)
    descriptors = registry._catalog_descriptors(entries)
    for filename, owners in {'a/vector.h': 1, 'build.gradle': 1, 'App.csproj': 1, 'logo.svg': 1,
                             'main.tf': 1, 'prod.tfvars': 1, 'x.dockerfile': 1,
                             'run.t': 2}.items():
        picked = _required_engine_json('parser_candidate_shortlist', json.dumps({
            'entries': descriptors, 'query': {'filename': filename}}), result_type=list)
        assert len(picked) == owners, (filename, [entries[i].plugin_id for i in picked])


def test_a_name_no_bundled_parser_lists_is_claimed_by_none():
    """`names_complete` skips a parser for any name it does not list, so a parser that
    claims an unlisted name would silently lose that file to the text fallback."""
    from intentumdiff import SemanticDiffer

    manifest = json.loads((ROOT / 'src/intentumdiff/wasm/parser_manifest.json').read_text())
    listed = {name.lower() for entry in manifest['parsers'].values() for name in entry['extensions']}
    others = """.ada .adb .ads .awk .bat .bazel .bi .bas .bib .cbl .cl .cls .cmd .cob .coffee .com .cr
        .csh .csv .cshtml .csx .cu .cuh .d .diff .ejs .elm .env .eps .erb .erl .f .f90 .fish .for .fs
        .fsi .fsx .ftl .gemfile .geojson .glsl .gn .gradle.kts .gsp .haml .hbs .hlsl .hrl .hta .i .idl
        .inc .ino .inl .ipp .ipynb .iss .j2 .jade .jbuilder .jl .jl .json6 .jsonl .jsonnet .jsp .ksh93
        .less .libsonnet .liquid .lisp .lock .log .lsp .mak .mat .mk4 .mm .mustache .ndjson .nim .nix
        .njk .nsi .nuspec .org .pc .php3 .php4 .php5 .php7 .phps .phpt .plb .plsql .podspec .pro .ps1xml
        .psgi .psm .pug .purs .pyw .pyx .pxd .qml .rbi .rbw .resx .rkt .rnw .ron .rst .ru .sbt .scm
        .sln .sls .sol .spec .sqlite .ss .sty .styl .sv .svh .tcl .tcc .tpl .tpp .tf.json .thor
        .tml .toc .topojson .tpl .tsv .twig .v .vala .vb6 .vbs .vh .vhd .vhdl .vim .vsct .wasm
        .webmanifest .wsdl .wsf .xaml .xib .xq .xul .yaml-tmlanguage .yang .zsh-theme
        BUILD WORKSPACE Brewfile Cargo.lock Gemfile.lock Jenkinsfile LICENSE Pipfile Podfile Procfile
        README Vagrantfile go.sum go.work justfile meson.build .bashrc .zshrc .profile .babelrc
        .env .gitattributes .gitmodules .nvmrc .stylelintignore .tool-versions
        Containerfile.dev Dockerfile.dev Gemfile.dev Makefile.am""".split()
    endings = tuple(name for name in listed if name.startswith('.'))
    names = {name for name in others if name.lower() not in listed
             and not name.lower().endswith(endings)}
    assert len(names) > 150
    registry = SemanticDiffer()._registry
    entries = registry._catalog(None)
    vouched = [entry for entry in entries
               if all(manifest['parsers'][name].get('names_complete') for name in entry.entry_names)]
    assert len(vouched) > 60
    claimed = [
        (name, entry.plugin_id)
        for entry in vouched
        for parser in [registry._load_catalog_entry(entry)]
        for name in sorted(names)
        for content in ('', '#!/bin/sh\n', '<?php echo 1;', '%!PS\n', '{"tasks": []}')
        for file in ({name, 'x' + name} if name.startswith('.') else {name})
        if parser.detect_language(file, content)
    ]
    assert not claimed


def test_an_unknown_file_is_asked_only_of_parsers_that_read_content():
    manifest = json.loads((ROOT / 'src/intentumdiff/wasm/parser_manifest.json').read_text())
    asked = {name for name, entry in manifest['parsers'].items() if not entry.get('names_complete')}
    # The Dockerfile parser also reads `Dockerfile.<anything>`, which no list can hold.
    assert asked == {'bash', 'dockerfile', 'generic'}


def test_dockerfile_variants_and_gitmodules_are_recognised():
    from intentumdiff import SemanticDiffer

    differ = SemanticDiffer()
    docker = differ.diff_strings('FROM alpine:3.19\n', 'FROM alpine:3.20\n', 'Dockerfile.dev')
    modules = differ.diff_strings('[submodule "a"]\n\tpath = a\n', '[submodule "a"]\n\tpath = b\n', '.gitmodules')
    assert (docker.language, modules.language) == ('dockerfile', 'ini')
    assert not docker.is_fallback and not modules.is_fallback
