"""Standalone launcher for ctx-budget (macOS, Windows, Linux).

Launches the modern local Web UI by default. Pass ``--classic`` to open the
classic Tkinter desktop window instead.

Made by Sathindu Chathumina.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if SRC.is_dir() and str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

if __name__ == "__main__":
    if "--classic" in sys.argv[1:]:
        from ctx_budget.gui import launch_gui

        raise SystemExit(launch_gui())
    from ctx_budget.web_ui import launch_web_ui

    raise SystemExit(launch_web_ui())
