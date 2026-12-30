"""Command-line interface, terminal formatting, and interactive menu for ctx-budget."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Callable, Sequence

from . import __version__
from .compressor import (
    SourceFile,
    compress_file,
    copy_to_clipboard,
    format_bundle,
    saved_pct,
    smart_auto_trim,
)
from .estimator import (
    DEFAULT_BUDGET,
    DEFAULT_IGNORE_DIRS,
    DEFAULT_RATIO,
    DEFAULT_TOP,
    BudgetReport,
    analyze_path,
    load_source_files,
    normalize_extensions,
    normalize_ignores,
)

DEFAULT_OUTPUT = "ctx_bundle.txt"

# ANSI SGR sequences (neon-cyber palette)
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[96m"
GREEN = "\033[92m"
AMBER = "\033[93m"
RED = "\033[91m"


class Palette:
    """Minimal ANSI color helper with clean no-color fallback."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def wrap(self, text: str, *codes: str) -> str:
        if not self.enabled or not codes:
            return text
        return f"{''.join(codes)}{text}{RESET}"

    def cyan(self, text: str) -> str:
        return self.wrap(text, CYAN, BOLD)

    def dim(self, text: str) -> str:
        return self.wrap(text, DIM)

    def amber(self, text: str) -> str:
        return self.wrap(text, AMBER)

    def green(self, text: str) -> str:
        return self.wrap(text, GREEN, BOLD)

    def red(self, text: str) -> str:
        return self.wrap(text, RED, BOLD)

    def status(self, label: str) -> str:
        key = label.strip()
        if key == "OVER":
            return self.wrap(label, RED, BOLD)
        if key == "TIGHT":
            return self.wrap(label, AMBER, BOLD)
        return self.wrap(label, GREEN, BOLD)


def _positive_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected positive integer, got {raw!r}") from exc
    if value <= 0:
        raise argparse.ArgumentTypeError(f"expected positive integer, got {value}")
    return value


def _non_negative_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected non-negative integer, got {raw!r}") from exc
    if value < 0:
        raise argparse.ArgumentTypeError(f"expected non-negative integer, got {value}")
    return value


