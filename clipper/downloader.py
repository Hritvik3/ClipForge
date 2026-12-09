"""Stage 1: download a source video with yt-dlp."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .errors import ClipperError
from .manifest import Manifest
from .utils import write_json

log = logging.getLogger(__name__)

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv"}
METADATA_KEYS = (
    "id",
    "title",
    "fulltitle",
    "description",
    "duration",
    "upload_date",
    "uploader",
    "uploader_id",
    "uploader_url",
    "channel",
    "channel_id",
    "channel_url",
    "webpage_url",
    "original_url",
    "thumbnail",
    "tags",
    "categories",
    "view_count",
    "like_count",
    "age_limit",
    "is_live",
    "was_live",
    "extractor",
    "extractor_key",
)


class DownloadError(ClipperError):
    """Raised when yt-dlp cannot download the requested video."""


def _base_options() -> dict[str, Any]:
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "ignoreerrors": False,
        # Prefer playable MP4s. The fallback keeps unusual sources working.
        "format": "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
        "merge_output_format": "mp4",
    }


def _first_video(info: dict[str, Any] | None) -> dict[str, Any]:
    if not info:
        raise DownloadError("yt-dlp returned no information for this URL.")
    if info.get("_type") == "playlist":
        entries = [entry for entry in (info.get("entries") or []) if entry]
        if not entries:
            raise DownloadError("The URL points to an empty playlist or channel.")
        log.warning("URL is a playlist; using the first entry: %s", entries[0].get("title"))
        return entries[0]
    return info


def _find_source(video_dir: Path) -> Path:
    candidates = [
        path
        for path in video_dir.iterdir()
        if path.is_file()
        and path.stem.startswith("source")
        and path.suffix.lower() in VIDEO_EXTENSIONS
    ]
    if not candidates:
        raise DownloadError(
            f"Download finished but no video file was found in {video_dir}. "
            "Check the yt-dlp output for the actual filename."
        )
    # Prefer MP4, then the most recently written file.
    candidates.sort(
        key=lambda path: (path.suffix.lower() == ".mp4", path.stat().st_mtime),
        reverse=True,
    )
    return candidates[0]


def _clean_metadata(info: dict[str, Any]) -> dict[str, Any]:
    return {key: info[key] for key in METADATA_KEYS if info.get(key) is not None}


def download(
    url: str,
    work_dir: str | Path,
    *,
    cookies_file: str | None = None,
    cookies_from_browser: str | None = None,
    max_height: int = 1080,
    force: bool = False,
    progress_callback=None,
) -> Manifest:
    """Download ``url`` into ``work_dir/<video_id>/source.<ext>``.

    Returns a loaded :class:`Manifest` with the source path and metadata set.
    """

    try:
        from yt_dlp import YoutubeDL
    except ImportError as exc:  # pragma: no cover - install issue
        raise DownloadError(
            "yt-dlp is not installed. Run: pip install -e ."
        ) from exc

    if cookies_file and cookies_from_browser:
        raise DownloadError("Use either --cookies or --cookies-from-browser, not both.")

    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    probe_options = _base_options()
    probe_options["skip_download"] = True
    if cookies_file:
        probe_options["cookiefile"] = str(Path(cookies_file).expanduser())
    if cookies_from_browser:
        probe_options["cookiesfrombrowser"] = (cookies_from_browser,)

    log.info("Resolving %s", url)
    try:
        with YoutubeDL(probe_options) as ydl:
            probe_info = _first_video(ydl.extract_info(url, download=False))
    except Exception as exc:
        raise DownloadError(f"yt-dlp could not resolve this URL: {exc}") from exc

    video_id = str(probe_info.get("id") or "").strip()
    if not video_id:
        raise DownloadError("yt-dlp did not return a video id.")
    if any(char in video_id for char in '\\/:*?"<>|'):
        raise DownloadError(f"Unsafe video id returned by yt-dlp: {video_id!r}")

    video_dir = work_dir / video_id
    video_dir.mkdir(parents=True, exist_ok=True)
    manifest = Manifest.create(
        video_dir,
        url=probe_info.get("webpage_url") or url,
        video_id=video_id,
    )

    existing = manifest.source
    if existing and existing.exists() and manifest.stage_done("download") and not force:
        log.info("Already downloaded: %s", existing)
        return manifest

    if force:
        for old in video_dir.glob("source.*"):
            if old.is_file():
                old.unlink()

    download_options = _base_options()
    download_options.update(
        {
            "format": (
                f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/"
                f"b[height<={max_height}][ext=mp4]/"
                f"bv*[height<={max_height}]+ba/b[height<={max_height}]/b"
            ),
            "outtmpl": str(video_dir / "source.%(ext)s"),
            "overwrites": bool(force),
            "continuedl": True,
        }
    )

    if progress_callback:
        def _hook(status: dict[str, Any]) -> None:
            try:
                state = status.get("status")
                total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
                downloaded = status.get("downloaded_bytes") or 0
                percent = (downloaded / total * 100.0) if total else None
                speed = status.get("_speed_str") or ""
                eta = status.get("_eta_str") or ""
                progress_callback(
                    {
                        "phase": "download",
                        "status": state,
                        "downloaded_bytes": downloaded,
                        "total_bytes": total,
                        "percent": percent,
                        "speed": speed,
                        "eta": eta,
                        "filename": status.get("filename"),
                    }
                )
            except Exception:
                # Progress reporting must never break the download.
                return

        download_options["progress_hooks"] = [_hook]
    if cookies_file:
        download_options["cookiefile"] = str(Path(cookies_file).expanduser())
    if cookies_from_browser:
        download_options["cookiesfrombrowser"] = (cookies_from_browser,)

    log.info("Downloading %s", url)
    try:
        with YoutubeDL(download_options) as ydl:
            downloaded_info = ydl.extract_info(url, download=True)
    except Exception as exc:
        raise DownloadError(f"yt-dlp download failed: {exc}") from exc

    info = _first_video(downloaded_info) if downloaded_info else probe_info
    metadata = _clean_metadata(info)
    write_json(video_dir / "metadata.json", metadata)

    source = _find_source(video_dir)
    manifest.set_source(source, metadata)
    log.info(
        "Downloaded %s (%s)",
        source.name,
        metadata.get("title") or "untitled",
    )
    return manifest
