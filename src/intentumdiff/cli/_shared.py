"""
intentumdiff.cli
~~~~~~~~~~~~~~~~~~~~~

Command-line interface for IntentumDiff.

Usage
-----
    intentumdiff git <repo> <file> [--old REF] [--new REF] [--format FORMAT] [--output FILE]
    intentumdiff file <old-file> <new-file>   [--format FORMAT] [--output FILE]
    intentumdiff patch [PATCH_FILE]            [--base BASE_FILE]
    intentumdiff string <old> <new>            [--lang LANG]
    intentumdiff plugins                       List installed parser and renderer plugins

Formats: terminal (default), terminal-color, json, patch, html, llm
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
import time
import webbrowser
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

try:  # rich-click is a runtime dependency, but this fallback keeps source-tree tests robust.
    import rich_click as click
    _CLICK_RUNTIME_AVAILABLE = True
except ModuleNotFoundError:  # pragma: no cover - exercised only in minimal dev envs.
    _CLICK_RUNTIME_AVAILABLE = False
    click = None  # type: ignore[assignment]

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from intentumdiff import (
    DiffConfig,
    GuardrailCheckResult,
    GuardrailSeverity,
    SemanticDiff,
    SemanticDiffer,
    __version__,
)
from intentumdiff.analysis.guardrail_reports import (
    guardrail_result_from_diffs,
    render_guardrail_annotations,
    render_guardrail_json,
    render_guardrail_sarif,
)
from intentumdiff.core.config import load_project_diff_config

_console = Console()
_err = Console(stderr=True, highlight=False)

_NO_BANNER_ENV = "INTENTUMDIFF_NO_BANNER"
_MACHINE_PROTOCOL_COMMANDS = {"live-server", "lsp-server"}
_MACHINE_OUTPUT_FORMATS = {"json", "patch", "html", "llm", "sarif"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _differ(
    fuel: int | None = None,
    resolve_references: bool = False,
    parallel: int | bool | None = None,
    diagnostics: bool = False,
    profile_phases: bool = False,
    guardrails_strict: bool = False,
    config_start_path: str | Path | None = None,
    guardrails_policy: str | Path | None = None,
) -> SemanticDiffer:
    cfg = _load_cli_config(fuel=fuel, config_start_path=config_start_path)
    cfg.resolve_references = resolve_references
    cfg.diagnostics = diagnostics
    if profile_phases:
        cfg.profile_phases = True
    cfg.guardrails_strict = guardrails_strict
    if guardrails_policy is not None:
        cfg.guardrail_policy_path = Path(guardrails_policy)
    if parallel is not None:
        cfg.parallel = parallel
    return SemanticDiffer(cfg)


def _load_cli_config(
    *,
    fuel: int | None = None,
    config_start_path: str | Path | None = None,
) -> DiffConfig:
    cfg = load_project_diff_config(config_start_path)
    if fuel is not None:
        cfg.plugin_fuel = fuel
    _warn_if_unlimited_fuel(cfg.plugin_fuel)
    return cfg


def _banner_disabled_by_env() -> bool:
    value = os.environ.get(_NO_BANNER_ENV, "")
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _render_cli_banner(
    *,
    compact: bool = False,
    console: Console | None = None,
) -> None:
    """Render the IntentumDiff banner for interactive CLI sessions."""
    out = console or _console
    title = Text("IntentumDiff", style="bold cyan")
    body = Text.assemble(
        ("Semantic review shell", "bold yellow"),
        ("  ", "dim"),
        (f"v{__version__}", "dim"),
        "\n",
        ("Diff with meaning. Moves, intent, guardrails, and review signals.", "dim"),
    )
    if compact:
        out.print(Panel(body, title=title, border_style="cyan", box=box.ROUNDED, expand=False))
        return

    out.print(
        Panel(
            body,
            title=title,
            subtitle=Text("type help for commands", style="dim"),
            border_style="cyan",
            box=box.ROUNDED,
            expand=False,
            padding=(1, 2),
        )
    )
    out.print()


def _version_text() -> str:
    return f"IntentumDiff {__version__}"


def _is_machine_output(args: argparse.Namespace) -> bool:
    if getattr(args, "command", None) in _MACHINE_PROTOCOL_COMMANDS:
        return True
    if getattr(args, "format", "terminal") in _MACHINE_OUTPUT_FORMATS:
        return True
    if getattr(args, "command", None) == "assets" and getattr(args, "json", False):
        return True
    if getattr(args, "output", None):
        return True
    if getattr(args, "command", None) == "cache" and getattr(
        args,
        "cache_command",
        None,
    ) == "export":
        return True
    return (
        getattr(args, "command", None) == "diagnostics"
        and getattr(args, "format", "terminal") == "json"
        or getattr(args, "command", None) == "watch"
        and getattr(args, "live_stdin", False)
    )


def _should_show_cli_banner(
    args: argparse.Namespace,
    *,
    is_terminal: bool | None = None,
) -> bool:
    if getattr(args, "no_banner", False) or _banner_disabled_by_env():
        return False
    if getattr(args, "command", None) == "shell":
        return False
    if _is_machine_output(args):
        return False
    terminal = _console.is_terminal if is_terminal is None else is_terminal
    return bool(terminal)


def _maybe_render_cli_banner(args: argparse.Namespace) -> None:
    if _should_show_cli_banner(args):
        _render_cli_banner(compact=True)


def _run_parsed_command(
    args: argparse.Namespace,
    *,
    show_banner: bool = True,
) -> None:
    if show_banner:
        _maybe_render_cli_banner(args)
    args.func(args)


def _print_shell_help(parser: argparse.ArgumentParser, words: list[str]) -> None:
    if not words:
        parser.print_help()
        return
    try:
        parser.parse_args([*words, "--help"])
    except SystemExit:
        return


def _run_shell_line(line: str, parser: argparse.ArgumentParser) -> bool:
    """Run one shell line. Return False when the shell should exit."""
    stripped = line.strip()
    if not stripped:
        return True
    if stripped in {"exit", "quit"}:
        return False
    if stripped == "version":
        _console.print(_version_text())
        return True

    try:
        words = shlex.split(stripped)
    except ValueError as exc:
        _err.print(f"[red]Parse error:[/red] {exc}")
        return True
    if not words:
        return True
    if words[0] == "help":
        _print_shell_help(parser, words[1:])
        return True

    try:
        args = parser.parse_args(words)
    except SystemExit:
        return True
    if getattr(args, "command", None) == "shell":
        _err.print("[yellow]Already inside the IntentumDiff shell.[/yellow]")
        return True
    try:
        args.no_banner = True
        _run_parsed_command(args, show_banner=False)
    except KeyboardInterrupt:
        _err.print("\n[dim]Command interrupted.[/dim]")
    except Exception as exc:  # noqa: BLE001
        _err.print(f"[red]Error:[/red] {exc}")
    return True


def _cmd_shell(args: argparse.Namespace) -> None:
    """Start a lightweight interactive IntentumDiff command shell."""
    if not getattr(args, "no_banner", False) and not _banner_disabled_by_env():
        _render_cli_banner(compact=False)
    _console.print("[dim]Type 'help' for commands, 'exit' or 'quit' to leave.[/dim]")
    from intentumdiff.cli._parser import _build_parser

    parser = _build_parser()
    while True:
        try:
            line = input("intentumdiff> ")
        except EOFError:
            _console.print()
            return
        except KeyboardInterrupt:
            _console.print()
            continue
        if not _run_shell_line(line, parser):
            return


def _write_output(text: str, output: str | None) -> None:
    if output:
        Path(output).write_text(text, encoding="utf-8")
    else:
        print(text)


def _json_default(value: object) -> str:
    return str(value)


def _record_diagnostics_db(
    diffs: SemanticDiff | list[SemanticDiff],
    args: argparse.Namespace,
) -> None:
    db_path = getattr(args, "diagnostics_db", None)
    if not db_path:
        return
    from intentumdiff.cache.duckdb_store import DuckDBAnalyticsStore

    items = diffs if isinstance(diffs, list) else [diffs]
    with DuckDBAnalyticsStore(db_path) as store:
        store.record_diagnostics_run(
            [item.model_dump() for item in items],
            command=getattr(args, "command", ""),
            repo=str(getattr(args, "repo", "")),
            argv=getattr(args, "_argv", None),
        )


def _terminal_settings() -> dict[str, Any]:
    """Width and colour for core's renderers; Rust owns all presentation layout."""
    return {
        "width": max(16, min(300, _console.width)),
        # Direct writes bypass Rich's Win32 renderer on legacy consoles.
        "color": bool(
            _console.is_terminal
            and _console.color_system
            and not _console.legacy_windows
            and "NO_COLOR" not in os.environ
        ),
    }


