# ctx-budget

**Made by Sathindu Chathumina**

Zero-dependency (Python stdlib-only) token & context-window estimator and smart file selector with a **modern local Web UI**, a **classic Tkinter desktop window**, and a **CLI** — runs on **macOS, Windows, and Linux**.

> **Note:** Token counts are estimated using a fixed character-to-token ratio (default `4.0` chars/token). This is an approximate heuristic and is **not** a substitute for model-specific tokenizers.

## Launch the Modern Web UI

```bash
python3 launch_app.py
```

Opens a sleek, self-contained local web app on `127.0.0.1` in your default browser (zero external packages, zero CDNs).

Prefer the classic Tkinter window instead?

```bash
python3 launch_app.py --classic
```

### What's Included

- **Modern Dark UI** with glassmorphic cards, animated budget progress bar, and crisp typography
- **Model Presets** (`Local / Small (8k)`, `Standard (16k)`, `Medium (32k)`, `Large (64k)`, `GPT-4o (128k)`, `Claude (200k)`, `Gemini (1M)`) — auto-fills Budget
- **Recent Folders** — remembers your last 6 scanned paths for one-click re-scanning
- **Extension Breakdown Bar** — instantly see which file types eat the most tokens (`.py`, `.md`, `.json`, etc.)
- **Live Search & Sortable Table** — filter filenames as you type and click any column header to sort
- **Click-to-Preview Drawer** — click any filename to inspect its contents before pasting
- **Checkboxes + `Copy Selected Bundle`** — pick exact files and copy them formatted with `=== FILE: ... ===` headers
- **`?` Help Popovers** beside every setting
- **`Compress using AI…`** — one unified `AI` dropdown (`Gemini`, `OpenAI / ChatGPT`, `Anthropic / Claude`, `Perplexity`, `Copilot`, `Other`):
  - Paste an API key to auto-pick relevant files (keys stay in memory only, never saved to disk)
  - Or click **`Copy Prompt`** + **`Open Site ↗`** to use your own logged-in AI chat with no API key
- **Export JSON** — download the full scan report

## CLI Usage

```bash
pip install -e .
ctx-budget <path> [options]
```

Or run directly without installing:

```bash
PYTHONPATH=src python3 -m ctx_budget src/ctx_budget --budget 16384 --no-color
```

Sample CLI output:

```text
CTX-BUDGET // src/ctx_budget
Budget: 16,384 tokens | Ratio: ~4 chars/token | Files: 5 | Skipped: 0

FILE            LINES    WORDS     CHARS   ~TOKENS   %BUDG  STATUS
------------------------------------------------------------------
cli.py            526    1,402    15,800     3,950   24.1%  FIT  
compressor.py     388    1,098    11,333     2,834   17.3%  FIT  
estimator.py      290      868     8,812     2,203   13.4%  FIT  
__init__.py        54       70     1,085       272    1.7%  FIT  
__main__.py         8       19       147        37    0.2%  FIT  

SUMMARY
  Totals : 1,266 lines | 3,457 words | 37,177 chars | ~9,296 tokens
  Budget : [##############----------] 56.7%  FIT  (7,088 tokens remaining)
  Note   : Character-ratio estimate only; not a substitute for model-specific tokenizers.
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).
