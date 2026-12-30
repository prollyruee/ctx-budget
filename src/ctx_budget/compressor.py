"""Pure, deterministic text compression and bundle helpers for ctx-budget."""

from __future__ import annotations

import ast
import copy
import io
import shutil
import subprocess
import tokenize
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .estimator import DEFAULT_RATIO, estimate_tokens

CODE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".rs",
        ".go",
        ".java",
        ".kt",
        ".rb",
        ".sh",
    }
)

DOC_CONFIG_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".md",
        ".json",
        ".toml",
        ".yaml",
        ".yml",
        ".ini",
        ".cfg",
        ".txt",
        ".rst",
    }
)


@dataclass(frozen=True)
class SourceFile:
    """In-memory snapshot of a file to compress or bundle."""

    path: str
    content: str
    tokens: int


@dataclass(frozen=True)
class CompressedFile:
    """Result of compressing a single file without modifying disk."""

    path: str
    content: str
    before_tokens: int
    after_tokens: int
    fallback: bool = False
    mode: str = "squash"

    @property
    def saved_tokens(self) -> int:
        return max(0, self.before_tokens - self.after_tokens)


@dataclass(frozen=True)
class TrimResult:
    """Result of priority-based auto-trimming to a token budget."""

    budget: int
    before_tokens: int
    after_tokens: int
    included: tuple[SourceFile, ...]
    skipped: tuple[SourceFile, ...]
    pinned: frozenset[str]

    @property
    def saved_tokens(self) -> int:
        return max(0, self.before_tokens - self.after_tokens)


def squash_whitespace(text: str) -> str:
    """Strip trailing spaces, trim blank-only lines, and collapse blank runs."""
    lines = text.splitlines()
    squashed: list[str] = []
    blank_open = False

    for raw_line in lines:
        line = raw_line.rstrip()
        if not line:
            if squashed and not blank_open:
                squashed.append("")
                blank_open = True
            continue
        squashed.append(line)
        blank_open = False

    while squashed and not squashed[-1]:
        squashed.pop()

    if not squashed:
        return ""
    return "\n".join(squashed) + "\n"


def _is_python_file(filename: str) -> bool:
    return Path(filename).suffix.lower() == ".py"


def _line_start_offsets(text: str) -> list[int]:
    offsets = [0]
    for line in text.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    return offsets


def _pos_to_offset(offsets: Sequence[int], line: int, col: int) -> int:
    return offsets[line - 1] + col


