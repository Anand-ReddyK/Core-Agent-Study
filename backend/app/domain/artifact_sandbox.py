"""Canonical sandbox document builder shared with the React renderer."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from app.config import REPO_ROOT

_SANDBOX_ASSET_PATH = REPO_ROOT / "frontend" / "shared" / "artifact_sandbox.json"
_SANDBOX_ASSET: dict[str, str] = json.loads(_SANDBOX_ASSET_PATH.read_text(encoding="utf-8"))
SHARED_CSS_TOKENS = _SANDBOX_ASSET["shared_css_tokens"]


def escape_style_content(css: str) -> str:
    """Escape case-insensitive closing style tags so CSS cannot end the style element."""
    return re.sub(r"</style", r"<\/style", css or "", flags=re.IGNORECASE)


def escape_script_content(js: str) -> str:
    """Escape case-insensitive closing script tags so JS cannot end the script element."""
    return re.sub(r"</script", r"<\/script", js or "", flags=re.IGNORECASE)


def build_artifact_srcdoc(artifact: dict[str, Any]) -> str:
    """Compose the sandboxed iframe srcdoc document for an artifact payload."""
    tokens = (
        ""
        if artifact.get("shared_css_tokens_enabled") is False
        else _SANDBOX_ASSET["shared_css_tokens"]
    )
    css = escape_style_content(str(artifact.get("css_content") or ""))
    js = escape_script_content(str(artifact.get("js_content") or ""))
    artifact_id = str(artifact.get("artifact_id") or "")
    id_literal = json.dumps(artifact_id, ensure_ascii=False).replace("<", "\\u003c")
    resize_bridge = _SANDBOX_ASSET["resize_bridge_template"].replace(
        "__ARTIFACT_ID__", id_literal
    )
    template = _SANDBOX_ASSET["srcdoc_template"]
    return (
        template.replace("__TOKENS__", tokens)
        .replace("__CSS__", css)
        .replace("__HTML__", str(artifact.get("html_content") or ""))
        .replace("__BRIDGE__", resize_bridge)
        .replace("__JS__", js)
    )