def _render_terminal(diff: SemanticDiff) -> None:
    from intentumdiff.rust_core import render_cli_review

    _console.file.write(render_cli_review(diff, **_terminal_settings()))
    _console.file.flush()


def _render(diff: SemanticDiff, fmt: str, output: str | None, fuel: int | None = None) -> None:
    if fmt == "terminal" and not output:
        _render_terminal(diff)
        return
    _write_output(_render_text(diff, fmt, fuel=fuel), output)


def _render_text(diff: SemanticDiff, fmt: str, fuel: int | None = None) -> str:
    """Render one diff to text for a file or a machine-readable stream (every format except
    interactive terminal output). Multi-file callers combine these and write once (#280)."""
    if fmt == "terminal":
        from intentumdiff.rust_core import render_cli_review

        return render_cli_review(diff, width=80, color=False)

    if fmt == "json":
        return diff.model_dump_json(indent=2)

    # For patch / html / llm — delegate to the matching Wasm renderer plugin
    from intentumdiff.plugins.loader import load_plugin

    # Was `Path(__file__).parent / "wasm"`, which from inside `cli/` resolves to
    # intentumdiff/cli/wasm/ — a directory that has never existed. The glob below found
    # nothing, the fallback scan iterated the same empty path, and --format patch/html/llm
    # reported "No renderer plugin found" for components that ship and load fine.
    from intentumdiff.plugins.registry import builtin_wasm_dir

    wasm_dir = builtin_wasm_dir()
    candidates = list(wasm_dir.glob(f"{fmt.replace('-', '_')}_renderer.wasm"))
    if not candidates:
        # Fallback: scan for any renderer plugin that reports this format name
        for p in sorted(wasm_dir.glob("*_renderer.wasm")):
            with suppress(Exception):
                pl = load_plugin(p)
                if pl.call_format_name() == fmt:
                    candidates = [p]
                    break

    if not candidates:
        _err.print(f"[red]No renderer plugin found for format '{fmt}'.[/red]")
        sys.exit(1)

    try:
        diff_json = diff.model_dump_json()
        from intentumdiff.rust_core import fuel_budget  # core's policy: -1 stays -1 (#308)
        plugin_fuel = fuel if fuel is not None else 100_000_000
        pl = load_plugin(candidates[0], fuel_budget(plugin_fuel, len(diff_json.encode("utf-8"))))
        return pl.call_render(diff_json)
    except Exception as exc:
        _err.print(f"[red]Renderer error: {exc}[/red]")
        sys.exit(1)


