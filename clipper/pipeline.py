"""End-to-end orchestration: yt-dlp -> ClipsAI -> Postiz."""

from __future__ import annotations

import warnings

# Suppress PyTorch's pynvml deprecation warning (nvidia-ml-py is already installed)
warnings.filterwarnings(
    "ignore",
    message=".*pynvml is deprecated.*",
    category=FutureWarning,
)

from .clipping import generate_clips
from .config import Settings
from .downloader import download
from .manifest import Manifest
from .publisher import publish_clips


def run_all(
    app_settings: Settings,
    url: str,
    *,
    download_options: dict[str, Any] | None = None,
    clip_options: dict[str, Any] | None = None,
    publish_options: dict[str, Any] | None = None,
) -> tuple[Manifest, dict[str, Any] | None]:
    """Run download, clip and (optionally) publish in one go."""

    manifest = download(url, app_settings.work_dir, **(download_options or {}))
    generate_clips(manifest, **(clip_options or {}))
    result = None
    if publish_options is not None:
        result = publish_clips(manifest, app_settings, **publish_options)
    return manifest, result
