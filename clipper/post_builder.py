"""Build Postiz payload fragments (caption + per-platform settings)."""

from __future__ import annotations

import copy
import json
import os
from typing import Any, Mapping

from .errors import ClipperError
from .utils import clean_paragraphs, clean_text, parse_hashtags, truncate

DEFAULT_CONTENT_LIMIT = 2000

CONTENT_LIMITS: dict[str, int] = {
    "x": 280,
    "bluesky": 300,
    "threads": 500,
    "mastodon": 500,
    "telegram": 4096,
    "tiktok": 2200,
    "instagram": 2200,
    "instagram-standalone": 2200,
    "youtube": 5000,
    "linkedin": 3000,
    "linkedin-page": 3000,
    "facebook": 63206,
    "pinterest": 500,
    "reddit": 40000,
    "discord": 2000,
    "slack": 4000,
}

# Values that are safe, sensible defaults. Anything involving an account, board,
# community or channel id is intentionally *not* guessed; it must come from the
# settings file. See REQUIRED_SETTINGS below.
SETTINGS_DEFAULTS: dict[str, dict[str, Any]] = {
    "x": {"who_can_reply_post": "everyone"},
    "linkedin": {},
    "linkedin-page": {},
    "facebook": {},
    "instagram": {"post_type": "post"},
    "instagram-standalone": {"post_type": "post"},
    "threads": {},
    "bluesky": {},
    "mastodon": {},
    "telegram": {},
    "nostr": {},
    "vk": {},
    "kick": {},
    "youtube": {},
    "tiktok": {},
    "twitch": {},
    "reddit": {},
    "lemmy": {},
    "discord": {},
    "slack": {},
    "pinterest": {},
    "dribbble": {},
    "medium": {},
    "devto": {},
    "hashnode": {},
    "wordpress": {},
    "listmonk": {},
    "gmb": {},
    "warpcast": {},
    "skool": {},
    "whop": {},
    "moltbook": {},
}

REQUIRED_SETTINGS: dict[str, list[str]] = {
    "x": ["who_can_reply_post"],
    "instagram": ["post_type"],
    "instagram-standalone": ["post_type"],
    "youtube": ["title", "type"],
    "tiktok": [
        "privacy_level",
        "duet",
        "stitch",
        "comment",
        "autoAddMusic",
        "brand_content_toggle",
        "brand_organic_toggle",
        "content_posting_method",
    ],
    "reddit": ["subreddit"],
    "lemmy": ["subreddit"],
    "discord": ["channel"],
    "slack": ["channel"],
    "pinterest": ["board"],
    "dribbble": ["title"],
    "medium": ["title", "subtitle"],
    "devto": ["title"],
    "hashnode": ["title", "tags"],
    "wordpress": ["title", "type"],
    "listmonk": ["subject", "preview", "list"],
    "skool": ["group", "label", "title"],
    "whop": ["company", "experience"],
    "moltbook": ["submolt"],
}

# Friendly aliases accepted by --platform.
PLATFORM_ALIASES = {
    "twitter": "x",
    "twitter/x": "x",
    "ig": "instagram",
    "instagram-standalone": "instagram-standalone",
    "insta": "instagram",
    "yt": "youtube",
    "linkedin-page": "linkedin-page",
    "linkedin_company": "linkedin-page",
    "tiktok": "tiktok",
    "fb": "facebook",
}


class PlatformSettingsError(ClipperError):
    """A platform needs settings that the pipeline cannot infer."""

    def __init__(self, identifier: str, missing: list[str], integration_id: str | None = None):
        self.identifier = identifier
        self.missing = missing
        self.integration_id = integration_id
        where = f" for integration {integration_id}" if integration_id else ""
        example = {
            identifier: {field: "<set-me>" for field in missing},
        }
        super().__init__(
            f"Missing Postiz settings for '{identifier}'{where}: {', '.join(missing)}. "
            "Add them to a JSON settings file and pass --settings-file. Example:\n"
            + json.dumps(example, indent=2)
        )