def _emit_phase_profiles(
    diffs: SemanticDiff | list[SemanticDiff],
    *,
    render_ms: float | None = None,
) -> None:
    items = diffs if isinstance(diffs, list) else [diffs]
    files: list[dict[str, Any]] = []
    for diff in items:
        phase_timings = diff.metadata.get("phase_timings")
        if phase_timings:
            files.append(
                {
                    "old_filename": diff.old_filename,
                    "new_filename": diff.new_filename,
                    "language": diff.language,
                    "phase_timings": phase_timings,
                }
            )
    if not files:
        return
    payload: dict[str, Any] = {"phase_profiles": files}
    if render_ms is not None:
        payload["cli_render_ms"] = round(render_ms, 3)
    print(json.dumps(payload, separators=(",", ":")), file=sys.stderr)


def _render_with_profile(
    diff: SemanticDiff,
    args: argparse.Namespace,
    *,
    fuel: int | None = None,
) -> None:
    started = time.perf_counter()
    _render(diff, args.format, args.output, fuel=fuel)
    _emit_phase_profiles(diff, render_ms=(time.perf_counter() - started) * 1000)
    _offer_incomplete_reports([diff], args)


# Fixed CLI wording around core's report (core #252). Everything else the report flow
# prints is core-authored text (message, title, body_markdown); nothing local is added.
_REPORT_PREVIEW_HEADER = "Bug report preview (nothing has been sent):"
_REPORT_TRUNCATED_NOTE = ("The pre-filled issue URL was shortened to fit. The full report body "
                          "is printed above: paste it into the issue.")
_REPORT_PROMPT = "Open this pre-filled GitHub issue in your browser? [y/N] "
_REPORT_NOT_OPENED = "Nothing was opened."
_REPORT_HOW_TO = ("No terminal is attached, so nothing was opened. To preview and report this "
                  "bug, rerun the command in a terminal with --report-bug.")
_REPORT_HINT = "To preview a pre-filled bug report, rerun the command with --report-bug."