def _docstring_edits(tree: ast.AST, offsets: Sequence[int]) -> list[tuple[int, int, str]]:
    edits: list[tuple[int, int, str]] = []
    targets = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for node in ast.walk(tree):
        if not isinstance(node, targets) or not node.body:
            continue
        first = node.body[0]
        if not (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            continue
        if first.end_lineno is None or first.end_col_offset is None:
            continue
        start = _pos_to_offset(offsets, first.lineno, first.col_offset)
        end = _pos_to_offset(offsets, first.end_lineno, first.end_col_offset)
        replacement = (
            "pass"
            if len(node.body) == 1 and not isinstance(node, ast.Module)
            else ""
        )
        edits.append((start, end, replacement))
    return edits


def _comment_edits(text: str, offsets: Sequence[int]) -> list[tuple[int, int, str]]:
    edits: list[tuple[int, int, str]] = []
    reader = io.StringIO(text).readline
    for tok in tokenize.generate_tokens(reader):
        if tok.type == tokenize.COMMENT:
            start = _pos_to_offset(offsets, tok.start[0], tok.start[1])
            end = _pos_to_offset(offsets, tok.end[0], tok.end[1])
            edits.append((start, end, ""))
    return edits


def _apply_edits(text: str, edits: Sequence[tuple[int, int, str]]) -> str:
    result = text
    for start, end, replacement in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        result = result[:start] + replacement + result[end:]
    return result


def strip_comments_and_docstrings(text: str, filename: str = "") -> tuple[str, bool]:
    """Strip comments and docstrings from valid Python files safely.

    Non-Python files and unparseable Python files fall back to whitespace squash
    and return ``used_fallback=True``.
    """
    if not _is_python_file(filename):
        return squash_whitespace(text), True

    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return squash_whitespace(text), True

    offsets = _line_start_offsets(text)
    try:
        edits = _docstring_edits(tree, offsets) + _comment_edits(text, offsets)
    except (tokenize.TokenError, IndentationError):
        return squash_whitespace(text), True

    cleaned = _apply_edits(text, edits)
    return squash_whitespace(cleaned), False


def _stub_ellipsis() -> ast.Expr:
    return ast.Expr(value=ast.Constant(value=...))


def _skeletonize_node(node: ast.stmt) -> ast.stmt | None:
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return copy.deepcopy(node)
    if isinstance(node, ast.AnnAssign):
        return copy.deepcopy(node)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        stub = copy.deepcopy(node)
        stub.body = [_stub_ellipsis()]
        return stub
    if isinstance(node, ast.ClassDef):
        stub_cls = copy.deepcopy(node)
        kept_body: list[ast.stmt] = []
        for child in stub_cls.body:
            skeleton_child = _skeletonize_node(child)
            if skeleton_child is not None:
                kept_body.append(skeleton_child)
        stub_cls.body = kept_body if kept_body else [_stub_ellipsis()]
        return stub_cls
    return None


def python_skeleton(text: str, filename: str = "") -> tuple[str, bool]:
    """Emit Python imports, class/function signatures, type hints, and ``...`` stubs.

    Non-Python files and unparseable Python files fall back to whitespace squash
    and return ``used_fallback=True``.
    """
    if not _is_python_file(filename):
        return squash_whitespace(text), True

    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return squash_whitespace(text), True

    body: list[ast.stmt] = []
    for stmt in tree.body:
        skeleton_stmt = _skeletonize_node(stmt)
        if skeleton_stmt is not None:
            body.append(skeleton_stmt)

    if not body:
        return "", False

    module = ast.Module(body=body, type_ignores=[])
    ast.fix_missing_locations(module)
    return squash_whitespace(ast.unparse(module)), False


def compress_file(
    source: SourceFile,
    mode: str,
    *,
    ratio: float = DEFAULT_RATIO,
) -> CompressedFile:
    """Compress a single SourceFile according to ``mode``."""
    if mode == "squash":
        content = squash_whitespace(source.content)
        fallback = False
    elif mode == "strip":
        content, fallback = strip_comments_and_docstrings(source.content, source.path)
    elif mode == "skeleton":
        content, fallback = python_skeleton(source.content, source.path)
    else:
        raise ValueError(f"unknown compression mode: {mode!r}")

    after_tokens = estimate_tokens(len(content), ratio)
    return CompressedFile(
        path=source.path,
        content=content,
        before_tokens=source.tokens,
        after_tokens=after_tokens,
        fallback=fallback,
        mode=mode,
    )


def file_priority(path: str) -> int:
    """Return sort priority tier (lower is higher priority)."""
    ext = Path(path).suffix.lower()
    if ext in CODE_EXTENSIONS:
        return 1
    if ext in DOC_CONFIG_EXTENSIONS:
        return 2
    return 3


def normalize_pinned(raw: str | Iterable[str] | None) -> frozenset[str]:
    """Parse comma-separated pinned relative paths."""
    if raw is None:
        return frozenset()
    items = [raw] if isinstance(raw, str) else list(raw)
    pinned: set[str] = set()
    for item in items:
        for part in item.split(","):
            cleaned = part.strip().replace("\\", "/")
            if cleaned.startswith("./"):
                cleaned = cleaned[2:]
            if cleaned:
                pinned.add(cleaned)
    return frozenset(pinned)


def smart_auto_trim(
    files: Sequence[SourceFile],
    budget: int,
    *,
    pinned: Iterable[str] = (),
) -> TrimResult:
    """Select files to fit within ``budget`` by priority, honoring pinned paths.

    Pinned files are always included first. Remaining files are ranked by
    extension priority (source code, then configs/docs, then other), then by
    smaller token count and path for deterministic packing.
    """
    if budget <= 0:
        raise ValueError("budget must be a positive integer")

    pinned_set = normalize_pinned(pinned)
    before_tokens = sum(f.tokens for f in files)

    pinned_files = sorted(
        (f for f in files if f.path in pinned_set),
        key=lambda f: f.path,
    )
    remaining_files = sorted(
        (f for f in files if f.path not in pinned_set),
        key=lambda f: (file_priority(f.path), f.tokens, f.path),
    )

    included: list[SourceFile] = []
    skipped: list[SourceFile] = []
    used = 0

    for entry in pinned_files:
        included.append(entry)
        used += entry.tokens

    for entry in remaining_files:
        if used + entry.tokens <= budget:
            included.append(entry)
            used += entry.tokens
        else:
            skipped.append(entry)

    return TrimResult(
        budget=budget,
        before_tokens=before_tokens,
        after_tokens=used,
        included=tuple(included),
        skipped=tuple(skipped),
        pinned=pinned_set,
    )


def format_bundle(entries: Sequence[tuple[str, str]]) -> str:
    """Format ``(path, content)`` pairs into a single clean text bundle."""
    sections: list[str] = []
    for path, content in entries:
        body = content if content.endswith("\n") or not content else content + "\n"
        sections.append(f"=== FILE: {path} ===\n{body}")
    return "\n".join(sections)


def saved_pct(before_tokens: int, after_tokens: int) -> float:
    """Return percentage reduction from ``before_tokens`` to ``after_tokens``."""
    if before_tokens <= 0:
        return 0.0
    return ((before_tokens - after_tokens) / before_tokens) * 100.0


def copy_to_clipboard(text: str) -> tuple[bool, str]:
    """Copy text to the macOS clipboard via ``pbcopy`` if available."""
    pbcopy = shutil.which("pbcopy")
    if pbcopy is None:
        return False, "pbcopy unavailable; skipped clipboard copy."
    try:
        subprocess.run(
            [pbcopy],
            input=text.encode("utf-8"),
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"clipboard copy failed ({exc}); skipped."
    return True, "Copied bundle to clipboard via pbcopy."
