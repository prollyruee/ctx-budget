"""Zero-dependency local Web UI server for ctx-budget (macOS, Windows, Linux).

Serves ``src/ctx_budget/web/index.html`` on ``127.0.0.1`` using Python's
standard library ``http.server`` and opens it in the default browser.

Made by Sathindu Chathumina.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import webbrowser
from collections import defaultdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Sequence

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
    BudgetReport,
    DEFAULT_BUDGET,
    DEFAULT_RATIO,
    analyze_path,
    normalize_extensions,
    normalize_ignores,
)
from .gui import (
    CREDIT_LINE,
    MODEL_PRESETS,
    clear_recent_paths,
    load_recent_paths,
    record_recent_path,
)

INDEX_HTML = Path(__file__).resolve().parent / "web" / "index.html"


def compute_extension_breakdown(
    report: BudgetReport,
    *,
    max_groups: int = 6,
) -> list[dict[str, object]]:
    """Aggregate token share by lowercase file extension."""
    if report.total_tokens <= 0:
        return []
    totals: dict[str, int] = defaultdict(int)
    for entry in report.files:
        ext = Path(entry.path).suffix.lower() or "(no ext)"
        totals[ext] += entry.tokens

    ordered = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
    top = ordered[:max_groups]
    rest = sum(tokens for _, tokens in ordered[max_groups:])
    if rest > 0:
        top.append(("other", rest))

    return [
        {
            "ext": ext,
            "tokens": tokens,
            "pct": round((tokens / report.total_tokens) * 100.0, 2),
        }
        for ext, tokens in top
    ]


def resolve_safe_child(target: str | Path, rel_path: str) -> Path:
    """Resolve ``rel_path`` inside ``target`` while blocking path traversal."""
    root = Path(target).resolve()
    if root.is_file():
        if Path(rel_path).name != root.name:
            raise PermissionError("Requested file does not match scanned target.")
        return root
    candidate = (root / rel_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise PermissionError("Access outside the scanned directory is blocked.") from exc
    return candidate


def _ai_options_payload() -> dict[str, dict[str, str | None]]:
    return {
        "Gemini": {
            "provider": "Gemini",
            "default_model": PROVIDERS["Gemini"],
            "key_url": API_KEY_URLS["Gemini"],
            "web_url": AI_WEB_URLS["Gemini"],
        },
        "OpenAI / ChatGPT": {
            "provider": "OpenAI",
            "default_model": PROVIDERS["OpenAI"],
            "key_url": API_KEY_URLS["OpenAI"],
            "web_url": AI_WEB_URLS["ChatGPT"],
        },
        "Anthropic / Claude": {
            "provider": "Anthropic",
            "default_model": PROVIDERS["Anthropic"],
            "key_url": API_KEY_URLS["Anthropic"],
            "web_url": AI_WEB_URLS["Claude"],
        },
        "Perplexity": {
            "provider": None,
            "default_model": "",
            "key_url": "",
            "web_url": AI_WEB_URLS["Perplexity"],
        },
        "Copilot": {
            "provider": None,
            "default_model": "",
            "key_url": "",
            "web_url": AI_WEB_URLS["Copilot"],
        },
        "Other": {
            "provider": None,
            "default_model": "",
            "key_url": "",
            "web_url": "",
        },
    }


def _pick_folder_native() -> str:
    """Open a native folder picker dialog if supported on the current platform."""
    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                [
                    "osascript",
                    "-e",
                    'POSIX path of (choose folder with prompt "Select Folder to Scan")',
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode == 0:
                return proc.stdout.strip()
            return ""
        except OSError:
            pass
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        chosen = filedialog.askdirectory(title="Select Folder to Scan")
        root.destroy()
        return chosen or ""
    except Exception:
        return ""


def _parse_scan_args(payload: dict[str, Any]) -> tuple[str, int, float, frozenset[str] | None, frozenset[str]]:
    target = str(payload.get("path") or payload.get("target") or "").strip()
    if not target:
        raise ValueError("Path is required.")
    budget = int(payload.get("budget", DEFAULT_BUDGET))
    if budget <= 0:
        raise ValueError("Budget must be a positive integer.")
    ratio = float(payload.get("ratio", DEFAULT_RATIO))
    if ratio <= 0:
        raise ValueError("Ratio must be a positive number.")
    raw_ext = str(payload.get("ext", "")).strip()
    extensions = normalize_extensions([raw_ext]) if raw_ext else None
    raw_ignore = str(payload.get("ignore", "")).strip()
    ignores = normalize_ignores([raw_ignore] if raw_ignore else None)
    return target, budget, ratio, extensions, ignores


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        # Keep console output quiet and clean.
        return

    def _send_json(self, data: dict[str, object], status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("Request body must be a JSON object.")
        return parsed

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/" or self.path.startswith("/?"):
            html = INDEX_HTML.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if self.path == "/api/state":
            self._send_json(
                {
                    "version": __version__,
                    "credit": CREDIT_LINE,
                    "model_presets": MODEL_PRESETS,
                    "ai_options": _ai_options_payload(),
                    "recent": load_recent_paths(),
                }
            )
            return

        self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        try:
            payload = self._read_json()

            if self.path == "/api/scan":
                target, budget, ratio, extensions, ignores = _parse_scan_args(payload)
                report = analyze_path(
                    target,
                    budget=budget,
                    ratio=ratio,
                    extensions=extensions,
                    ignore_names=ignores,
                )
                recent = record_recent_path(target)
                self._send_json(
                    {
                        "report": report.to_dict(),
                        "breakdown": compute_extension_breakdown(report),
                        "recent": recent,
                    }
                )
                return

            if self.path == "/api/pick-folder":
                self._send_json({"path": _pick_folder_native()})
                return

            if self.path == "/api/recent/clear":
                clear_recent_paths()
                self._send_json({"recent": []})
                return

            if self.path == "/api/preview":
                target = str(payload.get("target", "")).strip()
                rel_path = str(payload.get("path", "")).strip()
                file_path = resolve_safe_child(target, rel_path)
                content = file_path.read_text(encoding="utf-8", errors="replace")
                self._send_json({"path": rel_path, "content": content})
                return

            if self.path == "/api/bundle":
                target = str(payload.get("target", "")).strip()
                paths = payload.get("paths", [])
                if not isinstance(paths, list):
                    raise ValueError("paths must be a list.")
                entries: list[tuple[str, str]] = []
                for rel in paths:
                    rel_str = str(rel).strip()
                    if not rel_str:
                        continue
                    file_path = resolve_safe_child(target, rel_str)
                    if not file_path.is_file():
                        continue
                    content = file_path.read_text(encoding="utf-8", errors="replace")
                    entries.append((rel_str, content))
                self._send_json(
                    {"count": len(entries), "bundle": format_bundle(entries)}
                )
                return

            if self.path == "/api/ai/prompt":
                target, budget, ratio, extensions, ignores = _parse_scan_args(payload)
                report = analyze_path(
                    target,
                    budget=budget,
                    ratio=ratio,
                    extensions=extensions,
                    ignore_names=ignores,
                )
                manifest = build_file_manifest(
                    report.files,
                    root=Path(report.target),
                    preview_lines=3,
                    max_files=200,
                )
                prompt = build_picker_prompt("", budget, manifest)
                self._send_json({"prompt": prompt})
                return

            if self.path == "/api/ai/pick":
                provider = str(payload.get("provider", "")).strip()
                api_key = str(payload.get("api_key", "")).strip()
                model = str(payload.get("model", "")).strip()
                target, budget, ratio, extensions, ignores = _parse_scan_args(payload)
                report = analyze_path(
                    target,
                    budget=budget,
                    ratio=ratio,
                    extensions=extensions,
                    ignore_names=ignores,
                )
                manifest = build_file_manifest(
                    report.files,
                    root=Path(report.target),
                    preview_lines=3,
                    max_files=200,
                )
                prompt = build_picker_prompt("", budget, manifest)
                raw = call_provider(provider, api_key, model, prompt)
                valid_map = {entry.path: entry for entry in report.files}
                selected, reason = parse_picker_response(raw, valid_map.keys())
                total_tokens = sum(valid_map[p].tokens for p in selected)
                self._send_json(
                    {
                        "selected": selected,
                        "tokens": total_tokens,
                        "reason": reason,
                    }
                )
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
        except (PermissionError, FileNotFoundError) as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except (ValueError, RuntimeError, OSError) as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)


def launch_web_ui(*, host: str = "127.0.0.1", port: int = 0, open_browser: bool = True) -> int:
    """Start the local Web UI server and open it in the default browser."""
    server = ThreadingHTTPServer((host, port), _Handler)
    bound_host, bound_port = server.server_address
    url = f"http://{bound_host}:{bound_port}/"
    print(f"ctx-budget Web UI running at {url}")
    print(f"{CREDIT_LINE} — press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.25, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping ctx-budget Web UI.")
    finally:
        server.server_close()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    del argv
    return launch_web_ui()


if __name__ == "__main__":
    raise SystemExit(main())
