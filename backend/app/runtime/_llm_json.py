"""Shared LLM JSON parsing and string normalization helpers."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import json
import re
from typing import Any

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(value: str, fallback: str = "item", *, max_len: int = 64) -> str:
    """Convert arbitrary text to a lowercase hyphenated slug."""
    cleaned = _SLUG_RE.sub("-", (value or "").strip().lower()).strip("-")
    return cleaned[:max_len] or fallback


def dedupe_strs(items: Iterable[str]) -> list[str]:
    """Strip and deduplicate string values preserving first-seen order."""
    seen: set[str] = set()
    result: list[str] = []
    for raw in items:
        val = str(raw).strip()
        if val and val not in seen:
            seen.add(val)
            result.append(val)
    return result


def extract_text_content(message_or_content: Any) -> str:
    """Extract plain text from a LangChain message object or content payload."""
    content = (
        getattr(message_or_content, "content", message_or_content)
        if not isinstance(message_or_content, (str, list, Mapping))
        else message_or_content
    )
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, Mapping) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return str(content or "")


def extract_json_payload(raw_text: str, *, expect_dict: bool = False) -> Any:
    """Parse JSON from raw or markdown-fenced LLM output."""
    text = (raw_text or "").strip()
    if not text:
        return None

    def _accept(candidate: str) -> tuple[bool, Any]:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            return False, None
        if expect_dict and not isinstance(parsed, dict):
            return False, None
        return True, parsed

    for match in _JSON_FENCE_RE.finditer(text):
        candidate = match.group(1).strip()
        if not candidate:
            continue
        ok, parsed = _accept(candidate)
        if ok:
            return parsed

    ok, parsed = _accept(text)
    if ok:
        return parsed

    pairs = (("{", "}"),) if expect_dict else (("{", "}"), ("[", "]"))
    for open_ch, close_ch in pairs:
        start = text.find(open_ch)
        end = text.rfind(close_ch)
        if start != -1 and end > start:
            ok, parsed = _accept(text[start : end + 1])
            if ok:
                return parsed
    return None
