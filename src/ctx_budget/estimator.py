"""Core file scanning and character-ratio token estimation."""

from __future__ import annotations

import math
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

DEFAULT_BUDGET = 8192
DEFAULT_RATIO = 4.0
DEFAULT_TOP = 10
DEFAULT_IGNORE_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        "dist",
        "build",
    }
)

TIGHT_THRESHOLD_PCT = 75.0
OVER_THRESHOLD_PCT = 100.0
BINARY_SNIFF_BYTES = 4096


@dataclass(frozen=True)
class FileStats:
    """Usage statistics for a single text file."""

    path: str
    lines: int
    words: int
    chars: int
    tokens: int
    budget_pct: float
    status: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class BudgetReport:
    """Aggregate report for a scanned file or directory."""

    target: str
    budget: int
    ratio: float
    total_files: int
    skipped_files: int
    total_lines: int
    total_words: int
    total_chars: int
    total_tokens: int
    budget_pct: float
    status: str
    files: tuple[FileStats, ...]

    def to_dict(self, top: int | None = None) -> dict[str, object]:
        shown = self.files if top is None else self.files[:top]
        return {
            "target": self.target,
            "budget": self.budget,
            "ratio": self.ratio,
            "estimate_note": (
                "Estimated using a character-to-token ratio; "
                "not a substitute for model-specific tokenizers."
            ),
            "summary": {
                "files": self.total_files,
                "skipped": self.skipped_files,
                "lines": self.total_lines,
                "words": self.total_words,
                "chars": self.total_chars,
                "tokens": self.total_tokens,
                "budget_pct": round(self.budget_pct, 2),
                "status": self.status,
            },
            "files": [
                {
                    **entry.to_dict(),
                    "budget_pct": round(entry.budget_pct, 2),
                }
                for entry in shown
            ],
        }


def classify_status(budget_pct: float) -> str:
    """Classify a budget percentage as FIT, TIGHT, or OVER."""
    if budget_pct > OVER_THRESHOLD_PCT:
        return "OVER"
    if budget_pct >= TIGHT_THRESHOLD_PCT:
        return "TIGHT"
    return "FIT"


def estimate_tokens(char_count: int, ratio: float = DEFAULT_RATIO) -> int:
    """Estimate token count from character count using a fixed ratio."""
    if ratio <= 0:
        raise ValueError("ratio must be a positive number")
    if char_count <= 0:
        return 0
    return math.ceil(char_count / ratio)


def normalize_extensions(raw_exts: Iterable[str] | None) -> frozenset[str] | None:
    """Normalize extension filters to lowercase strings with leading dots."""
    if raw_exts is None:
        return None
    normalized: set[str] = set()
    for item in raw_exts:
        for part in item.split(","):
            ext = part.strip().lower()
            if not ext:
                continue
            if not ext.startswith("."):
                ext = f".{ext}"
            normalized.add(ext)
    return frozenset(normalized) if normalized else None


def normalize_ignores(raw_ignores: Iterable[str] | None) -> frozenset[str]:
    """Merge user-supplied ignore names with the default ignore set."""
    if raw_ignores is None:
        return DEFAULT_IGNORE_DIRS
    ignored = set(DEFAULT_IGNORE_DIRS)
    for item in raw_ignores:
        for part in item.split(","):
            name = part.strip()
            if name:
                ignored.add(name)
    return frozenset(ignored)


def _is_probably_binary(sample: bytes) -> bool:
    """Heuristic check for binary content using NUL bytes."""
    return b"\x00" in sample


def _read_text_file(path: Path) -> str | None:
    """Read a UTF-8 text file, returning None for binary or unreadable files."""
    try:
        with path.open("rb") as fh:
            head = fh.read(BINARY_SNIFF_BYTES)
            if _is_probably_binary(head):
                return None
            rest = fh.read()
        raw = head + rest
        return raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _build_file_stats(
    file_path: Path,
    display_path: str,
    budget: int,
    ratio: float,
) -> FileStats | None:
    """Compute stats for a single file, or None if skipped."""
    text = _read_text_file(file_path)
    if text is None:
        return None
    chars = len(text)
    words = len(text.split())
    lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    tokens = estimate_tokens(chars, ratio)
    pct = (tokens / budget) * 100.0
    return FileStats(
        path=display_path,
        lines=lines,
        words=words,
        chars=chars,
        tokens=tokens,
        budget_pct=pct,
        status=classify_status(pct),
    )


