"""Configuration loading.

Values come from the environment (and from a ``.env`` file in the current
directory or its parents). CLI flags override individual values where relevant.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # python-dotenv is a core dependency, but keep imports forgiving
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - only on a broken install

    def load_dotenv(*_args, **_kwargs):  # type: ignore[misc]
        return False


DEFAULT_POSTIZ_BASE_URL = "https://api.postiz.com/public/v1"


@dataclass
class Settings:
    """Runtime settings shared by every stage."""

    work_dir: Path = field(default_factory=lambda: Path("work"))
    postiz_api_key: str | None = None
    postiz_base_url: str = DEFAULT_POSTIZ_BASE_URL
    pyannote_auth_token: str | None = None
    default_hashtags: str = ""
    ytdlp_cookies_file: str | None = None

    def require_postiz_api_key(self) -> str:
        if not self.postiz_api_key:
            raise ValueError(
                "POSTIZ_API_KEY is not set. Add it to .env (see .env.example) or "
                "export it in your shell."
            )
        return self.postiz_api_key


def load_settings(work_dir: str | os.PathLike[str] | None = None) -> Settings:
    """Load settings, letting explicit arguments win over environment values."""

    load_dotenv()

    env_work_dir = os.getenv("CLIPPER_WORK_DIR") or "work"
    resolved_work_dir = Path(work_dir) if work_dir else Path(env_work_dir)

    api_key = (os.getenv("POSTIZ_API_KEY") or "").strip() or None
    base_url = (os.getenv("POSTIZ_BASE_URL") or "").strip() or DEFAULT_POSTIZ_BASE_URL
    pyannote = (os.getenv("PYANNOTE_AUTH_TOKEN") or "").strip() or None
    hashtags = (os.getenv("DEFAULT_HASHTAGS") or "").strip()
    cookies = (os.getenv("YTDLP_COOKIES_FILE") or "").strip() or None

    return Settings(
        work_dir=resolved_work_dir.expanduser(),
        postiz_api_key=api_key,
        postiz_base_url=base_url.rstrip("/"),
        pyannote_auth_token=pyannote,
        default_hashtags=hashtags,
        ytdlp_cookies_file=cookies,
    )
