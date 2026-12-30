"""Unit tests for ctx-budget compression modes, fallbacks, and auto-trim."""

from __future__ import annotations

import ast
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from ctx_budget.cli import Palette, run_interactive_menu  # noqa: E402
from ctx_budget.compressor import (  # noqa: E402
    SourceFile,
    compress_file,
    python_skeleton,
    smart_auto_trim,
    squash_whitespace,
    strip_comments_and_docstrings,
)


class TestSquashWhitespace(unittest.TestCase):
    def test_strips_trailing_and_collapses_blanks(self) -> None:
        raw = "\n\nalpha   \n   \n\n\nbeta\t\n\n"
        self.assertEqual(squash_whitespace(raw), "alpha\n\nbeta\n")

    def test_empty_or_whitespace_only(self) -> None:
        self.assertEqual(squash_whitespace("   \n\t\n"), "")


class TestStripCommentsAndDocstrings(unittest.TestCase):
    def test_python_preserves_hash_in_strings_and_urls(self) -> None:
        source = (
            '"""Module docstring."""\n'
            "# top comment\n"
            'URL = "https://example.com/path#anchor"  # inline comment\n'
            'COLOR = "#00ffcc"\n'
            "\n"
            "def greet(name: str) -> str:\n"
            '    """Return greeting."""\n'
            "    # build output\n"
            '    return f"hi # {name}"\n'
        )
        cleaned, fallback = strip_comments_and_docstrings(source, "sample.py")
        self.assertFalse(fallback)
        self.assertNotIn("Module docstring", cleaned)
        self.assertNotIn("Return greeting", cleaned)
        self.assertNotIn("top comment", cleaned)
        self.assertNotIn("inline comment", cleaned)
        self.assertNotIn("build output", cleaned)
        self.assertIn("https://example.com/path#anchor", cleaned)
        self.assertIn('"#00ffcc"', cleaned)
        self.assertIn('f"hi # {name}"', cleaned)
        ast.parse(cleaned)  # remains valid Python

    def test_docstring_only_function_stays_valid_python(self) -> None:
        source = 'def noop():\n    """Only a docstring."""\n'
        cleaned, fallback = strip_comments_and_docstrings(source, "noop.py")
        self.assertFalse(fallback)
        self.assertIn("pass", cleaned)
        ast.parse(cleaned)

    def test_fallback_for_non_python_and_syntax_error(self) -> None:
        js = "// keep me because non-python   \n\n\nconst x = 1;\n"
        js_out, js_fallback = strip_comments_and_docstrings(js, "app.js")
        self.assertTrue(js_fallback)
        self.assertIn("// keep me because non-python", js_out)

        broken_py = "def broken(:\n    # comment   \n\n\n    pass\n"
        py_out, py_fallback = strip_comments_and_docstrings(broken_py, "broken.py")
        self.assertTrue(py_fallback)
        self.assertIn("# comment", py_out)


class TestPythonSkeleton(unittest.TestCase):
    def test_emits_imports_signatures_types_and_stubs(self) -> None:
        source = (
            "from dataclasses import dataclass\n"
            "\n"
            "VERSION: str = '1.0'\n"
            "\n"
            "@dataclass\n"
            "class Item:\n"
            '    """Data item."""\n'
            "    name: str\n"
            "\n"
            "    def render(self, prefix: str = '') -> str:\n"
            "        x = prefix + self.name\n"
            "        return x.upper()\n"
            "\n"
            "def compute(a: int, b: int) -> int:\n"
            "    total = a + b\n"
            "    return total\n"
        )
        skeleton, fallback = python_skeleton(source, "mod.py")
        self.assertFalse(fallback)
        self.assertIn("from dataclasses import dataclass", skeleton)
        self.assertIn("VERSION: str = '1.0'", skeleton)
        self.assertIn("class Item:", skeleton)
        self.assertIn("def render(self, prefix: str='') -> str:", skeleton)
        self.assertIn("def compute(a: int, b: int) -> int:", skeleton)
        self.assertIn("...", skeleton)
        self.assertNotIn("total = a + b", skeleton)
        self.assertNotIn("x.upper()", skeleton)
        ast.parse(skeleton)

    def test_skeleton_fallback_for_non_python_and_syntax_error(self) -> None:
        md = "# Title   \n\n\nBody\n"
        md_out, md_fallback = python_skeleton(md, "README.md")
        self.assertTrue(md_fallback)
        self.assertEqual(md_out, "# Title\n\nBody\n")

        bad_py = "class Oops(:\n    pass   \n"
        bad_out, bad_fallback = python_skeleton(bad_py, "oops.py")
        self.assertTrue(bad_fallback)
        self.assertIn("class Oops(:", bad_out)


class TestSmartAutoTrim(unittest.TestCase):
    def test_ranks_code_before_docs_and_honors_pinned(self) -> None:
        files = [
            SourceFile("README.md", "d" * 200, 50),
            SourceFile("notes.txt", "t" * 200, 50),
            SourceFile("main.py", "p" * 240, 60),
            SourceFile("util.js", "j" * 240, 60),
        ]
        result = smart_auto_trim(files, budget=100, pinned=["README.md"])
        included_paths = [f.path for f in result.included]
        skipped_paths = [f.path for f in result.skipped]
        self.assertEqual(included_paths, ["README.md", "notes.txt"])
        self.assertEqual(result.after_tokens, 100)
        self.assertEqual(set(skipped_paths), {"main.py", "util.js"})

        result_no_pin = smart_auto_trim(files, budget=120)
        self.assertEqual(
            [f.path for f in result_no_pin.included],
            ["main.py", "util.js"],
        )
        self.assertEqual(
            {f.path for f in result_no_pin.skipped},
            {"README.md", "notes.txt"},
        )


class TestMenuIntegration(unittest.TestCase):
    def test_menu_quit_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "bundle.txt"
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = run_interactive_menu(
                    [SourceFile("a.py", "x = 1\n", 2)],
                    budget=100,
                    ratio=4.0,
                    output_path=str(out_file),
                    copy_flag=False,
                    palette=Palette(enabled=False),
                    prompt_fn=lambda _: "0",
                )
            self.assertEqual(code, 0)
            self.assertFalse(out_file.exists())

    def test_menu_strip_marks_fallback_and_writes_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "bundle.txt"
            sources = [
                SourceFile("app.py", '# note\nURL = "http://a#b"\n', 7),
                SourceFile("notes.md", "hello   \n\n\nworld\n", 5),
            ]
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = run_interactive_menu(
                    sources,
                    budget=100,
                    ratio=4.0,
                    output_path=str(out_file),
                    copy_flag=False,
                    palette=Palette(enabled=False),
                    prompt_fn=lambda _: "2",
                )
            self.assertEqual(code, 0)
            output = buf.getvalue()
            self.assertIn("[fallback: whitespace]", output)
            self.assertIn("Before :", output)
            self.assertIn("After  :", output)
            self.assertIn("Saved  :", output)
            self.assertTrue(out_file.exists())
            bundle = out_file.read_text(encoding="utf-8")
            self.assertIn("=== FILE: app.py ===", bundle)
            self.assertIn("http://a#b", bundle)

    def test_compress_file_invalid_mode(self) -> None:
        with self.assertRaises(ValueError):
            compress_file(SourceFile("a.py", "pass\n", 2), "unknown")


if __name__ == "__main__":
    unittest.main()
