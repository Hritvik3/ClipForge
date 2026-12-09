"""Small, dependency-free helpers used across the pipeline."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_WHITESPACE_RE = re.compile(r"\s+")
_INLINE_SPACE_RE = re.compile(r"[ \t]+")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def isoformat_utc(value: datetime | None = None) -> str:
    """Return an ISO-8601 UTC timestamp suitable for Postiz's ``date`` field."""

    value = value or utcnow()
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_iso_datetime(value: str) -> datetime:
    """Parse an ISO-8601 string, treating naive values as UTC."""

    text = (value or "").strip()
    if not text:
        raise ValueError("Empty date")
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def clean_text(value: str | None) -> str:
    """Collapse all whitespace (including newlines) into single spaces."""

    return _WHITESPACE_RE.sub(" ", value or "").strip()


def clean_paragraphs(value: str | None) -> str:
    """Trim outer whitespace and collapse runs of blank lines, keeping paragraphs."""

    text = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(_INLINE_SPACE_RE.sub(" ", line).rstrip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def truncate(text: str | None, limit: int) -> str:
    """Truncate at a word boundary when possible and append an ellipsis."""

    text = (text or "").strip()
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space > limit * 0.6:
        cut = cut[:space]
    return cut.rstrip(" ,.;:-") + "\u2026"


def make_title(text: str | None, max_len: int = 90, fallback: str = "Untitled clip") -> str:
    """Build a short post title from the first sentence of a transcript excerpt."""

    cleaned = clean_text(text)
    if not cleaned:
        return fallback
    match = re.search(r"[.!?](?:\s|$)", cleaned)
    first = cleaned[: match.end()].strip() if match else cleaned
    first = first.rstrip(" .!?;:-\u2014")
    return truncate(first, max_len) or fallback


def parse_hashtags(value: str | None) -> list[str]:
    """Normalize ``"#shorts, podcast"`` into ``["#shorts", "#podcast"]``."""

    if not value:
        return []
    result: list[str] = []
    for raw in re.split(r"[,\s]+", value.strip()):
        token = raw.strip()
        if not token:
            continue
        token = "#" + token.lstrip("#")
        token = re.sub(r"[^\w#]+", "", token, flags=re.UNICODE)
        if len(token) > 1 and token not in result:
            result.append(token)
    return result


def format_hms(seconds: float) -> str:
    """Format seconds as ``H:MM:SS`` (used in logs and the README examples)."""

    seconds = max(0, int(round(seconds)))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def human_duration(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    minutes, secs = divmod(seconds, 60)
    return f"{int(minutes)}m {secs:04.1f}s"


def write_json(path: str | os.PathLike[str], data: Any) -> None:
    """Write JSON atomically so an interrupted run cannot corrupt a manifest."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=target.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=2, ensure_ascii=False)
            file.write("\n")
        os.replace(temp_name, target)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def read_json(path: str | os.PathLike[str]) -> Any:
    with Path(path).open("r", encoding="utf-8") as file:
        return json.load(file)


def ensure_parent(path: str | os.PathLike[str]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target