def _offer_incomplete_reports(diffs: list[SemanticDiff], args: argparse.Namespace) -> None:
    """Offer core's bug report for incomplete reviews; open the URL only on an explicit yes.

    Writes to stderr only, so stdout (and JSON, which carries ``completeness`` and
    ``incomplete`` as core sent them) is untouched. Without a TTY nothing is opened.
    """
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    opted_in = bool(getattr(args, "report_bug", False))
    offer = opted_in or (interactive and args.format == "terminal")
    for diff in diffs:
        if diff.completeness != "incomplete" or diff.incomplete is None:
            continue
        report, partial = diff.incomplete.report, diff.incomplete.reason == "unread_parts"
        _write_stderr(diff.incomplete.message)
        if partial or not offer:
            _write_stderr("" if partial else _REPORT_HINT if interactive else _REPORT_HOW_TO)
            continue
        _write_stderr(_REPORT_PREVIEW_HEADER, report.title, report.body_markdown)
        if report.truncated:
            _write_stderr(_REPORT_TRUNCATED_NOTE)
        if not interactive:
            _write_stderr(_REPORT_HOW_TO)
            continue
        sys.stderr.write(_REPORT_PROMPT)
        sys.stderr.flush()
        if sys.stdin.readline().strip().lower() in ("y", "yes"):
            webbrowser.open(report.issue_url)
        else:
            _write_stderr(_REPORT_NOT_OPENED)


def _write_stderr(*blocks: str) -> None:
    """Write text literally (no Rich markup: core's Markdown may contain brackets)."""
    sys.stderr.write("".join(f"{block}\n" for block in blocks if block))
    sys.stderr.flush()


def _combine_html_reviews(pages: list[tuple[str, str]]) -> str:
    """One valid HTML document with independent, sandboxed renderer pages.

    The Wasm HTML renderer emits a complete HTML document per diff. Joining
    those documents produces malformed HTML; using sandboxed srcdoc frames
    retains each renderer's own CSS without reinterpreting any diff semantics.
    """
    from html import escape

    if len(pages) <= 1:
        return pages[0][1] if pages else ""
    frames = []
    for filename, document in pages:
        name = escape(filename)
        attribute = escape(filename, quote=True)
        content = escape(document, quote=True)
        frames.append(
            '<section class="review"><h2>' + name + '</h2>'
            '<iframe title="' + attribute + '" sandbox="allow-scripts" '
            'loading="lazy" srcdoc="' + content + '"></iframe></section>'
        )
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<title>IntentumDiff Git review</title>'
        '<style>body{font:16px system-ui,sans-serif;margin:1.5rem}'
        'section.review{margin:1.5rem 0;border:1px solid #888;border-radius:6px;'
        'padding:1rem}iframe{display:block;width:100%;height:70vh;border:0}'
        'h2{font-size:1.1rem}</style></head><body>\n'
        + '\n'.join(frames) + '\n</body></html>\n'
    )


def _render_many_with_profile(
    diffs: list[SemanticDiff],
    args: argparse.Namespace,
    *,
    fuel: int | None = None,
    title: Callable[[SemanticDiff], str] | None = None,
) -> None:
    """Render several diffs as one document without dropping any file (#280).

    JSON is always an array. HTML embeds each original Wasm-rendered page in a
    sandboxed frame. Other formats join renders, with per-file titles for
    terminal output to a file.
    """
    parts: list[str] = []
    for diff in diffs:
        started = time.perf_counter()
        text = _render_text(diff, args.format, fuel=fuel)
        if args.format == "terminal" and title is not None:
            text = f"== {title(diff)} ==\n{text}"
        parts.append(text)
        _emit_phase_profiles(diff, render_ms=(time.perf_counter() - started) * 1000)
    if args.format == "json":
        _write_output("[\n" + ",\n".join(parts) + "\n]", args.output)
    elif args.format == "html":
        labels = [title(diff) if title is not None else f"Diff {i + 1}"
                  for i, diff in enumerate(diffs)]
        _write_output(_combine_html_reviews(list(zip(labels, parts, strict=True))), args.output)
    else:
        _write_output("\n".join(parts), args.output)
    _offer_incomplete_reports(diffs, args)


def _has_immutable_guardrail(diff: SemanticDiff) -> bool:
    return any(
        violation.severity == GuardrailSeverity.IMMUTABLE
        for violation in diff.guardrail_violations
    )


def _exit_if_guardrails_strict(diffs: SemanticDiff | list[SemanticDiff], strict: bool) -> None:
    result = _guardrail_result(diffs, strict=strict)
    _exit_if_guardrail_result_fails(result)


def _guardrail_result(
    diffs: SemanticDiff | list[SemanticDiff],
    *,
    strict: bool,
    checked_files: int | None = None,
) -> GuardrailCheckResult:
    return guardrail_result_from_diffs(
        diffs,
        strict=strict,
        checked_files=checked_files,
    )


