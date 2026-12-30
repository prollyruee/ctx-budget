"""Cross-platform desktop GUI for ctx-budget (macOS, Windows, Linux).

Uses Python's built-in tkinter/ttk toolkit so it runs with zero external
dependencies. Reuses the pure estimator module.

Made by Sathindu Chathumina.
"""

from __future__ import annotations

import json
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import __version__
from .ai_picker import (
    AI_WEB_URLS,
    API_KEY_URLS,
    PROVIDERS,
    build_file_manifest,
    build_picker_prompt,
    call_provider,
    parse_picker_response,
)
from .compressor import format_bundle
from .estimator import (
    DEFAULT_BUDGET,
    DEFAULT_RATIO,
    BudgetReport,
    analyze_path,
    normalize_extensions,
    normalize_ignores,
)

# Modern neon-cyber palette
BG = "#070b14"
SURFACE = "#0f1729"
SURFACE_ALT = "#152038"
CARD_BORDER = "#243452"
INPUT_BG = "#0b1220"
INPUT_BORDER = "#2b3e61"
TEXT = "#eef2ff"
DIM = "#94a3b8"
CYAN = "#22d3ee"
CYAN_DARK = "#0891b2"
PURPLE = "#a78bfa"
GREEN = "#34d399"
AMBER = "#fbbf24"
RED = "#f87171"

CREDIT_LINE = "Made by Sathindu Chathumina"
MAX_RECENT = 6
RECENT_FILE = Path.home() / ".ctx_budget_recent.json"

MODEL_PRESETS: dict[str, int] = {
    "Local / Small (8k)": 8192,
    "Standard (16k)": 16384,
    "Medium (32k)": 32768,
    "Large (64k)": 65536,
    "GPT-4o (128k)": 128000,
    "Claude (200k)": 200000,
    "Gemini (1M)": 1000000,
}

HELP_TOPICS: dict[str, tuple[str, str]] = {
    "model": (
        "Model Preset",
        "Quickly pick a target LLM context window.\n\n"
        "Choosing a preset automatically fills the Budget box for you. "
        "You can still type any custom number into Budget at any time.",
    ),
    "budget": (
        "Budget (Token Limit)",
        "The maximum number of tokens your target model or prompt can hold.\n\n"
        "Status colors compare your files against this number:\n"
        "  • FIT   (< 75%)\n"
        "  • TIGHT (75%–100%)\n"
        "  • OVER  (> 100%)",
    ),
    "ratio": (
        "Ratio (chars/token)",
        "Estimated number of text characters per token.\n\n"
        "Default is 4.0, which is a rough rule of thumb for English prose and "
        "most source code.\n\n"
        "  • Lower (e.g. 3.0–3.5) — stricter estimate for dense code/JSON\n"
        "  • Higher (e.g. 4.5)    — looser estimate for simple prose\n\n"
        "Note: Always approximate — not a replacement for a model's real tokenizer.",
    ),
    "ext": (
        "Ext (File Extensions)",
        "Optional filter to include ONLY certain file types.\n\n"
        "Separate multiple extensions with commas:\n"
        "  Example: .py, .md, .txt\n\n"
        "Leave empty to scan all readable text files.",
    ),
    "ignore": (
        "Extra ignore",
        "Extra folder or file names to skip while scanning.\n\n"
        "Separate multiple names with commas:\n"
        "  Example: coverage, .cache, lockfiles\n\n"
        "Built-in defaults are always skipped:\n"
        "  .git, node_modules, __pycache__, .venv, venv, dist, build",
    ),
    "recent": (
        "Recent Folders",
        f"Remembers the last {MAX_RECENT} folders or files you scanned so you "
        "can jump back to them with one click.\n\n"
        "Saved locally in your home directory (~/.ctx_budget_recent.json).",
    ),
}


