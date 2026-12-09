"""Small local web UI for the clipper pipeline.

Serves a single-page frontend and JSON endpoints that wrap the existing pipeline
stages. Long-running stages execute in background threads so the UI can poll.
"""

from __future__ import annotations

import logging
import threading
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .clipping import generate_clips
from .config import Settings, load_settings
from .downloader import download
from .errors import ClipperError


class JobCancelledError(ClipperError):
    """Raised when a user cancels a running job."""
from .manifest import Manifest, ManifestError
from .post_builder import load_overrides
from .postiz import PostizClient
from .publisher import publish_clips

log = logging.getLogger(__name__)


def _json_safe(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def _manifest_payload(manifest: Manifest) -> dict[str, Any]:
    data = _json_safe(manifest.data)
    data["video_dir"] = str(manifest.video_dir)
    data["manifest_path"] = str(manifest.path)
    # Convenience fields for the UI
    meta = data.get("metadata") or {}
    data["title"] = meta.get("title") or meta.get("fulltitle") or data.get("video_id")
    data["duration"] = meta.get("duration")
    data["channel"] = meta.get("channel") or meta.get("uploader")
    data["webpage_url"] = meta.get("webpage_url") or data.get("url")
    data["thumbnail"] = meta.get("thumbnail")
    return data


def list_manifests(work_dir: Path) -> list[dict[str, Any]]:
    if not work_dir.exists():
        return []
    items: list[dict[str, Any]] = []
    for directory in work_dir.iterdir():
        if not directory.is_dir():
            continue
        manifest_path = directory / "manifest.json"
        if not manifest_path.exists():
            continue
        try:
            manifest = Manifest.load(directory)
            items.append(_manifest_payload(manifest))
        except ManifestError:
            continue
    items.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
    return items


def load_manifest(work_dir: Path, video_id: str) -> Manifest:
    # Accept a direct video id (directory name) only; keeps path traversal out.
    safe = Path(video_id).name
    if safe != video_id or not safe:
        raise ManifestError("Invalid video id.")
    path = work_dir / safe
    return Manifest.load(path)


@dataclass
class Job:
    id: str
    kind: str
    status: str = "queued"  # queued|running|done|error|cancelled
    message: str = ""
    result: dict[str, Any] | None = None
    error: str | None = None
    video_id: str | None = None
    logs: list[str] = field(default_factory=list)
    progress: float | None = None  # 0..100
    progress_label: str = ""
    current: int = 0
    total: int = 0
    cancel_requested: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "message": self.message,
            "result": _json_safe(self.result) if self.result is not None else None,
            "error": self.error,
            "video_id": self.video_id,
            "logs": self.logs[-200:],
            "progress": self.progress,
            "progress_label": self.progress_label,
            "current": self.current,
            "total": self.total,
            "cancel_requested": self.cancel_requested,
        }


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def create(self, kind: str, *, video_id: str | None = None) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, video_id=video_id)
        with self._lock:
            self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            jobs = list(self._jobs.values())
        # newest first (insertion order preserved)
        jobs.reverse()
        return [j.to_dict() for j in jobs]

    def cancel(self, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            if job.status in {"queued", "running"}:
                job.cancel_requested = True
                job.message = "Cancellation requested..."
                job.logs.append("Cancellation requested by user.")
            return job

    def _append_log(self, job: Job, message: str) -> None:
        with self._lock:
            job.logs.append(message)
            # keep message as latest line for quick display
            job.message = message

    def _set_progress(
        self,
        job: Job,
        *,
        current: int | None = None,
        total: int | None = None,
        label: str | None = None,
        percent: float | None = None,
    ) -> None:
        with self._lock:
            if job.cancel_requested:
                raise JobCancelledError("Job cancelled by user.")
            if current is not None:
                job.current = current
            if total is not None:
                job.total = total
            if label is not None:
                job.progress_label = label
            if percent is not None:
                job.progress = max(0.0, min(100.0, float(percent)))
            elif job.total > 0:
                job.progress = max(0.0, min(100.0, (job.current / job.total) * 100.0))

    def raise_if_cancelled(self, job: Job) -> None:
        with self._lock:
            cancelled = job.cancel_requested
        if cancelled:
            raise JobCancelledError("Job cancelled by user.")

    def run(self, job: Job, fn) -> Job:
        def target() -> None:
            job.status = "running"
            self._append_log(job, f"Starting {job.kind}...")
            try:
                self.raise_if_cancelled(job)
                result = fn(lambda msg: self._append_log(job, str(msg)))
                self.raise_if_cancelled(job)
                job.result = result if isinstance(result, dict) else {"value": result}
                job.status = "done"
                self._append_log(job, f"{job.kind} finished.")
            except JobCancelledError:
                job.status = "cancelled"
                job.error = None
                job.progress_label = "Cancelled"
                self._append_log(job, "Job cancelled by user.")
            except ClipperError as exc:
                job.status = "error"
                job.error = str(exc)
                self._append_log(job, f"Error: {exc}")
            except Exception as exc:  # pragma: no cover - defensive
                job.status = "error"
                job.error = f"{exc}\n{traceback.format_exc(limit=5)}"
                self._append_log(job, f"Unexpected error: {exc}")
                log.exception("Job %s failed", job.id)

        thread = threading.Thread(target=target, daemon=True, name=f"clipper-job-{job.id}")
        thread.start()
        return job


def create_app(settings: Settings | None = None):
    """Create the FastAPI app."""
    try:
        from fastapi import Body, FastAPI, HTTPException
        from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
    except ImportError as exc:  # pragma: no cover
        raise ClipperError(
            "The web UI dependencies are not installed. Run: pip install fastapi uvicorn"
        ) from exc

    settings = settings or load_settings()
    jobs = JobManager()
    ui_dir = Path(__file__).resolve().parent / "ui"

    app = FastAPI(title="Clipper", version="0.1.0")

    @app.exception_handler(ClipperError)
    async def _clipper_error(_, exc: ClipperError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.get("/", response_class=HTMLResponse)
    def index():
        index_path = ui_dir / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=500, detail="UI files are missing.")
        return HTMLResponse(index_path.read_text(encoding="utf-8"))

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/config")
    def config():
        return {
            "work_dir": str(settings.work_dir),
            "postiz_base_url": settings.postiz_base_url,
            "postiz_api_key_set": bool(settings.postiz_api_key),
            "pyannote_auth_token_set": bool(settings.pyannote_auth_token),
            "default_hashtags": settings.default_hashtags,
        }

    @app.get("/api/videos")
    def videos():
        return {"videos": list_manifests(settings.work_dir)}

    @app.get("/api/videos/{video_id}")
    def video_detail(video_id: str):
        try:
            manifest = load_manifest(settings.work_dir, video_id)
        except ManifestError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _manifest_payload(manifest)

    @app.get("/api/integrations")
    def integrations():
        try:
            api_key = settings.require_postiz_api_key()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        client = PostizClient(settings.postiz_base_url, api_key)
        items = client.list_integrations()
        return {"integrations": items}

    @app.get("/api/videos/{video_id}/clips/{index}/file")
    def clip_file(video_id: str, index: int):
        try:
            manifest = load_manifest(settings.work_dir, video_id)
            clip = manifest.get_clip(index)
        except ManifestError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        path = Path(str(clip.get("path") or ""))
        if not path.exists():
            raise HTTPException(status_code=404, detail="Clip file not found.")
        return FileResponse(path, media_type="video/mp4", filename=path.name)

    @app.get("/api/videos/{video_id}/source/file")
    def source_file(video_id: str):
        try:
            manifest = load_manifest(settings.work_dir, video_id)
        except ManifestError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        source = manifest.source
        if not source or not source.exists():
            raise HTTPException(status_code=404, detail="Source file not found.")
        return FileResponse(source, media_type="video/mp4", filename=source.name)

    @app.post("/api/jobs/download")
    def job_download(payload: dict[str, Any] = Body(default={})):  # noqa: B008
        url = str(payload.get("url") or "").strip()
        if not url:
            raise HTTPException(status_code=400, detail="url is required")
        opts = {
            "cookies_file": payload.get("cookies") or settings.ytdlp_cookies_file,
            "cookies_from_browser": payload.get("cookies_from_browser") or None,
            "max_height": int(payload.get("max_height") or 1080),
            "force": bool(payload.get("force")),
        }
        job = jobs.create("download")

        def work(note):
            note(f"Resolving/downloading {url}")
            jobs._set_progress(job, percent=1, label="Resolving URL...")

            def on_progress(info: dict[str, Any]) -> None:
                status = info.get("status")
                percent = info.get("percent")
                downloaded = info.get("downloaded_bytes") or 0
                total = info.get("total_bytes") or 0
                speed = (info.get("speed") or "").strip()
                eta = (info.get("eta") or "").strip()
                if status == "downloading":
                    label = "Downloading"
                    if total:
                        label = f"Downloading {downloaded / 1_048_576:.1f}/{total / 1_048_576:.1f} MB"
                    elif downloaded:
                        label = f"Downloading {downloaded / 1_048_576:.1f} MB"
                    if speed:
                        label += f" at {speed}"
                    if eta:
                        label += f" (ETA {eta})"
                    jobs._set_progress(job, percent=percent if percent is not None else None, label=label)
                elif status == "finished":
                    jobs._set_progress(job, percent=100, label="Download finished, processing file...")

            manifest = download(url, settings.work_dir, progress_callback=on_progress, **opts)
            job.video_id = manifest.data.get("video_id")
            jobs._set_progress(job, percent=100, label="Download complete")
            note(f"Downloaded: {manifest.source}")
            return {"video_id": manifest.data.get("video_id"), "manifest": _manifest_payload(manifest)}

        jobs.run(job, work)
        return job.to_dict()

    @app.post("/api/jobs/clip")
    def job_clip(payload: dict[str, Any] = Body(default={})):  # noqa: B008
        video_id = str(payload.get("video_id") or "").strip()
        if not video_id:
            raise HTTPException(status_code=400, detail="video_id is required")
        manifest = load_manifest(settings.work_dir, video_id)
        opts = {
            "limit": int(payload.get("max_clips") or 5),
            "min_duration": float(payload.get("min_duration") or 20),
            "max_duration": float(payload.get("max_duration") or 120),
            "target_duration": (float(payload["target_duration"]) if payload.get("target_duration") not in (None, "") else None),
            "vertical": bool(payload.get("vertical")),
            "pyannote_token": payload.get("pyannote_token") or settings.pyannote_auth_token,
            "force": bool(payload.get("force")),
            "model_size": payload.get("model_size") or None,
            "device": payload.get("device") or None,
            "language": payload.get("language") or None,
        }
        job = jobs.create("clip", video_id=manifest.data.get("video_id"))

        def work(note):
            note(f"Clipping {video_id} (this can take a while)...")
            jobs._set_progress(job, percent=1, label="Starting clip generation...")

            def on_progress(info: dict[str, Any]) -> None:
                jobs._set_progress(
                    job,
                    current=int(info.get("current") or 0),
                    total=int(info.get("total") or 0),
                    percent=info.get("percent"),
                    label=str(info.get("label") or ""),
                )
                if info.get("label"):
                    note(str(info["label"]))

            records = generate_clips(manifest, progress_callback=on_progress, **opts)
            manifest_reloaded = Manifest.load(manifest.video_dir)
            jobs._set_progress(job, current=len(records), total=len(records), percent=100, label=f"Rendered {len(records)} clip(s)")
            note(f"Rendered {len(records)} clip(s)")
            return {"video_id": manifest_reloaded.data.get("video_id"), "clips": _json_safe(records), "manifest": _manifest_payload(manifest_reloaded)}

        jobs.run(job, work)
        return job.to_dict()

    @app.post("/api/jobs/publish")
    def job_publish(payload: dict[str, Any] = Body(default={})):  # noqa: B008
        video_id = str(payload.get("video_id") or "").strip()
        if not video_id:
            raise HTTPException(status_code=400, detail="video_id is required")
        manifest = load_manifest(settings.work_dir, video_id)

        settings_file = payload.get("settings_file") or None
        overrides = payload.get("overrides")
        if isinstance(overrides, dict):
            # allow inline overrides object from the UI
            pass
        elif settings_file:
            overrides = load_overrides(str(settings_file))
        else:
            overrides = {}

        opts = {
            "platforms": payload.get("platforms") or None,
            "integration_ids": payload.get("integration_ids") or None,
            "select_all": bool(payload.get("select_all")),
            "include_disabled": bool(payload.get("include_disabled")),
            "post_type": payload.get("post_type") or "draft",
            "start": payload.get("start") or None,
            "interval_hours": float(payload.get("interval_hours") or 24),
            "limit": (int(payload["publish_limit"]) if payload.get("publish_limit") not in (None, "") else None),
            "hashtags": payload.get("hashtags") if payload.get("hashtags") is not None else settings.default_hashtags,
            "signature": payload.get("signature") or "",
            "overrides": overrides,
            "adjust": bool(payload.get("adjust")),
            "force": bool(payload.get("force")),
            "dry_run": bool(payload.get("dry_run")),
        }
        job = jobs.create("publish", video_id=manifest.data.get("video_id"))

        def work(note):
            note(f"Publishing {video_id}...")
            jobs._set_progress(job, percent=1, label="Preparing publish...")

            def on_progress(info: dict[str, Any]) -> None:
                jobs._set_progress(
                    job,
                    current=int(info.get("current") or 0),
                    total=int(info.get("total") or 0),
                    percent=info.get("percent"),
                    label=str(info.get("label") or ""),
                )
                if info.get("label"):
                    note(str(info["label"]))

            result = publish_clips(manifest, settings, progress_callback=on_progress, **opts)
            manifest_reloaded = Manifest.load(manifest.video_dir)
            jobs._set_progress(job, percent=100, label="Publish complete")
            note(
                f"Publish finished: {result.get('published', 0)} created, "
                f"{len(result.get('errors') or [])} error(s)"
            )
            return {"video_id": manifest_reloaded.data.get("video_id"), "publish": _json_safe(result), "manifest": _manifest_payload(manifest_reloaded)}

        jobs.run(job, work)
        return job.to_dict()

    @app.get("/api/jobs")
    def list_jobs():
        return {"jobs": jobs.list()}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return job.to_dict()

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        job = jobs.cancel(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return job.to_dict()

    return app


def serve(
    settings: Settings | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    reload: bool = False,
) -> None:
    """Run the web UI server."""
    try:
        import uvicorn
    except ImportError as exc:  # pragma: no cover
        raise ClipperError(
            "uvicorn is not installed. Run: pip install fastapi uvicorn"
        ) from exc

    if reload:
        # Reload mode requires an import string; uses default settings/env.
        uvicorn.run("clipper.web:create_app", factory=True, host=host, port=port, reload=reload)
        return

    app = create_app(settings)
    uvicorn.run(app, host=host, port=port, reload=False)