def _iter_target_files(
    target: Path,
    extensions: frozenset[str] | None,
    ignore_names: frozenset[str],
) -> tuple[list[tuple[Path, str]], int]:
    """Collect candidate files and count skipped files."""
    if target.is_file():
        return [(target, target.name)], 0

    candidates: list[tuple[Path, str]] = []
    skipped = 0
    for root, dirs, filenames in os.walk(target):
        dirs[:] = sorted(d for d in dirs if d not in ignore_names)
        root_path = Path(root)
        for filename in sorted(filenames):
            if filename in ignore_names:
                skipped += 1
                continue
            file_path = root_path / filename
            if extensions is not None and file_path.suffix.lower() not in extensions:
                continue
            rel_path = file_path.relative_to(target).as_posix()
            candidates.append((file_path, rel_path))
    return candidates, skipped


def analyze_path(
    target: str | Path,
    *,
    budget: int = DEFAULT_BUDGET,
    ratio: float = DEFAULT_RATIO,
    extensions: frozenset[str] | None = None,
    ignore_names: frozenset[str] | None = None,
) -> BudgetReport:
    """Scan a file or directory and compute a context-window budget report."""
    if budget <= 0:
        raise ValueError("budget must be a positive integer")
    if ratio <= 0:
        raise ValueError("ratio must be a positive number")

    target_path = Path(target)
    if not target_path.exists():
        raise FileNotFoundError(f"path not found: {target}")

    effective_ignores = DEFAULT_IGNORE_DIRS if ignore_names is None else ignore_names
    candidates, skipped = _iter_target_files(target_path, extensions, effective_ignores)

    file_stats: list[FileStats] = []
    for file_path, display_path in candidates:
        stats = _build_file_stats(file_path, display_path, budget, ratio)
        if stats is None:
            skipped += 1
            continue
        file_stats.append(stats)

    file_stats.sort(key=lambda entry: (-entry.tokens, entry.path))

    total_lines = sum(entry.lines for entry in file_stats)
    total_words = sum(entry.words for entry in file_stats)
    total_chars = sum(entry.chars for entry in file_stats)
    total_tokens = sum(entry.tokens for entry in file_stats)
    budget_pct = (total_tokens / budget) * 100.0

    return BudgetReport(
        target=str(target_path),
        budget=budget,
        ratio=ratio,
        total_files=len(file_stats),
        skipped_files=skipped,
        total_lines=total_lines,
        total_words=total_words,
        total_chars=total_chars,
        total_tokens=total_tokens,
        budget_pct=budget_pct,
        status=classify_status(budget_pct),
        files=tuple(file_stats),
    )


def load_source_files(
    target: str | Path,
    *,
    ratio: float = DEFAULT_RATIO,
    extensions: frozenset[str] | None = None,
    ignore_names: frozenset[str] | None = None,
) -> list[tuple[str, str, int]]:
    """Read matching text files as ``(display_path, content, est_tokens)`` tuples."""
    if ratio <= 0:
        raise ValueError("ratio must be a positive number")

    target_path = Path(target)
    if not target_path.exists():
        raise FileNotFoundError(f"path not found: {target}")

    effective_ignores = DEFAULT_IGNORE_DIRS if ignore_names is None else ignore_names
    candidates, _ = _iter_target_files(target_path, extensions, effective_ignores)

    loaded: list[tuple[str, str, int]] = []
    for file_path, display_path in candidates:
        text = _read_text_file(file_path)
        if text is None:
            continue
        loaded.append((display_path, text, estimate_tokens(len(text), ratio)))
    loaded.sort(key=lambda item: (-item[2], item[0]))
    return loaded