def load_recent_paths(store: Path = RECENT_FILE) -> list[str]:
    """Load recent scanned paths from disk, returning an empty list on error."""
    try:
        data = json.loads(store.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [str(item) for item in data if isinstance(item, str) and item.strip()][:MAX_RECENT]


def record_recent_path(
    path: str,
    store: Path = RECENT_FILE,
    *,
    limit: int = MAX_RECENT,
) -> list[str]:
    """Prepend ``path`` to the recent list, deduplicate, save, and return it."""
    cleaned = str(Path(path).resolve()) if path.strip() else ""
    if not cleaned:
        return load_recent_paths(store)
    existing = [item for item in load_recent_paths(store) if item != cleaned]
    updated = [cleaned, *existing][:limit]
    try:
        store.write_text(json.dumps(updated, indent=2), encoding="utf-8")
    except OSError:
        pass
    return updated


def clear_recent_paths(store: Path = RECENT_FILE) -> None:
    """Clear the saved recent paths file."""
    try:
        store.write_text("[]", encoding="utf-8")
    except OSError:
        pass


class CtxBudgetApp:
    """Main desktop window for ctx-budget."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"CTX-BUDGET v{__version__} — {CREDIT_LINE}")
        self.root.geometry("980x700")
        self.root.minsize(780, 560)
        self.root.configure(bg=BG)

        self.target_var = tk.StringVar()
        self.recent_var = tk.StringVar()
        self.model_var = tk.StringVar(value="Local / Small (8k)")
        self.budget_var = tk.StringVar(value=str(DEFAULT_BUDGET))
        self.ratio_var = tk.StringVar(value=str(DEFAULT_RATIO))
        self.ext_var = tk.StringVar(value="")
        self.ignore_var = tk.StringVar(value="")

        self.kpi_files_var = tk.StringVar(value="—")
        self.kpi_tokens_var = tk.StringVar(value="—")
        self.kpi_pct_var = tk.StringVar(value="—")
        self.kpi_status_var = tk.StringVar(value="READY")
        self.summary_var = tk.StringVar(value="Pick a folder or file, then click Scan Files.")

        self._current_report: BudgetReport | None = None
        self._help_popup: tk.Toplevel | None = None
        self._recent_paths: list[str] = load_recent_paths()

        self._configure_styles()
        self._build_layout()

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        # "clam" lets us style borders, fields, and scrollbars on macOS, Windows, and Linux.
        if "clam" in style.theme_names():
            style.theme_use("clam")

        style.configure(".", background=BG, foreground=TEXT, fieldbackground=INPUT_BG)
        style.configure("TFrame", background=BG)

        style.configure(
            "TEntry",
            fieldbackground=INPUT_BG,
            foreground=TEXT,
            bordercolor=INPUT_BORDER,
            lightcolor=INPUT_BORDER,
            darkcolor=INPUT_BORDER,
            insertcolor=CYAN,
            padding=(6, 5),
        )
        style.map(
            "TEntry",
            bordercolor=[("focus", CYAN)],
            lightcolor=[("focus", CYAN)],
            darkcolor=[("focus", CYAN)],
        )

        style.configure(
            "TCombobox",
            fieldbackground=INPUT_BG,
            background=SURFACE_ALT,
            foreground=TEXT,
            arrowcolor=CYAN,
            bordercolor=INPUT_BORDER,
            lightcolor=INPUT_BORDER,
            darkcolor=INPUT_BORDER,
            padding=(6, 4),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", INPUT_BG)],
            foreground=[("readonly", TEXT)],
            bordercolor=[("focus", CYAN)],
            lightcolor=[("focus", CYAN)],
            darkcolor=[("focus", CYAN)],
            selectbackground=[("readonly", INPUT_BG)],
            selectforeground=[("readonly", TEXT)],
        )

        style.configure(
            "Treeview",
            background=INPUT_BG,
            fieldbackground=INPUT_BG,
            foreground=TEXT,
            rowheight=26,
            bordercolor=CARD_BORDER,
            lightcolor=CARD_BORDER,
            darkcolor=CARD_BORDER,
            relief="flat",
            font=("Courier", 10),
        )
        style.configure(
            "Treeview.Heading",
            background=SURFACE_ALT,
            foreground=CYAN,
            bordercolor=CARD_BORDER,
            lightcolor=CARD_BORDER,
            darkcolor=CARD_BORDER,
            relief="flat",
            padding=(6, 6),
            font=("Helvetica", 10, "bold"),
        )
        style.map("Treeview", background=[("selected", "#1d3557")], foreground=[("selected", TEXT)])
        style.map("Treeview.Heading", background=[("active", "#1d2c4a")])

        style.configure(
            "Vertical.TScrollbar",
            background=SURFACE_ALT,
            troughcolor=INPUT_BG,
            bordercolor=CARD_BORDER,
            arrowcolor=CYAN,
        )

        style.configure(
            "Fit.Horizontal.TProgressbar",
            troughcolor=INPUT_BG,
            background=GREEN,
            bordercolor=CARD_BORDER,
            lightcolor=GREEN,
            darkcolor=GREEN,
            thickness=10,
        )
        style.configure(
            "Tight.Horizontal.TProgressbar",
            troughcolor=INPUT_BG,
            background=AMBER,
            bordercolor=CARD_BORDER,
            lightcolor=AMBER,
            darkcolor=AMBER,
            thickness=10,
        )
        style.configure(
            "Over.Horizontal.TProgressbar",
            troughcolor=INPUT_BG,
            background=RED,
            bordercolor=CARD_BORDER,
            lightcolor=RED,
            darkcolor=RED,
            thickness=10,
        )

    def _make_card(self, parent: tk.Misc, *, border: str = CARD_BORDER, pad: int = 12) -> tk.Frame:
        outer = tk.Frame(parent, bg=SURFACE, highlightbackground=border, highlightthickness=1)
        inner = tk.Frame(outer, bg=SURFACE, padx=pad, pady=pad)
        inner.pack(fill="both", expand=True)
        outer._inner = inner  # type: ignore[attr-defined]
        return outer

    def _make_button(
        self,
        parent: tk.Misc,
        text: str,
        command: object,
        *,
        bg: str = SURFACE_ALT,
        fg: str = TEXT,
        hover_bg: str = "#1f2e4d",
        border: str = INPUT_BORDER,
        font: tuple[object, ...] = ("Helvetica", 10, "bold"),
        padx: int = 12,
        pady: int = 6,
    ) -> tk.Label:
        btn = tk.Label(
            parent,
            text=text,
            bg=bg,
            fg=fg,
            font=font,
            padx=padx,
            pady=pady,
            cursor="hand2",
            highlightbackground=border,
            highlightthickness=1,
        )
        btn.bind("<Button-1>", lambda _e: command())  # type: ignore[operator]
        btn.bind("<Enter>", lambda _e: btn.configure(bg=hover_bg))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
        return btn

    def _make_help_badge(self, parent: tk.Misc, topic_key: str) -> tk.Label:
        badge = tk.Label(
            parent,
            text="?",
            bg=SURFACE_ALT,
            fg=CYAN,
            font=("Helvetica", 9, "bold"),
            width=2,
            cursor="question_arrow",
            highlightbackground=CYAN_DARK,
            highlightthickness=1,
        )
        badge.bind("<Button-1>", lambda e: self._show_help(topic_key, e))
        badge.bind("<Enter>", lambda _e: badge.configure(bg=CYAN, fg="#041016"))
        badge.bind("<Leave>", lambda _e: badge.configure(bg=SURFACE_ALT, fg=CYAN))
        return badge

    def _show_help(self, topic_key: str, event: tk.Event) -> None:  # type: ignore[type-arg]
        if self._help_popup is not None and self._help_popup.winfo_exists():
            self._help_popup.destroy()

        title, body = HELP_TOPICS[topic_key]
        popup = tk.Toplevel(self.root)
        popup.title(title)
        popup.configure(bg=SURFACE, highlightbackground=CYAN, highlightthickness=1)
        popup.resizable(False, False)
        popup.transient(self.root)

        x = min(event.x_root + 12, self.root.winfo_screenwidth() - 380)
        y = min(event.y_root + 12, self.root.winfo_screenheight() - 240)
        popup.geometry(f"+{max(12, x)}+{max(12, y)}")

        wrap = tk.Frame(popup, bg=SURFACE, padx=14, pady=12)
        wrap.pack(fill="both", expand=True)

        tk.Label(
            wrap,
            text=title,
            bg=SURFACE,
            fg=CYAN,
            font=("Helvetica", 12, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        tk.Label(
            wrap,
            text=body,
            bg=SURFACE,
            fg=TEXT,
            font=("Helvetica", 10),
            justify="left",
            wraplength=340,
            anchor="w",
        ).pack(fill="x", pady=(0, 10))

        self._make_button(
            wrap,
            "Got it",
            popup.destroy,
            bg=CYAN,
            fg="#041016",
            hover_bg="#67e8f9",
            border=CYAN,
            padx=14,
            pady=4,
        ).pack(anchor="e")

        popup.bind("<Escape>", lambda _e: popup.destroy())
        self._help_popup = popup

    def _build_layout(self) -> None:
        # Thin neon accent bar along top edge
        tk.Frame(self.root, bg=CYAN, height=3).pack(fill="x")

        container = tk.Frame(self.root, bg=BG, padx=16, pady=14)
        container.pack(fill="both", expand=True)

        # Header
        header = tk.Frame(container, bg=BG)
        header.pack(fill="x", pady=(0, 12))
        tk.Label(
            header,
            text="CTX-BUDGET",
            bg=BG,
            fg=CYAN,
            font=("Helvetica", 20, "bold"),
            anchor="w",
        ).pack(anchor="w")

        # Controls card
        controls_card = self._make_card(container, pad=12)
        controls_card.pack(fill="x", pady=(0, 10))
        controls = controls_card._inner  # type: ignore[attr-defined]

        # Target row
        path_row = tk.Frame(controls, bg=SURFACE)
        path_row.pack(fill="x", pady=(0, 8))
        tk.Label(
            path_row,
            text="TARGET",
            bg=SURFACE,
            fg=DIM,
            font=("Helvetica", 9, "bold"),
            width=8,
            anchor="w",
        ).pack(side="left")
        ttk.Entry(path_row, textvariable=self.target_var).pack(
            side="left", fill="x", expand=True, padx=(0, 8)
        )
        self._make_button(path_row, "Folder…", self._choose_folder).pack(side="left", padx=(0, 6))
        self._make_button(path_row, "File…", self._choose_file).pack(side="left", padx=(0, 8))
        self._make_button(
            path_row,
            "Scan Files",
            self._scan,
            bg=CYAN,
            fg="#041016",
            hover_bg="#67e8f9",
            border=CYAN,
            padx=16,
        ).pack(side="left")

        # Recent folders row
        recent_row = tk.Frame(controls, bg=SURFACE)
        recent_row.pack(fill="x", pady=(0, 10))
        tk.Label(
            recent_row,
            text="RECENT",
            bg=SURFACE,
            fg=DIM,
            font=("Helvetica", 9, "bold"),
            width=8,
            anchor="w",
        ).pack(side="left")
        self.recent_combo = ttk.Combobox(
            recent_row,
            textvariable=self.recent_var,
            values=self._recent_paths,
            state="readonly",
        )
        self.recent_combo.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.recent_combo.bind("<<ComboboxSelected>>", self._on_recent_selected)
        self._make_help_badge(recent_row, "recent").pack(side="left", padx=(0, 8))
        self._make_button(
            recent_row,
            "Clear",
            self._clear_recent,
            padx=10,
            pady=4,
            font=("Helvetica", 9, "bold"),
        ).pack(side="left")

        # Options row 1: Model preset + Budget + Ratio
        opts_row1 = tk.Frame(controls, bg=SURFACE)
        opts_row1.pack(fill="x", pady=(0, 8))

        tk.Label(opts_row1, text="Model", bg=SURFACE, fg=TEXT, font=("Helvetica", 10, "bold")).pack(
            side="left"
        )
        self._make_help_badge(opts_row1, "model").pack(side="left", padx=(4, 6))
        model_combo = ttk.Combobox(
            opts_row1,
            textvariable=self.model_var,
            values=tuple(MODEL_PRESETS.keys()),
            state="readonly",
            width=19,
        )
        model_combo.pack(side="left", padx=(0, 16))
        model_combo.bind("<<ComboboxSelected>>", self._on_model_selected)

        tk.Label(opts_row1, text="Budget", bg=SURFACE, fg=TEXT, font=("Helvetica", 10, "bold")).pack(
            side="left"
        )
        self._make_help_badge(opts_row1, "budget").pack(side="left", padx=(4, 6))
        ttk.Entry(opts_row1, textvariable=self.budget_var, width=10).pack(side="left", padx=(0, 16))

        tk.Label(
            opts_row1, text="Ratio (chars/tok)", bg=SURFACE, fg=TEXT, font=("Helvetica", 10, "bold")
        ).pack(side="left")
        self._make_help_badge(opts_row1, "ratio").pack(side="left", padx=(4, 6))
        ttk.Entry(opts_row1, textvariable=self.ratio_var, width=7).pack(side="left")

        # Options row 2: Ext + Extra ignore
        opts_row2 = tk.Frame(controls, bg=SURFACE)
        opts_row2.pack(fill="x")

        tk.Label(opts_row2, text="Ext", bg=SURFACE, fg=TEXT, font=("Helvetica", 10, "bold")).pack(
            side="left"
        )
        self._make_help_badge(opts_row2, "ext").pack(side="left", padx=(4, 6))
        ttk.Entry(opts_row2, textvariable=self.ext_var, width=22).pack(side="left", padx=(0, 16))

        tk.Label(
            opts_row2, text="Extra ignore", bg=SURFACE, fg=TEXT, font=("Helvetica", 10, "bold")
        ).pack(side="left")
        self._make_help_badge(opts_row2, "ignore").pack(side="left", padx=(4, 6))
        ttk.Entry(opts_row2, textvariable=self.ignore_var).pack(side="left", fill="x", expand=True)

        # KPI strip
        kpi_row = tk.Frame(container, bg=BG)
        kpi_row.pack(fill="x", pady=(0, 10))
        self._build_kpi(kpi_row, "FILES", self.kpi_files_var, CYAN)
        self._build_kpi(kpi_row, "EST. TOKENS", self.kpi_tokens_var, PURPLE)
        self._kpi_pct_lbl = self._build_kpi(kpi_row, "BUDGET USED", self.kpi_pct_var, TEXT)
        self._kpi_status_lbl = self._build_kpi(kpi_row, "STATUS", self.kpi_status_var, CYAN, last=True)

        # Progress bar card
        bar_card = self._make_card(container, pad=10)
        bar_card.pack(fill="x", pady=(0, 10))
        bar_inner = bar_card._inner  # type: ignore[attr-defined]
        tk.Label(
            bar_inner,
            textvariable=self.summary_var,
            bg=SURFACE,
            fg=DIM,
            font=("Helvetica", 10),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))
        self.progress = ttk.Progressbar(
            bar_inner,
            orient="horizontal",
            mode="determinate",
            maximum=100.0,
            style="Fit.Horizontal.TProgressbar",
        )
        self.progress.pack(fill="x")

        # Full-width file table
        table_card = self._make_card(container, pad=10)
        table_card.pack(fill="both", expand=True)
        table_inner = table_card._inner  # type: ignore[attr-defined]
        tk.Label(
            table_inner,
            text="FILES  (largest first)",
            bg=SURFACE,
            fg=CYAN,
            font=("Helvetica", 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        columns = ("file", "lines", "words", "chars", "tokens", "pct", "status")
        self.tree = ttk.Treeview(table_inner, columns=columns, show="headings")
        headings = {
            "file": ("FILE", 360, "w"),
            "lines": ("LINES", 80, "e"),
            "words": ("WORDS", 85, "e"),
            "chars": ("CHARS", 95, "e"),
            "tokens": ("~TOKENS", 95, "e"),
            "pct": ("%BUDG", 80, "e"),
            "status": ("STATUS", 85, "center"),
        }
        for col, (label, width, anchor) in headings.items():
            self.tree.heading(col, text=label)
            self.tree.column(col, width=width, anchor=anchor)

        self.tree.tag_configure("FIT", foreground=GREEN)
        self.tree.tag_configure("TIGHT", foreground=AMBER)
        self.tree.tag_configure("OVER", foreground=RED)

        yscroll = ttk.Scrollbar(table_inner, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=yscroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")

        # Footer
        footer = tk.Frame(container, bg=BG)
        footer.pack(fill="x", pady=(10, 0))
        tk.Label(
            footer,
            text="Note: Character-ratio estimate only; not a substitute for model-specific tokenizers.",
            bg=BG,
            fg=DIM,
            font=("Helvetica", 9),
        ).pack(side="left")
        self._make_button(footer, "About", self._show_about, padx=10, pady=3).pack(side="right")
        self._make_button(
            footer,
            "Export JSON…",
            self._export_json,
            padx=10,
            pady=3,
            fg=CYAN,
            border=CYAN_DARK,
        ).pack(side="right", padx=(0, 8))
        self._make_button(
            footer,
            "Compress using AI…",
            self._open_ai_picker,
            bg=SURFACE_ALT,
            fg=PURPLE,
            border=PURPLE,
            padx=12,
            pady=3,
        ).pack(side="right", padx=(0, 8))

    def _build_kpi(
        self,
        parent: tk.Misc,
        label: str,
        var: tk.StringVar,
        color: str,
        *,
        last: bool = False,
    ) -> tk.Label:
        card = self._make_card(parent, pad=10)
        card.pack(side="left", fill="x", expand=True, padx=(0, 0 if last else 8))
        inner = card._inner  # type: ignore[attr-defined]
        tk.Label(
            inner,
            text=label,
            bg=SURFACE,
            fg=DIM,
            font=("Helvetica", 9, "bold"),
            anchor="w",
        ).pack(fill="x")
        val_lbl = tk.Label(
            inner,
            textvariable=var,
            bg=SURFACE,
            fg=color,
            font=("Helvetica", 16, "bold"),
            anchor="w",
        )
        val_lbl.pack(fill="x", pady=(2, 0))
        return val_lbl

    def _on_model_selected(self, _event: object = None) -> None:
        preset = self.model_var.get()
        if preset in MODEL_PRESETS:
            self.budget_var.set(str(MODEL_PRESETS[preset]))
            if self._current_report is not None:
                self._scan()

    def _on_recent_selected(self, _event: object = None) -> None:
        chosen = self.recent_var.get().strip()
        if not chosen:
            return
        self.target_var.set(chosen)
        self._scan()

    def _clear_recent(self) -> None:
        clear_recent_paths()
        self._recent_paths = []
        self.recent_combo["values"] = []
        self.recent_var.set("")

    def _choose_folder(self) -> None:
        path = filedialog.askdirectory(title="Select Folder to Scan")
        if path:
            self.target_var.set(path)
            self._scan()

    def _choose_file(self) -> None:
        path = filedialog.askopenfilename(title="Select File to Scan")
        if path:
            self.target_var.set(path)
            self._scan()

    def _parse_params(self) -> tuple[Path, int, float, frozenset[str] | None, frozenset[str]]:
        raw_target = self.target_var.get().strip()
        if not raw_target:
            raise ValueError("Please select a file or folder first.")
        target = Path(raw_target)
        if not target.exists():
            raise FileNotFoundError(f"Path not found: {raw_target}")

        budget = int(self.budget_var.get().strip())
        if budget <= 0:
            raise ValueError("Budget must be a positive integer.")

        ratio = float(self.ratio_var.get().strip())
        if ratio <= 0:
            raise ValueError("Ratio must be a positive number.")

        raw_ext = self.ext_var.get().strip()
        extensions = normalize_extensions([raw_ext]) if raw_ext else None

        raw_ignore = self.ignore_var.get().strip()
        ignores = normalize_ignores([raw_ignore] if raw_ignore else None)
        return target, budget, ratio, extensions, ignores

    def _scan(self) -> None:
        try:
            target, budget, ratio, extensions, ignores = self._parse_params()
            report = analyze_path(
                target,
                budget=budget,
                ratio=ratio,
                extensions=extensions,
                ignore_names=ignores,
            )
        except Exception as exc:
            messagebox.showerror("Scan Error", str(exc))
            return

        self._current_report = report
        self._recent_paths = record_recent_path(str(target))
        self.recent_combo["values"] = self._recent_paths
        self.recent_var.set(str(target.resolve()))

        for row in self.tree.get_children():
            self.tree.delete(row)

        for entry in report.files:
            self.tree.insert(
                "",
                "end",
                values=(
                    entry.path,
                    f"{entry.lines:,}",
                    f"{entry.words:,}",
                    f"{entry.chars:,}",
                    f"{entry.tokens:,}",
                    f"{entry.budget_pct:.1f}%",
                    entry.status,
                ),
                tags=(entry.status,),
            )

        delta = report.budget - report.total_tokens
        delta_text = (
            f"{delta:,} tokens remaining" if delta >= 0 else f"{abs(delta):,} tokens over budget"
        )
        self.kpi_files_var.set(f"{report.total_files:,}")
        self.kpi_tokens_var.set(f"~{report.total_tokens:,}")
        self.kpi_pct_var.set(f"{report.budget_pct:.1f}%")
        self.kpi_status_var.set(report.status)
        self.summary_var.set(
            f"Scanned {report.total_files} file(s) (skipped {report.skipped_files})  •  "
            f"Budget: {report.budget:,} tokens  •  {delta_text}"
        )

        if report.status == "OVER":
            status_color = RED
            self.progress.configure(style="Over.Horizontal.TProgressbar")
        elif report.status == "TIGHT":
            status_color = AMBER
            self.progress.configure(style="Tight.Horizontal.TProgressbar")
        else:
            status_color = GREEN
            self.progress.configure(style="Fit.Horizontal.TProgressbar")

        self._kpi_status_lbl.configure(fg=status_color)
        self._kpi_pct_lbl.configure(fg=status_color)
        self.progress["value"] = min(100.0, report.budget_pct)

    def _export_json(self) -> None:
        if self._current_report is None:
            messagebox.showinfo("ctx-budget", "Scan a file or folder first.")
            return
        destination = filedialog.asksaveasfilename(
            title="Export JSON Report",
            defaultextension=".json",
            initialfile="ctx_budget_report.json",
            filetypes=[("JSON Files", "*.json"), ("All Files", "*.*")],
        )
        if not destination:
            return
        Path(destination).write_text(
            json.dumps(self._current_report.to_dict(), indent=2),
            encoding="utf-8",
        )
        messagebox.showinfo("Exported", f"Saved report to:\n{destination}")

    def _open_ai_picker(self) -> None:
        if self._current_report is None or not self._current_report.files:
            messagebox.showinfo("ctx-budget", "Scan a file or folder first.")
            return

        report = self._current_report
        root_path = Path(report.target)
        valid_map = {entry.path: entry for entry in report.files}

        # Unified AI list: (display_label, api_provider_or_None, web_url)
        ai_options: dict[str, tuple[str | None, str]] = {
            "Gemini": ("Gemini", AI_WEB_URLS["Gemini"]),
            "OpenAI / ChatGPT": ("OpenAI", AI_WEB_URLS["ChatGPT"]),
            "Anthropic / Claude": ("Anthropic", AI_WEB_URLS["Claude"]),
            "Perplexity": (None, AI_WEB_URLS["Perplexity"]),
            "Copilot": (None, AI_WEB_URLS["Copilot"]),
            "Other": (None, ""),
        }

        win = tk.Toplevel(self.root)
        win.title("Compress using AI")
        win.geometry("620x480")
        win.minsize(520, 420)
        win.configure(bg=BG)
        win.transient(self.root)

        tk.Frame(win, bg=PURPLE, height=3).pack(fill="x")
        wrap = tk.Frame(win, bg=BG, padx=16, pady=12)
        wrap.pack(fill="both", expand=True)

        tk.Label(
            wrap,
            text="COMPRESS USING AI",
            bg=BG,
            fg=PURPLE,
            font=("Helvetica", 14, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            wrap,
            text=(
                "Privacy: Only file paths, token counts, and the first 3 lines of each file "
                "(max 200 files) are sent. Keys stay in memory only."
            ),
            bg=BG,
            fg=DIM,
            font=("Helvetica", 9),
            justify="left",
            wraplength=580,
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        form_card = self._make_card(wrap, border=PURPLE, pad=10)
        form_card.pack(fill="x", pady=(0, 10))
        form = form_card._inner  # type: ignore[attr-defined]

        ai_var = tk.StringVar(value="Gemini")
        model_var = tk.StringVar(value=PROVIDERS["Gemini"])
        key_var = tk.StringVar(value="")
        status_var = tk.StringVar(
            value="Paste an API key to auto-pick files, or click Copy Prompt to use any AI website."
        )
        selected_paths: list[str] = []

        row1 = tk.Frame(form, bg=SURFACE)
        row1.pack(fill="x", pady=(0, 8))
        tk.Label(
            row1, text="AI", bg=SURFACE, fg=TEXT, font=("Helvetica", 10, "bold"), width=8, anchor="w"
        ).pack(side="left")
        ai_combo = ttk.Combobox(
            row1,
            textvariable=ai_var,
            values=tuple(ai_options.keys()),
            state="readonly",
            width=20,
        )
        ai_combo.pack(side="left", padx=(0, 12))
        tk.Label(row1, text="Model", bg=SURFACE, fg=TEXT, font=("Helvetica", 10, "bold")).pack(
            side="left", padx=(0, 6)
        )
        model_entry = ttk.Entry(row1, textvariable=model_var)
        model_entry.pack(side="left", fill="x", expand=True)

        row2 = tk.Frame(form, bg=SURFACE)
        row2.pack(fill="x")
        tk.Label(
            row2, text="API Key", bg=SURFACE, fg=TEXT, font=("Helvetica", 10, "bold"), width=8, anchor="w"
        ).pack(side="left")
        key_entry = ttk.Entry(row2, textvariable=key_var, show="*")
        key_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))

        def _open_selected() -> None:
            choice = ai_var.get()
            provider, web_url = ai_options.get(choice, (None, ""))
            if choice == "Other":
                entered = simpledialog.askstring(
                    "Open AI Website",
                    "Enter the URL of your AI website:",
                    initialvalue="https://",
                    parent=win,
                )
                if not entered:
                    return
                url = entered.strip()
                if not url.startswith(("http://", "https://")):
                    url = f"https://{url}"
                webbrowser.open(url)
                status_var.set(f"Opened {url} in your browser.")
                return
            if provider is not None and not key_var.get().strip():
                # Open the developer API key page when no key is pasted yet.
                url = API_KEY_URLS.get(provider, web_url)
            else:
                url = web_url
            if url:
                webbrowser.open(url)
                status_var.set(f"Opened {url} in your browser.")

        open_btn = self._make_button(
            row2,
            "Get Key ↗",
            _open_selected,
            fg=CYAN,
            border=CYAN_DARK,
            padx=12,
            pady=4,
            font=("Helvetica", 9, "bold"),
        )
        open_btn.pack(side="left")

        def _on_ai_changed(_e: object = None) -> None:
            provider, _ = ai_options.get(ai_var.get(), (None, ""))
            if provider is not None:
                model_var.set(PROVIDERS.get(provider, ""))
                model_entry.configure(state="normal")
                key_entry.configure(state="normal")
                open_btn.configure(text="Get Key ↗", fg=CYAN)
                status_var.set(f"Paste your {provider} API key, or click Copy Prompt to use the website.")
            else:
                model_var.set("Web browser only")
                model_entry.configure(state="disabled")
                key_entry.configure(state="disabled")
                open_btn.configure(text="Open Site ↗", fg=GREEN)
                status_var.set("Click Copy Prompt, then Open Site ↗ to paste into your AI chat.")

        ai_combo.bind("<<ComboboxSelected>>", _on_ai_changed)

        action_row = tk.Frame(wrap, bg=BG)
        action_row.pack(fill="x", pady=(0, 8))

        result_box = tk.Text(
            wrap,
            bg=INPUT_BG,
            fg=TEXT,
            insertbackground=CYAN,
            relief="flat",
            highlightbackground=CARD_BORDER,
            highlightthickness=1,
            font=("Courier", 9),
            wrap="word",
            padx=8,
            pady=8,
        )
        result_box.pack(fill="both", expand=True, pady=(0, 8))

        def _set_result(text: str) -> None:
            result_box.configure(state="normal")
            result_box.delete("1.0", "end")
            result_box.insert("1.0", text)
            result_box.configure(state="disabled")

        _set_result("Recommended files will appear here.")

        tk.Label(wrap, textvariable=status_var, bg=BG, fg=DIM, font=("Helvetica", 9), anchor="w").pack(
            fill="x"
        )

        def _copy_prompt() -> None:
            manifest = build_file_manifest(report.files, root=root_path, preview_lines=3, max_files=200)
            prompt = build_picker_prompt("", report.budget, manifest)
            self.root.clipboard_clear()
            self.root.clipboard_append(prompt)
            self.root.update()
            status_var.set("Copied prompt to clipboard. Paste it into your AI chat in the browser.")

        def _run_picker() -> None:
            provider, _ = ai_options.get(ai_var.get(), (None, ""))
            if provider is None:
                _copy_prompt()
                _open_selected()
                return

            api_key = key_var.get().strip()
            model = model_var.get().strip()
            if not api_key:
                messagebox.showerror(
                    "Missing API Key",
                    "Paste an API key, or click Copy Prompt to use the AI website.",
                    parent=win,
                )
                return

            manifest = build_file_manifest(report.files, root=root_path, preview_lines=3, max_files=200)
            prompt = build_picker_prompt("", report.budget, manifest)
            status_var.set(f"Contacting {provider} ({model})…")
            _set_result("Working in the background…")

            def _worker() -> None:
                try:
                    raw = call_provider(provider, api_key, model, prompt)
                    picked, reason = parse_picker_response(raw, valid_map.keys())
                except Exception as exc:
                    err_msg = str(exc)

                    def _on_err() -> None:
                        if win.winfo_exists():
                            status_var.set("Request failed.")
                            _set_result(f"Error: {err_msg}")

                    self.root.after(0, _on_err)
                    return

                def _on_ok() -> None:
                    if not win.winfo_exists():
                        return
                    selected_paths.clear()
                    selected_paths.extend(picked)
                    total_tok = sum(valid_map[p].tokens for p in picked)
                    lines = [
                        f"Selected {len(picked)} file(s) (~{total_tok:,} / {report.budget:,} tokens)",
                        "",
                    ]
                    for p in picked:
                        lines.append(f"  + {p} (~{valid_map[p].tokens:,} tokens)")
                    if reason:
                        lines.extend(["", f"Reason: {reason}"])
                    if not picked:
                        lines.append("  (no matching files returned)")
                    _set_result("\n".join(lines))
                    status_var.set("Done. Click Copy Selected Bundle to paste into your main chat.")

                self.root.after(0, _on_ok)

            threading.Thread(target=_worker, daemon=True).start()

        def _copy_selected() -> None:
            if not selected_paths:
                messagebox.showinfo("ctx-budget", "Run Pick Relevant Files first.", parent=win)
                return
            entries: list[tuple[str, str]] = []
            for rel in selected_paths:
                file_path = root_path if root_path.is_file() else root_path / rel
                try:
                    content = file_path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                entries.append((rel, content))
            bundle = format_bundle(entries)
            self.root.clipboard_clear()
            self.root.clipboard_append(bundle)
            self.root.update()
            status_var.set(f"Copied {len(entries)} file(s) to clipboard.")

        self._make_button(
            action_row,
            "Pick Relevant Files",
            _run_picker,
            bg=PURPLE,
            fg="#090614",
            hover_bg="#c4b5fd",
            border=PURPLE,
            padx=14,
            pady=6,
        ).pack(side="left", padx=(0, 8))
        self._make_button(
            action_row,
            "Copy Prompt",
            _copy_prompt,
            fg=CYAN,
            border=CYAN_DARK,
            padx=12,
            pady=6,
        ).pack(side="left", padx=(0, 8))
        self._make_button(
            action_row,
            "Copy Selected Bundle",
            _copy_selected,
            fg=GREEN,
            border=GREEN,
            padx=12,
            pady=6,
        ).pack(side="left")
        self._make_button(
            action_row,
            "Close",
            win.destroy,
            padx=12,
            pady=6,
        ).pack(side="right")

    def _show_about(self) -> None:
        messagebox.showinfo(
            "About ctx-budget",
            f"ctx-budget v{__version__}\n\n"
            f"{CREDIT_LINE}\n\n"
            "Cross-platform context-window token estimator "
            "for macOS, Windows, and Linux.\n\n"
            "Zero external dependencies (Python standard library only).",
        )


def launch_gui() -> int:
    """Launch the ctx-budget desktop application."""
    root = tk.Tk()
    CtxBudgetApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(launch_gui())
