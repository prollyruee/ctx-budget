"""Token and context-window budget estimator and compressor for local files."""

from .compressor import (
    CompressedFile,
    SourceFile,
    TrimResult,
    compress_file,
    copy_to_clipboard,
    format_bundle,
    python_skeleton,
    saved_pct,
    smart_auto_trim,
    squash_whitespace,
    strip_comments_and_docstrings,
)
from .estimator import (
    DEFAULT_BUDGET,
    DEFAULT_IGNORE_DIRS,
    DEFAULT_RATIO,
    DEFAULT_TOP,
    BudgetReport,
    FileStats,
    analyze_path,
    classify_status,
    estimate_tokens,
    load_source_files,
)

__version__ = "0.1.0"

__all__ = [
    "DEFAULT_BUDGET",
    "DEFAULT_IGNORE_DIRS",
    "DEFAULT_RATIO",
    "DEFAULT_TOP",
    "BudgetReport",
    "CompressedFile",
    "FileStats",
    "SourceFile",
    "TrimResult",
    "__version__",
    "analyze_path",
    "classify_status",
    "compress_file",
    "copy_to_clipboard",
    "estimate_tokens",
    "format_bundle",
    "load_source_files",
    "python_skeleton",
    "saved_pct",
    "smart_auto_trim",
    "squash_whitespace",
    "strip_comments_and_docstrings",
]
