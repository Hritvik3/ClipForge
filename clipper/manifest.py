"""Per-video manifest.

One JSON file per downloaded video records paths, stage status, clip metadata,
Postiz media uploads and created post IDs. Every stage is therefore resumable:
re-running a stage skips work that already exists (unless ``--force`` is used).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import ClipperError
from .utils import isoformat_utc, read_json, utcnow, write_json

MANIFEST_NAME = "manifest.json"


class ManifestError(ClipperError):
    """Raised when a manifest is missing or malformed."""


class Manifest:
    def __init__(self, video_dir: str | Path, data: dict[str, Any]) -> None:
        self.video_dir = Path(video_dir)
        self.data = data

    # ------------------------------------------------------------------ setup

    @property
    def path(self) -> Path:
        return self.video_dir / MANIFEST_NAME

    @classmethod
    def create(cls, video_dir: str | Path, *, url: str, video_id: str) -> "Manifest":
        video_dir = Path(video_dir)
        if (video_dir / MANIFEST_NAME).exists():
            return cls.load(video_dir)
        now = isoformat_utc(utcnow())
        data: dict[str, Any] = {
            "version": 1,
            "video_id": video_id,
            "url": url,
            "created_at": now,
            "updated_at": now,
            "stages": {},
            "source": None,
            "metadata": {},
            "clips": [],
        }
        manifest = cls(video_dir, data)
        manifest.save()
        return manifest

    @classmethod
    def load(cls, video_dir: str | Path) -> "Manifest":
        video_dir = Path(video_dir)
        path = video_dir / MANIFEST_NAME
        if not path.exists():
            raise ManifestError(
                f"No manifest found at {path}. Run the download stage first, or "
                "point the command at a video directory that already has one."
            )
        try:
            data = read_json(path)
        except (OSError, ValueError) as exc:
            raise ManifestError(f"Could not read {path}: {exc}") from exc
        if not isinstance(data, dict) or "video_id" not in data:
            raise ManifestError(f"{path} is not a clipper manifest.")
        data.setdefault("stages", {})
        data.setdefault("clips", [])
        return cls(video_dir, data)

    def save(self) -> None:
        self.data["updated_at"] = isoformat_utc(utcnow())
        write_json(self.path, self.data)

    # ----------------------------------------------------------------- stages

    def mark_stage(self, stage: str, status: str = "done") -> None:
        self.data.setdefault("stages", {})[stage] = status

    def stage_done(self, stage: str) -> bool:
        return self.data.get("stages", {}).get(stage) == "done"

    def stage_status(self, stage: str) -> str | None:
        return self.data.get("stages", {}).get(stage)

    # ---------------------------------------------------------------- metadata

    @property
    def source(self) -> Path | None:
        value = self.data.get("source")
        return Path(value) if value else None

    @property
    def metadata(self) -> dict[str, Any]:
        return self.data.get("metadata") or {}

    def set_source(self, path: str | Path, metadata: dict[str, Any] | None = None) -> None:
        self.data["source"] = str(Path(path).resolve())
        if metadata is not None:
            self.data["metadata"] = metadata
        self.mark_stage("download")
        self.save()

    # ------------------------------------------------------------------- clips

    @property
    def clips(self) -> list[dict[str, Any]]:
        return self.data.setdefault("clips", [])

    def set_clips(self, clips: list[dict[str, Any]]) -> None:
        self.data["clips"] = clips

    def get_clip(self, index: int) -> dict[str, Any]:
        for clip in self.clips:
            if int(clip.get("index", -1)) == int(index):
                return clip
        raise ManifestError(f"Clip {index} is not present in {self.path}.")

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Manifest(video_id={self.data.get('video_id')!r}, clips={len(self.clips)})"