def _positive_float(raw: str) -> float:
    try:
        value = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected positive number, got {raw!r}") from exc
    if value <= 0:
        raise argparse.ArgumentTypeError(f"expected positive number, got {value}")
    return value


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for ctx-budget."""
    default_ignore_list = ", ".join(sorted(DEFAULT_IGNORE_DIRS))
    parser = argparse.ArgumentParser(
        prog="ctx-budget",
        description=(
            "Estimate token and context-window usage and compress files into "
            "clean bundles before pasting into an LLM. Uses a character-ratio "
            "heuristic (not an exact tokenizer)."
        ),
    )
    parser.add_argument(
        "path",
        help="File or directory to inspect.",
    )
    parser.add_argument(
        "--budget",
        type=_positive_int,
        default=DEFAULT_BUDGET,
        help=f"Target context-window token budget (default: {DEFAULT_BUDGET}).",
    )
    parser.add_argument(
        "--ratio",
        type=_positive_float,
        default=DEFAULT_RATIO,
        help=(
            f"Estimated characters per token (default: {DEFAULT_RATIO}). "
            "Approximate only."
        ),
    )
    parser.add_argument(
        "--top",
        type=_non_negative_int,
        default=DEFAULT_TOP,
        help=f"Number of largest files to display (default: {DEFAULT_TOP}).",
    )
    parser.add_argument(
        "--ext",
        action="append",
        default=None,
        metavar="EXTS",
        help="Comma-separated file extensions to include (e.g. .py,.md,.txt).",
    )
    parser.add_argument(
        "--ignore",
        action="append",
        default=None,
        metavar="NAMES",
        help=(
            "Extra comma-separated file or directory names to skip "
            f"(defaults always ignored: {default_ignore_list})."
        ),
    )
    parser.add_argument(
        "--menu",
        action="store_true",
        help="Launch interactive Token Saver / Compression Menu after the report.",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        metavar="PATH",
        help=f"Bundle output path used by --menu (default: {DEFAULT_OUTPUT}).",
    )
    parser.add_argument(
        "--copy",
        action="store_true",
        dest="copy_clipboard",
        help="Copy generated bundle to clipboard via pbcopy on macOS (if available).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output machine-readable JSON report.",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI colors in terminal output.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def _truncate_path(path: str, max_len: int) -> str:
    if len(path) <= max_len:
        return path
    return "..." + path[-(max_len - 3) :]


def _render_bar(budget_pct: float, palette: Palette, width: int = 24) -> str:
    filled = min(width, int(round((budget_pct / 100.0) * width)))
    empty = width - filled
    bar_text = "#" * filled + "-" * empty
    if budget_pct > 100.0:
        color = RED
    elif budget_pct >= 75.0:
        color = AMBER
    else:
        color = GREEN
    return f"[{palette.wrap(bar_text, color)}]"


def format_report(report: BudgetReport, *, top: int, palette: Palette) -> str:
    """Format a BudgetReport for terminal display."""
    out: list[str] = []
    header = f"CTX-BUDGET // {report.target}"
    out.append(palette.cyan(header))
    out.append(
        palette.dim(
            f"Budget: {report.budget:,} tokens | Ratio: ~{report.ratio:g} chars/token "
            f"| Files: {report.total_files} | Skipped: {report.skipped_files}"
        )
    )
    out.append("")

    shown = report.files[:top] if top > 0 else ()
    if shown:
        max_path_width = min(44, max(len("FILE"), *(len(f.path) for f in shown)))
        col_header = (
            f"{'FILE':<{max_path_width}}  "
            f"{'LINES':>6}  "
            f"{'WORDS':>7}  "
            f"{'CHARS':>8}  "
            f"{'~TOKENS':>8}  "
            f"{'%BUDG':>6}  "
            f"{'STATUS':<5}"
        )
        out.append(palette.cyan(col_header))
        out.append(palette.dim("-" * len(col_header)))

        for entry in shown:
            display_name = _truncate_path(entry.path, max_path_width)
            row = (
                f"{display_name:<{max_path_width}}  "
                f"{entry.lines:>6,}  "
                f"{entry.words:>7,}  "
                f"{entry.chars:>8,}  "
                f"{entry.tokens:>8,}  "
                f"{entry.budget_pct:>5.1f}%  "
                f"{palette.status(f'{entry.status:<5}')}"
            )
            out.append(row)

        if report.total_files > len(shown):
            hidden = report.total_files - len(shown)
            out.append(palette.dim(f"... {hidden} more file(s) omitted (adjust --top)"))
        out.append("")
    elif report.total_files == 0:
        out.append(palette.dim("No matching text files found."))
        out.append("")

    delta = report.budget - report.total_tokens
    delta_label = (
        f"{delta:,} tokens remaining"
        if delta >= 0
        else f"{abs(delta):,} tokens over budget"
    )
    bar = _render_bar(report.budget_pct, palette)
    out.append(palette.cyan("SUMMARY"))
    out.append(
        f"  Totals : {report.total_lines:,} lines | {report.total_words:,} words | "
        f"{report.total_chars:,} chars | ~{report.total_tokens:,} tokens"
    )
    out.append(
        f"  Budget : {bar} {report.budget_pct:.1f}%  "
        f"{palette.status(report.status)}  ({delta_label})"
    )
    out.append(
        palette.dim(
            "  Note   : Character-ratio estimate only; "
            "not a substitute for model-specific tokenizers."
        )
    )
    return "\n".join(out)


def _should_use_color(no_color_flag: bool, stream: object) -> bool:
    if no_color_flag or os.environ.get("NO_COLOR"):
        return False
    isatty = getattr(stream, "isatty", None)
    return bool(isatty and isatty())


def _print_savings(
    before_tokens: int,
    after_tokens: int,
    palette: Palette,
    *,
    label: str,
) -> None:
    reduction = saved_pct(before_tokens, after_tokens)
    delta = before_tokens - after_tokens
    print()
    print(palette.cyan(f"COMPRESSION SUMMARY // {label}"))
    print(
        f"  Before : ~{before_tokens:,} tokens\n"
        f"  After  : ~{after_tokens:,} tokens\n"
        f"  Saved  : ~{max(0, delta):,} tokens ({reduction:.1f}%)"
    )


def _write_bundle_output(
    bundle_text: str,
    output_path: str,
    copy_flag: bool,
    palette: Palette,
) -> None:
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(bundle_text, encoding="utf-8")
    print(palette.green(f"  Wrote bundle -> {destination}"))

    if copy_flag:
        ok, message = copy_to_clipboard(bundle_text)
        printer = palette.green if ok else palette.amber
        print(printer(f"  Clipboard : {message}"))


def _run_compression_mode(
    sources: Sequence[SourceFile],
    mode: str,
    label: str,
    *,
    ratio: float,
    output_path: str,
    copy_flag: bool,
    palette: Palette,
) -> None:
    compressed = [compress_file(src, mode, ratio=ratio) for src in sources]
    before_tokens = sum(entry.before_tokens for entry in compressed)
    after_tokens = sum(entry.after_tokens for entry in compressed)

    _print_savings(before_tokens, after_tokens, palette, label=label)
    for entry in compressed:
        note = palette.amber(" [fallback: whitespace]") if entry.fallback else ""
        print(
            f"  - {entry.path}: ~{entry.before_tokens:,} -> "
            f"~{entry.after_tokens:,} tokens{note}"
        )

    bundle = format_bundle([(entry.path, entry.content) for entry in compressed])
    _write_bundle_output(bundle, output_path, copy_flag, palette)


def _run_auto_trim_mode(
    sources: Sequence[SourceFile],
    *,
    budget: int,
    output_path: str,
    copy_flag: bool,
    palette: Palette,
    prompt_fn: Callable[[str], str],
) -> None:
    raw_pinned = prompt_fn(
        "Optional pinned paths (comma-separated, Enter for none): "
    )
    result = smart_auto_trim(sources, budget, pinned=raw_pinned)
    _print_savings(
        result.before_tokens,
        result.after_tokens,
        palette,
        label=f"Smart Auto-Trim ({budget:,} token budget)",
    )

    print(palette.green(f"  INCLUDED ({len(result.included)}):"))
    for entry in result.included:
        pin_tag = palette.cyan(" [pinned]") if entry.path in result.pinned else ""
        print(f"    + {entry.path} (~{entry.tokens:,} tokens){pin_tag}")

    print(palette.amber(f"  SKIPPED ({len(result.skipped)}):"))
    if result.skipped:
        for entry in result.skipped:
            print(f"    - {entry.path} (~{entry.tokens:,} tokens)")
    else:
        print(palette.dim("    (none)"))

    bundle = format_bundle([(entry.path, entry.content) for entry in result.included])
    _write_bundle_output(bundle, output_path, copy_flag, palette)


def run_interactive_menu(
    sources: Sequence[SourceFile],
    *,
    budget: int,
    ratio: float,
    output_path: str,
    copy_flag: bool,
    palette: Palette,
    prompt_fn: Callable[[str], str] = input,
) -> int:
    """Display the interactive Token Saver / Compression Menu."""
    print()
    print(palette.cyan("TOKEN SAVER // COMPRESSION MENU"))
    print("  [1] Squash Whitespace")
    print("  [2] Strip Comments & Docstrings (Safe Mode, .py AST/tokenize)")
    print("  [3] Python Skeleton Mode (Signatures Only, .py AST)")
    print("  [4] Smart Auto-Trim to Budget")
    print("  [0] Quit (do not write any file)")

    try:
        choice = prompt_fn("Select option [0-4]: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        print(palette.dim("Exiting without writing a bundle."))
        return 0

    if choice == "0" or choice == "":
        print(palette.dim("Exiting without writing a bundle."))
        return 0
    if choice == "1":
        _run_compression_mode(
            sources,
            "squash",
            "Squash Whitespace",
            ratio=ratio,
            output_path=output_path,
            copy_flag=copy_flag,
            palette=palette,
        )
        return 0
    if choice == "2":
        _run_compression_mode(
            sources,
            "strip",
            "Strip Comments & Docstrings (Safe Mode)",
            ratio=ratio,
            output_path=output_path,
            copy_flag=copy_flag,
            palette=palette,
        )
        return 0
    if choice == "3":
        _run_compression_mode(
            sources,
            "skeleton",
            "Python Skeleton Mode",
            ratio=ratio,
            output_path=output_path,
            copy_flag=copy_flag,
            palette=palette,
        )
        return 0
    if choice == "4":
        _run_auto_trim_mode(
            sources,
            budget=budget,
            output_path=output_path,
            copy_flag=copy_flag,
            palette=palette,
            prompt_fn=prompt_fn,
        )
        return 0

    print(f"ctx-budget: error: invalid menu choice {choice!r}", file=sys.stderr)
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning exit code 0 (fit), 1 (over), or 2 (error)."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else 2

    extensions = normalize_extensions(args.ext)
    ignore_names = normalize_ignores(args.ignore)

    try:
        report = analyze_path(
            args.path,
            budget=args.budget,
            ratio=args.ratio,
            extensions=extensions,
            ignore_names=ignore_names,
        )
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"ctx-budget: error: {exc}", file=sys.stderr)
        return 2

    palette = Palette(enabled=_should_use_color(args.no_color, sys.stdout))

    if args.as_json:
        print(json.dumps(report.to_dict(top=args.top), indent=2))
    else:
        print(format_report(report, top=args.top, palette=palette))

    if args.menu and not args.as_json:
        if report.total_files == 0:
            print(palette.dim("\nNo matching text files to bundle."))
            return 0
        raw_sources = load_source_files(
            args.path,
            ratio=args.ratio,
            extensions=extensions,
            ignore_names=ignore_names,
        )
        sources = [SourceFile(p, content, tok) for p, content, tok in raw_sources]
        menu_code = run_interactive_menu(
            sources,
            budget=args.budget,
            ratio=args.ratio,
            output_path=args.output,
            copy_flag=args.copy_clipboard,
            palette=palette,
        )
        if menu_code != 0:
            return menu_code

    return 1 if report.status == "OVER" else 0
