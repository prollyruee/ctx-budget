"""Optional BYO-API-key task-aware file picker (stdlib-only).

Supports OpenAI, Gemini, and Anthropic using ``urllib.request``. API keys are
never persisted to disk.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterable, Sequence

from .estimator import FileStats

PROVIDERS: dict[str, str] = {
    "OpenAI": "gpt-4o-mini",
    "Gemini": "gemini-2.0-flash",
    "Anthropic": "claude-3-5-haiku-latest",
}

API_KEY_URLS: dict[str, str] = {
    "OpenAI": "https://platform.openai.com/api-keys",
    "Gemini": "https://aistudio.google.com/app/apikey",
    "Anthropic": "https://console.anthropic.com/settings/keys",
}

AI_WEB_URLS: dict[str, str] = {
    "Gemini": "https://gemini.google.com/",
    "ChatGPT": "https://chatgpt.com/",
    "Claude": "https://claude.ai/",
    "Perplexity": "https://www.perplexity.ai/",
    "Copilot": "https://copilot.microsoft.com/",
    "Other": "",
}

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def _read_preview_lines(path: Path, max_lines: int = 3, max_chars: int = 120) -> str:
    if max_lines <= 0:
        return ""
    snippets: list[str] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for _ in range(max_lines):
                line = fh.readline()
                if not line:
                    break
                cleaned = line.strip()
                if cleaned:
                    snippets.append(cleaned[:max_chars])
    except (OSError, UnicodeDecodeError):
        return ""
    return " | ".join(snippets)


def build_file_manifest(
    files: Sequence[FileStats],
    *,
    root: Path | None = None,
    preview_lines: int = 3,
    max_files: int = 200,
) -> str:
    """Build a compact manifest of file paths, token estimates, and short previews."""
    rows: list[str] = []
    for entry in files[:max_files]:
        line = f"- {entry.path} (~{entry.tokens} tokens)"
        if root is not None and preview_lines > 0:
            candidate = root if root.is_file() else root / entry.path
            preview = _read_preview_lines(candidate, max_lines=preview_lines)
            if preview:
                line = f"{line} :: {preview}"
        rows.append(line)
    if len(files) > max_files:
        rows.append(f"... ({len(files) - max_files} more files omitted from manifest)")
    return "\n".join(rows)


def build_picker_prompt(task: str, budget: int, manifest: str) -> str:
    """Construct the prompt asking an LLM to select the best files for ``task``."""
    goal = (
        task.strip()
        if task.strip()
        else "select the most important core source files and configs for understanding this project"
    )
    return (
        "You are helping a developer choose which files to paste into an LLM prompt.\n"
        f"Goal: {goal}\n"
        f"Token budget: {budget} tokens (stay at or under this limit if possible).\n\n"
        "Candidate files:\n"
        f"{manifest}\n\n"
        "Respond with ONLY a JSON object in this exact shape:\n"
        '{"selected": ["path/to/file1", "path/to/file2"], "reason": "short explanation"}\n'
        "Only use exact paths from the candidate list above."
    )


def _extract_json_blob(text: str) -> str:
    match = _FENCE_RE.search(text)
    if match:
        return match.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text.strip()


def parse_picker_response(
    raw_text: str,
    valid_paths: Iterable[str],
) -> tuple[list[str], str]:
    """Parse JSON picker output and filter to known valid paths."""
    allowed = set(valid_paths)
    blob = _extract_json_blob(raw_text)
    try:
        payload = json.loads(blob)
    except ValueError as exc:
        raise ValueError(f"Could not parse AI response as JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError("AI response JSON must be an object.")

    raw_selected = payload.get("selected", [])
    if not isinstance(raw_selected, list):
        raise ValueError("AI response field 'selected' must be a list.")

    selected: list[str] = []
    seen: set[str] = set()
    for item in raw_selected:
        if isinstance(item, str) and item in allowed and item not in seen:
            selected.append(item)
            seen.add(item)

    reason = payload.get("reason", "")
    return selected, str(reason).strip() if reason is not None else ""


def _post_json(
    url: str,
    payload: dict[str, object],
    headers: dict[str, str],
    timeout: int,
) -> dict[str, object]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8")[:300]
        except Exception:
            detail = exc.reason if isinstance(exc.reason, str) else ""
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error: {exc.reason}") from exc

    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError("Provider returned invalid JSON.") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("Provider returned unexpected JSON shape.")
    return parsed


def call_provider(
    provider: str,
    api_key: str,
    model: str,
    prompt: str,
    *,
    timeout: int = 30,
) -> str:
    """Send ``prompt`` to the chosen provider and return the text response."""
    key = api_key.strip()
    if not key:
        raise ValueError("API key is required.")
    model_name = model.strip() or PROVIDERS.get(provider, "")
    if not model_name:
        raise ValueError(f"Unsupported provider: {provider!r}")

    if provider == "OpenAI":
        data = _post_json(
            "https://api.openai.com/v1/chat/completions",
            {
                "model": model_name,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
            },
            {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            },
            timeout,
        )
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("OpenAI response contained no choices.")
        message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
        return str(message.get("content", ""))

    if provider == "Gemini":
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={key}"
        )
        data = _post_json(
            url,
            {"contents": [{"parts": [{"text": prompt}]}]},
            {"Content-Type": "application/json"},
            timeout,
        )
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise RuntimeError("Gemini response contained no candidates.")
        content = candidates[0].get("content", {}) if isinstance(candidates[0], dict) else {}
        parts = content.get("parts", []) if isinstance(content, dict) else []
        if not isinstance(parts, list) or not parts:
            raise RuntimeError("Gemini response contained no text parts.")
        return str(parts[0].get("text", ""))

    if provider == "Anthropic":
        data = _post_json(
            "https://api.anthropic.com/v1/messages",
            {
                "model": model_name,
                "max_tokens": 1024,
                "messages": [{"role": "user", "content": prompt}],
            },
            {
                "Content-Type": "application/json",
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
            },
            timeout,
        )
        blocks = data.get("content")
        if not isinstance(blocks, list) or not blocks:
            raise RuntimeError("Anthropic response contained no content blocks.")
        first = blocks[0]
        if isinstance(first, dict):
            return str(first.get("text", ""))
        raise RuntimeError("Anthropic response block had unexpected format.")

    raise ValueError(f"Unsupported provider: {provider!r}")
