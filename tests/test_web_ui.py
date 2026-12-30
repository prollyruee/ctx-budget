"""Unit tests for ctx-budget local Web UI helpers and API endpoints."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from ctx_budget.estimator import analyze_path  # noqa: E402
from ctx_budget.web_ui import (  # noqa: E402
    INDEX_HTML,
    _Handler,
    compute_extension_breakdown,
    resolve_safe_child,
)


def _dispatch(method: str, path: str, body: dict[str, object] | None = None) -> tuple[int, str]:
    """Invoke ``_Handler`` in memory without opening a network socket."""
    raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
    request_lines = [
        f"{method} {path} HTTP/1.1",
        "Host: 127.0.0.1",
    ]
    if body is not None:
        request_lines.append("Content-Type: application/json")
        request_lines.append(f"Content-Length: {len(raw_body)}")
    raw_request = ("\r\n".join(request_lines) + "\r\n\r\n").encode("utf-8") + raw_body

    class _FakeSocket:
        def __init__(self, payload: bytes) -> None:
            self._rfile = io.BytesIO(payload)
            self._wfile = io.BytesIO()

        def makefile(self, mode: str, buffering: int = -1) -> io.BytesIO:  # noqa: ARG002
            return self._rfile if "r" in mode else self._wfile

        def sendall(self, data: bytes) -> None:
            self._wfile.write(data)

    sock = _FakeSocket(raw_request)
    _Handler(sock, ("127.0.0.1", 0), None)  # type: ignore[arg-type]
    raw_response = sock._wfile.getvalue().decode("utf-8")
    head, _, resp_body = raw_response.partition("\r\n\r\n")
    status_code = int(head.split()[1])
    return status_code, resp_body


class TestWebUIHelpers(unittest.TestCase):
    def test_index_html_exists(self) -> None:
        self.assertTrue(INDEX_HTML.is_file())
        content = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn("CTX-BUDGET", content)
        self.assertIn("Compress using AI", content)

    def test_compute_extension_breakdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("x" * 120, encoding="utf-8")  # 30 tok
            (root / "b.md").write_text("y" * 40, encoding="utf-8")  # 10 tok
            report = analyze_path(root, budget=1000, ratio=4.0)
            bd = compute_extension_breakdown(report)
            self.assertEqual(bd[0]["ext"], ".py")
            self.assertEqual(bd[0]["pct"], 75.0)
            self.assertEqual(bd[1]["ext"], ".md")
            self.assertEqual(bd[1]["pct"], 25.0)

    def test_resolve_safe_child_blocks_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            safe = root / "ok.py"
            safe.write_text("pass\n", encoding="utf-8")
            self.assertEqual(resolve_safe_child(root, "ok.py"), safe.resolve())
            with self.assertRaises(PermissionError):
                resolve_safe_child(root, "../etc/passwd")


class TestWebUIServer(unittest.TestCase):
    def test_state_scan_preview_bundle_and_prompt(self) -> None:
        status, html = _dispatch("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("ctx-budget", html.lower())

        status, raw_state = _dispatch("GET", "/api/state")
        self.assertEqual(status, 200)
        state = json.loads(raw_state)
        self.assertEqual(state["credit"], "Made by Sathindu Chathumina")
        self.assertIn("Gemini", state["ai_options"])
        self.assertIn("Other", state["ai_options"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "main.py").write_text("print('hi')\n", encoding="utf-8")
            status, raw_scan = _dispatch("POST", "/api/scan", {"path": str(root), "budget": 4096})
            scan = json.loads(raw_scan)
            self.assertEqual(status, 200)
            self.assertEqual(scan["report"]["summary"]["files"], 1)
            self.assertEqual(scan["breakdown"][0]["ext"], ".py")

            status, raw_prev = _dispatch(
                "POST", "/api/preview", {"target": str(root), "path": "main.py"}
            )
            prev = json.loads(raw_prev)
            self.assertEqual(status, 200)
            self.assertIn("print('hi')", prev["content"])

            status, raw_bad = _dispatch(
                "POST", "/api/preview", {"target": str(root), "path": "../secret"}
            )
            bad = json.loads(raw_bad)
            self.assertEqual(status, 400)
            self.assertIn("blocked", str(bad["error"]).lower())

            status, raw_bundle = _dispatch(
                "POST", "/api/bundle", {"target": str(root), "paths": ["main.py"]}
            )
            bundle = json.loads(raw_bundle)
            self.assertEqual(status, 200)
            self.assertEqual(bundle["count"], 1)
            self.assertIn("=== FILE: main.py ===", str(bundle["bundle"]))

            status, raw_prompt = _dispatch(
                "POST", "/api/ai/prompt", {"path": str(root), "budget": 4096}
            )
            prompt = json.loads(raw_prompt)
            self.assertEqual(status, 200)
            self.assertIn("main.py", str(prompt["prompt"]))


if __name__ == "__main__":
    unittest.main()