def _emit_guardrail_reports(
    diffs: SemanticDiff | list[SemanticDiff],
    args: argparse.Namespace,
    *,
    checked_files: int | None = None,
) -> GuardrailCheckResult:
    result = _guardrail_result(
        diffs,
        strict=getattr(args, "guardrails_strict", False),
        checked_files=checked_files,
    )
    if getattr(args, "guardrails_annotations", "none") == "github":
        annotations = render_guardrail_annotations(result)
        if annotations:
            print(annotations)

    json_output = getattr(args, "guardrails_json", None)
    if json_output:
        _write_output(render_guardrail_json(result), json_output)

    sarif_output = getattr(args, "guardrails_sarif", None)
    if sarif_output:
        _write_output(render_guardrail_sarif(result), sarif_output)

    return result


def _exit_if_guardrail_result_fails(result: GuardrailCheckResult) -> None:
    if result.passed:
        return
    _err.print("[bold red]Guardrail check failed: protected semantic change detected.[/bold red]")
    sys.exit(2)


def _resolve_repo_root(start_path: str | Path) -> Path:
    """Resolve the git repository root for editor/live-server commands."""
    from intentumdiff.vcs.git_cli import NotAGitRepositoryError, resolve_repo_root

    start = Path(start_path)
    with suppress(NotAGitRepositoryError):
        return Path(resolve_repo_root(start)).resolve()
    return (start if start.is_dir() else start.parent).resolve()


# ---------------------------------------------------------------------------
# Sub-command handlers
# ---------------------------------------------------------------------------


def _asset_options_from_args(args: argparse.Namespace) -> Any:
    return {
        "dimension_policy": args.dimension_policy,
        "pixel_threshold": args.pixel_threshold,
        "region_min_area": args.region_min_area,
        "alpha_handling": args.alpha_handling,
        "max_decoded_pixels": args.max_decoded_pixels,
        "file_path": getattr(args, "file_path", None),
    }


def _print_asset_result(result: dict[str, Any]) -> None:
    _console.print(f"[bold cyan]{result.get('summary', 'Asset diff complete.')}[/bold cyan]")
    artifacts = result.get("artifacts") or {}
    if artifacts:
        for name, path in artifacts.items():
            _console.print(f"  [dim]{name}[/dim] {path}")
    warnings = result.get("warnings") or []
    for warning in warnings:
        _console.print(f"  [yellow]Warning:[/yellow] {warning}")
    decoded_cost = result.get("decoded_cost") or {}
    if decoded_cost:
        before_pixels = decoded_cost.get("before_pixels")
        after_pixels = decoded_cost.get("after_pixels")
        max_pixels = decoded_cost.get("max_decoded_pixels")
        _console.print(
            "  [dim]Decoded image cost:[/dim] "
            f"before={before_pixels} px after={after_pixels} px limit={max_pixels} px"
        )


def _emit_asset_payload(payload: dict[str, Any], *, json_output: bool) -> None:
    if json_output:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return
    if payload.get("kind") == "asset_diff_batch":
        diffs = payload.get("asset_diffs") or []
        skipped = payload.get("skipped") or []
        if not diffs and not skipped:
            _console.print("[green]No changed image assets found.[/green]")
            return
        for item in diffs:
            path = item.get("file_path") or "<asset>"
            _console.rule(path)
            _print_asset_result(item)
        for item in skipped:
            _console.print(
                f"[yellow]Skipped:[/yellow] {item.get('file_path', '<asset>')} "
                f"({item.get('reason', 'no comparable image pair')})"
            )
        return
    _print_asset_result(payload)


def _parse_fuel(value: str) -> int:
    """argparse ``type=`` for --fuel: accepts integers or 'inf'/'infinite'/-1."""
    if value.strip().lower() in ("inf", "infinite", "unlimited"):
        return -1
    try:
        n = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"invalid fuel value {value!r}: use a positive integer, -1, 'inf', or 'infinite'"
        ) from exc
    if n == -1:
        return -1
    if n < 1:
        raise argparse.ArgumentTypeError(
            f"fuel must be a positive integer (or -1 / 'inf' for unlimited), got {n}"
        )
    return n


def _warn_if_unlimited_fuel(fuel: int | None) -> None:
    """Print a visible warning if the user opted into unlimited fuel."""
    if fuel == -1:
        _err.print(
            "[yellow]Warning: unlimited Wasm fuel — plugins are uncapped and may "
            "run indefinitely on malformed input.[/yellow]"
        )
