"""Unit tests for ctx-budget desktop GUI helpers."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from ctx_budget.gui import (  # noqa: E402
    CREDIT_LINE,
    HELP_TOPICS,
    MAX_RECENT,
    MODEL_PRESETS,
    clear_recent_paths,
    load_recent_paths,
    record_recent_path,
)


class TestGUIHelpers(unittest.TestCase):
    def test_credit_line_present(self) -> None:
        self.assertEqual(CREDIT_LINE, "Made by Sathindu Chathumina")

    def test_model_presets_are_positive_ints(self) -> None:
        self.assertIn("GPT-4o (128k)", MODEL_PRESETS)
        self.assertIn("Claude (200k)", MODEL_PRESETS)
        self.assertIn("Gemini (1M)", MODEL_PRESETS)
        for name, value in MODEL_PRESETS.items():
            self.assertIsInstance(value, int, name)
            self.assertGreater(value, 0, name)

    def test_help_topics_cover_all_controls(self) -> None:
        expected = {"model", "budget", "ratio", "ext", "ignore", "recent"}
        self.assertTrue(expected.issubset(HELP_TOPICS.keys()))
        for key in expected:
            title, body = HELP_TOPICS[key]
            self.assertTrue(title.strip())
            self.assertTrue(body.strip())

    def test_recent_paths_round_trip_and_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "recent.json"
            self.assertEqual(load_recent_paths(store), [])

            for i in range(MAX_RECENT + 2):
                p = Path(tmp) / f"dir_{i}"
                p.mkdir()
                record_recent_path(str(p), store)

            loaded = load_recent_paths(store)
            self.assertEqual(len(loaded), MAX_RECENT)
            self.assertTrue(loaded[0].endswith(f"dir_{MAX_RECENT + 1}"))

            # Re-recording moves existing entry to front without duplicating.
            again = Path(tmp) / f"dir_{MAX_RECENT}"
            updated = record_recent_path(str(again), store)
            self.assertEqual(updated[0], str(again.resolve()))
            self.assertEqual(len(updated), MAX_RECENT)

            clear_recent_paths(store)
            self.assertEqual(load_recent_paths(store), [])


if __name__ == "__main__":
    unittest.main()