def normalize_platform(value: str) -> str:
    key = (value or "").strip().lower().replace(" ", "-")
    return PLATFORM_ALIASES.get(key, key)


def _dynamic_defaults(identifier: str, title: str) -> dict[str, Any]:
    safe_title = truncate(clean_text(title), 100) or "New clip"
    if identifier == "youtube":
        return {
            "title": truncate(safe_title, 100),
            "type": "public",
            "selfDeclaredMadeForKids": "no",
            "tags": [],
        }
    if identifier == "tiktok":
        return {
            "title": truncate(safe_title, 90),
            "privacy_level": "PUBLIC_TO_EVERYONE",
            "duet": True,
            "stitch": True,
            "comment": True,
            "autoAddMusic": "no",
            "brand_content_toggle": False,
            "brand_organic_toggle": False,
            "video_made_with_ai": False,
            "content_posting_method": "DIRECT_POST",
        }
    if identifier in {"dribbble", "devto", "skool", "whop"}:
        return {"title": truncate(safe_title, 100)}
    if identifier == "medium":
        return {
            "title": truncate(safe_title, 100),
            "subtitle": "A clip from the full video",
            "tags": [],
        }
    if identifier == "hashnode":
        return {
            "title": truncate(safe_title, 100),
            "tags": [{"value": "clips", "label": "Clips"}],
        }
    if identifier == "wordpress":
        return {"title": truncate(safe_title, 100), "type": "post"}
    if identifier == "pinterest":
        return {"title": truncate(safe_title, 100)}
    return {}


def _deep_merge(target: dict[str, Any], source: Mapping[str, Any]) -> dict[str, Any]:
    for key, value in source.items():
        if isinstance(value, Mapping) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = copy.deepcopy(value)
    return target


def build_settings(
    identifier: str,
    *,
    title: str,
    integration_id: str | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the ``settings`` object for one connected channel.

    ``overrides`` is the parsed settings file. Keys may be a platform identifier
    (applies to every channel of that platform) or an integration id (applies to
    one channel). Integration-specific values win over platform-wide values.
    """

    identifier = normalize_platform(identifier)
    overrides = overrides or {}
    settings: dict[str, Any] = {"__type": identifier}
    settings.update(copy.deepcopy(SETTINGS_DEFAULTS.get(identifier, {})))
    settings.update(_dynamic_defaults(identifier, title))

    if identifier in overrides:
        _deep_merge(settings, overrides[identifier])
    if integration_id and integration_id in overrides:
        _deep_merge(settings, overrides[integration_id])

    missing = [
        field
        for field in REQUIRED_SETTINGS.get(identifier, [])
        if field not in settings or settings[field] in (None, "", [], {})
    ]
    if missing:
        raise PlatformSettingsError(identifier, missing, integration_id)
    return settings


def build_content(
    text: str,
    *,
    identifier: str,
    hashtags: str = "",
    signature: str = "",
) -> str:
    """Turn the clip transcript into a platform-sized caption."""

    identifier = normalize_platform(identifier)
    limit = CONTENT_LIMITS.get(identifier, DEFAULT_CONTENT_LIMIT)
    body = clean_paragraphs(text)
    tag_line = " ".join(parse_hashtags(hashtags))
    signature = clean_paragraphs(signature)

    tail_parts = [part for part in (signature, tag_line) if part]
    tail = "\n\n".join(tail_parts)

    if tail:
        separator = 2 if body else 0
        body_budget = max(0, limit - len(tail) - separator)
        body = truncate(body, body_budget)
        content = f"{body}\n\n{tail}" if body else tail
    else:
        content = truncate(body, limit)

    return content[:limit].strip()


def load_overrides(path: str | None) -> dict[str, Any]:
    """Load and validate a ``--settings-file`` JSON document."""

    if not path:
        return {}
    if not os.path.exists(path):
        raise ClipperError(f"Settings file not found: {path}")
    with open(path, "r", encoding="utf-8") as handle:
        try:
            data = json.load(handle)
        except ValueError as exc:
            raise ClipperError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ClipperError(f"{path} must contain a JSON object keyed by platform or integration id.")
    return data
