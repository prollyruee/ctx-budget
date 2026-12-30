"""Unit tests for ctx-budget estimator and CLI."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from ctx_budget import (  # noqa: E402
    DEFAULT_IGNORE_DIRS,
    analyze_path,
    classify_status,
    estimate_tokens,
)
from ctx_budget.cli import Palette, format_report, main  # noqa: E402
from ctx_budget.estimator import normalize_extensions, normalize_ignores  # noqa: E402


class TestEstimatorHelpers(unittest.TestCase):
    def test_estimate_tokens(self) -> None:
        self.assertEqual(estimate_tokens(0, 4.0), 0)
        self.assertEqual(estimate_tokens(1, 4.0), 1)
        self.assertEqual(estimate_tokens(8, 4.0), 2)
        self.assertEqual(estimate_tokens(9, 4.0), 3)
        self.assertEqual(estimate_tokens(10, 2.5), 4)

    def test_estimate_tokens_invalid_ratio(self) -> None:
        with self.assertRaises(ValueError):
            estimate_tokens(100, 0)
        with self.assertRaises(ValueError):
            estimate_tokens(100, -1.5)

    def test_classify_status(self) -> None:
        self.assertEqual(classify_status(0.0), "FIT")
        self.assertEqual(classify_status(74.99), "FIT")
        self.assertEqual(classify_status(75.0), "TIGHT")
        self.assertEqual(classify_status(100.0), "TIGHT")
        self.assertEqual(classify_status(100.01), "OVER")

    def test_normalize_extensions(self) -> None:
        self.assertIsNone(normalize_extensions(None))
        self.assertEqual(
            normalize_extensions([".PY, md", "txt"]),
            frozenset({".py", ".md", ".txt"}),
        )

    def test_normalize_ignores(self) -> None:
        merged = normalize_ignores(["coverage, .cache"])
        self.assertTrue(DEFAULT_IGNORE_DIRS.issubset(merged))
        self.assertIn("coverage", merged)
        self.assertIn(".cache", merged)


class TestAnalyzePath(unittest.TestCase):
    def test_single_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "note.md"
            sample.write_text("hello world\nsecond line\n", encoding="utf-8")
            report = analyze_path(sample, budget=100, ratio=4.0)
            self.assertEqual(report.total_files, 1)
            self.assertEqual(report.skipped_files, 0)
            self.assertEqual(report.total_lines, 2)
            self.assertEqual(report.total_words, 4)
            self.assertEqual(report.total_chars, len("hello world\nsecond line\n"))
            self.assertEqual(report.total_tokens, 6)
            self.assertEqual(report.status, "FIT")

    def test_directory_ignores_and_skips_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("print('hi')\n" * 10, encoding="utf-8")
            (root / "b.txt").write_text("x" * 20, encoding="utf-8")
            (root / "c.bin").write_bytes(b"\x00\x01\x02\x03binary")
            (root / "bad.txt").write_bytes(b"\xff\xfe\xfd")
            ignored_dir = root / "node_modules"
            ignored_dir.mkdir()
            (ignored_dir / "pkg.js").write_text("a" * 500, encoding="utf-8")

            report = analyze_path(root, budget=1000, ratio=4.0)
            names = [f.path for f in report.files]
            self.assertEqual(names, ["a.py", "b.txt"])
            self.assertEqual(report.skipped_files, 2)

            py_only = analyze_path(
                root,
                budget=1000,
                ratio=4.0,
                extensions=frozenset({".py"}),
            )
            self.assertEqual([f.path for f in py_only.files], ["a.py"])

    def test_invalid_inputs(self) -> None:
        with self.assertRaises(FileNotFoundError):
            analyze_path("/definitely/does/not/exist/ctx-budget")
        with self.assertRaises(ValueError):
            analyze_path(".", budget=0)
        with self.assertRaises(ValueError):
            analyze_path(".", ratio=-2.0)


class TestCLI(unittest.TestCase):
    def test_exit_codes_and_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "big.txt").write_text("a" * 400, encoding="utf-8")  # ~100 tokens

            out = io.StringIO()
            with redirect_stdout(out):
                code = main([str(root), "--budget", "200", "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["summary"]["status"], "FIT")
            self.assertEqual(payload["summary"]["tokens"], 100)
            self.assertEqual(len(payload["files"]), 1)

            out_over = io.StringIO()
            with redirect_stdout(out_over):
                code_over = main([str(root), "--budget", "50", "--no-color"])
            self.assertEqual(code_over, 1)
            self.assertIn("OVER", out_over.getvalue())
            self.assertIn("estimate", out_over.getvalue().lower())

    def test_invalid_path_and_args_return_2(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err):
            code = main(["/no/such/path/for/ctx-budget"])
        self.assertEqual(code, 2)

        err_arg = io.StringIO()
        with redirect_stderr(err_arg):
            code_arg = main([".", "--budget", "-5"])
        self.assertEqual(code_arg, 2)

    def test_palette_status_colors_padded_labels(self) -> None:
        palette = Palette(enabled=True)
        self.assertIn("\033[91m", palette.status("OVER "))
        self.assertIn("\033[93m", palette.status("TIGHT"))
        self.assertIn("\033[92m", palette.status("FIT  "))

    def test_format_report_no_color_and_top(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "one.py").write_text("a" * 80, encoding="utf-8")
            (root / "two.py").write_text("b" * 40, encoding="utf-8")
            report = analyze_path(root, budget=100, ratio=4.0)
            text = format_report(report, top=1, palette=Palette(enabled=False))
            self.assertIn("one.py", text)
            self.assertNotIn("two.py", text)
            self.assertIn("1 more file(s) omitted", text)
            self.assertNotIn("\033[", text)


if __name__ == "__main__":
    unittest.main()
