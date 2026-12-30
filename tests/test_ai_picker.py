"""Unit tests for the optional BYO-API-key task-aware file picker."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from ctx_budget.ai_picker import (  # noqa: E402
    AI_WEB_URLS,
    API_KEY_URLS,
    PROVIDERS,
    build_file_manifest,
    build_picker_prompt,
    call_provider,
    parse_picker_response,
)
from ctx_budget.estimator import FileStats  # noqa: E402


class TestAIPicker(unittest.TestCase):
    def test_providers_include_major_options(self) -> None:
        self.assertEqual(set(PROVIDERS.keys()), {"OpenAI", "Gemini", "Anthropic"})
        self.assertEqual(set(API_KEY_URLS.keys()), {"OpenAI", "Gemini", "Anthropic"})
        self.assertIn("Gemini", AI_WEB_URLS)
        self.assertIn("ChatGPT", AI_WEB_URLS)
        self.assertIn("Claude", AI_WEB_URLS)
        self.assertIn("Other", AI_WEB_URLS)

    def test_build_file_manifest_includes_preview_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "auth.py").write_text(
                "# auth module\nimport time\ndef login():\n    return True\n",
                encoding="utf-8",
            )
            stats = [
                FileStats("auth.py", 4, 7, 50, 13, 0.5, "FIT"),
            ]
            manifest = build_file_manifest(stats, root=root, preview_lines=2)
            self.assertIn("- auth.py (~13 tokens)", manifest)
            self.assertIn("# auth module | import time", manifest)
            self.assertNotIn("def login()", manifest)

    def test_build_picker_prompt_contains_task_budget_and_manifest(self) -> None:
        prompt = build_picker_prompt("fix login bug", 8192, "- auth.py (~50 tokens)")
        self.assertIn("fix login bug", prompt)
        self.assertIn("8192", prompt)
        self.assertIn("- auth.py (~50 tokens)", prompt)

        default_prompt = build_picker_prompt("", 8192, "- auth.py (~50 tokens)")
        self.assertIn("most important core source files", default_prompt)

    def test_parse_picker_response_handles_fences_and_filters_unknown(self) -> None:
        raw = (
            "Here you go:\n"
            "```json\n"
            '{"selected": ["auth.py", "hallucinated.py", "auth.py", "db.py"], '
            '"reason": "Contains login and DB queries."}\n'
            "```"
        )
        picked, reason = parse_picker_response(raw, ["auth.py", "db.py", "README.md"])
        self.assertEqual(picked, ["auth.py", "db.py"])
        self.assertEqual(reason, "Contains login and DB queries.")

    def test_parse_picker_response_invalid_json_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_picker_response("not json at all", ["a.py"])

    def test_call_provider_validation(self) -> None:
        with self.assertRaises(ValueError):
            call_provider("OpenAI", "", "gpt-4o-mini", "hello")
        with self.assertRaises(ValueError):
            call_provider("Unknown", "sk-test", "model", "hello")


if __name__ == "__main__":
    unittest.main()
