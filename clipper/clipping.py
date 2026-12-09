"""Stage 2: find and render clips with ClipsAI.

ClipsAI is imported lazily so that the download and publish stages still work on
machines where the (heavy) ML stack is not installed.
"""

from __future__ import annotations

import logging
import warnings
from pathlib import Path
from typing import Any, Iterable

from .errors import ClipperError
from .manifest import Manifest
from .utils import clean_text, make_title, read_json, write_json

# Suppress pyannote's torchcodec not installed correctly warning.
# Users on PyTorch CPU or with incompatible torchcodec versions will see this
# and can use the audio preloading alternative instead.
warnings.filterwarnings(
    "ignore",
    message=".*torchcodec is not installed correctly.*",
    category=UserWarning,
)

log = logging.getLogger(__name__)

CROPS_VERSION = 1


class ClipError(ClipperError):
    """Raised when transcription, clip finding or rendering fails."""


def _require_clipsai() -> None:
    try:
        import clipsai  # noqa: F401
    except Exception as exc:  # pragma: no cover - environment dependent
        raise ClipError(
            "ClipsAI is not importable. Install the optional dependencies with "
            '`pip install -e ".[clips]"` (or `pip install -r requirements-clips.txt`) '
            f"and make sure ffmpeg is on PATH. Original error: {exc}"
        ) from exc


def _require_ffmpeg() -> None:
    import shutil

    if shutil.which("ffmpeg") is None:
        raise ClipError(
            "ffmpeg was not found on PATH. Install it (winget install Gyan.FFmpeg, "
            "brew install ffmpeg, or apt install ffmpeg) and reopen the terminal."
        )


def _patch_torch_load_for_trusted_models() -> None:
    """PyTorch>=2.6 defaults to weights_only=True, which breaks some pyannote/whisperx checkpoints."""
    try:
        import torch

        if getattr(torch.load, "_clipper_patched", False):
            return
        _orig_torch_load = torch.load

        def _torch_load_compat(*args, **kwargs):
            if kwargs.get("weights_only", False) is not False:
                kwargs["weights_only"] = False
            return _orig_torch_load(*args, **kwargs)

        _torch_load_compat._clipper_patched = True  # type: ignore[attr-defined]
        torch.load = _torch_load_compat  # type: ignore[assignment]
    except Exception:
        pass


def _overlap_ratio(left: Any, right: Any) -> float:
    left_start, left_end = float(left.start_time), float(left.end_time)
    right_start, right_end = float(right.start_time), float(right.end_time)
    intersection = max(0.0, min(left_end, right_end) - max(left_start, right_start))
    smaller = max(1e-9, min(left_end - left_start, right_end - right_start))
    return intersection / smaller


def select_clips(
    clips: Iterable[Any],
    *,
    limit: int = 5,
    target_duration: float | None = None,
) -> list[Any]:
    """Pick at most ``limit`` non-overlapping clips.

    ClipsAI emits overlapping candidates at several granularities (including the
    whole video when it is short enough). Ranking by closeness to
    ``target_duration`` and dropping heavily-overlapping candidates leaves a
    useful, chronological set.
    """

    if limit <= 0:
        return []
    candidates = [clip for clip in clips if float(clip.end_time) > float(clip.start_time)]
    if not candidates:
        return []

    target = float(target_duration) if target_duration else 60.0
    ranked = sorted(
        candidates,
        key=lambda clip: (
            abs((float(clip.end_time) - float(clip.start_time)) - target),
            float(clip.start_time),
        ),
    )

    chosen: list[Any] = []
    for candidate in ranked:
        if any(_overlap_ratio(candidate, existing) > 0.5 for existing in chosen):
            continue
        chosen.append(candidate)
        if len(chosen) >= limit:
            break

    return sorted(chosen, key=lambda clip: float(clip.start_time))


def _clip_text(transcription: Any, clip: Any) -> str:
    text = ""
    try:
        text = transcription.text[int(clip.start_char) : int(clip.end_char)]
    except Exception:
        text = ""
    if not text.strip():
        try:
            chars = transcription.get_char_info(
                float(clip.start_time), float(clip.end_time)
            )
            text = "".join(char.get("char", "") for char in chars)
        except Exception:
            text = ""
    return clean_text(text)


def _transcribe(
    video_dir: Path,
    source: Path,
    *,
    force: bool,
    model_size: str | None,
    device: str | None,
    language: str | None,
) -> Any:
    _patch_torch_load_for_trusted_models()
    from clipsai import Transcriber
    from clipsai.filesys.json_file import JSONFile
    from clipsai.transcribe.transcription import Transcription

    cache = video_dir / "transcription.json"
    if cache.exists() and not force:
        log.info("Using cached transcription: %s", cache.name)
        return Transcription(JSONFile(str(cache.resolve())))

    log.info("Transcribing with WhisperX (this can take a while)...")
    transcriber = Transcriber(model_size=model_size, device=device)
    transcription = transcriber.transcribe(
        audio_file_path=str(source.resolve()),
        iso6391_lang_code=language,
    )
    transcription.store_as_json_file(str(cache.resolve()))
    log.info("Transcription saved to %s", cache.name)
    return transcription


def _crops_from_dict(payload: dict[str, Any]) -> Any:
    from clipsai.resize.crops import Crops
    from clipsai.resize.segment import Segment

    segments = [
        Segment(
            speakers=list(segment.get("speakers") or []),
            start_time=float(segment["start_time"]),
            end_time=float(segment["end_time"]),
            x=int(segment["x"]),
            y=int(segment["y"]),
        )
        for segment in payload.get("segments", [])
    ]
    return Crops(
        original_width=int(payload["original_width"]),
        original_height=int(payload["original_height"]),
        crop_width=int(payload["crop_width"]),
        crop_height=int(payload["crop_height"]),
        segments=segments,
    )


def _load_or_compute_crops(
    video_dir: Path,
    source: Path,
    *,
    pyannote_token: str,
    force: bool,
) -> Any:
    import os

    if pyannote_token:
        # Ensure pyannote/huggingface_hub can access gated sub-models.
        os.environ.setdefault("HF_TOKEN", pyannote_token)
        os.environ.setdefault("HUGGINGFACE_HUB_TOKEN", pyannote_token)
        try:
            from huggingface_hub import login

            login(token=pyannote_token, add_to_git_credential=False)
        except Exception:
            pass

    _patch_torch_load_for_trusted_models()

    from clipsai import resize as resize_file

    cache = video_dir / "crops.json"
    if cache.exists() and not force:
        payload = read_json(cache)
        if (
            payload.get("version") == CROPS_VERSION
            and float(payload.get("source_mtime", -1)) == source.stat().st_mtime
            and payload.get("aspect_ratio") == "9:16"
        ):
            log.info("Using cached speaker/face crops: %s", cache.name)
            return _crops_from_dict(payload["crops"])

    log.info(
        "Detecting speakers and faces for vertical reframing "
        "(Pyannote + face detection; this is the slowest stage)..."
    )
    crops = resize_file(
        str(source.resolve()),
        pyannote_auth_token=pyannote_token,
        aspect_ratio=(9, 16),
    )
    write_json(
        cache,
        {
            "version": CROPS_VERSION,
            "source_mtime": source.stat().st_mtime,
            "aspect_ratio": "9:16",
            "crops": crops.to_dict(),
        },
    )
    return crops


def _segments_for_clip(crops: Any, clip: Any) -> list[dict[str, Any]]:
    """Intersect the video-wide crop segments with one clip and fill gaps.

    ``MediaEditor.resize_video`` concatenates the cropped segments, so any gap
    (for example a stretch without diarized speech) would shorten the clip. We
    fill gaps with the previous framing so the rendered clip keeps its duration.
    """

    clip_start, clip_end = float(clip.start_time), float(clip.end_time)
    kept: list[tuple[float, float, int, int]] = []
    for segment in crops.segments:
        start = max(clip_start, float(segment.start_time))
        end = min(clip_end, float(segment.end_time))
        if end - start > 0.05:
            kept.append((start, end, int(segment.x), int(segment.y)))
    kept.sort(key=lambda item: item[0])

    if not kept:
        center_x = max((int(crops.original_width) - int(crops.crop_width)) // 2, 0)
        center_y = max((int(crops.original_height) - int(crops.crop_height)) // 2, 0)
        return [
            {
                "x": center_x,
                "y": center_y,
                "start_time": clip_start,
                "end_time": clip_end,
            }
        ]

    segments: list[dict[str, Any]] = []
    cursor = clip_start
    for start, end, x, y in kept:
        start = max(start, cursor)
        if start > cursor + 0.05:
            if segments:
                fill_x, fill_y = segments[-1]["x"], segments[-1]["y"]
            else:
                fill_x, fill_y = x, y
            segments.append(
                {"x": fill_x, "y": fill_y, "start_time": cursor, "end_time": start}
            )
        if end > cursor + 0.05:
            segments.append({"x": x, "y": y, "start_time": start, "end_time": end})
            cursor = end

    if cursor < clip_end - 0.05 and segments:
        segments.append(
            {
                "x": segments[-1]["x"],
                "y": segments[-1]["y"],
                "start_time": cursor,
                "end_time": clip_end,
            }
        )

    # Merge contiguous segments that use the same framing.
    merged: list[dict[str, Any]] = []
    for segment in segments:
        if (
            merged
            and merged[-1]["x"] == segment["x"]
            and merged[-1]["y"] == segment["y"]
            and abs(merged[-1]["end_time"] - segment["start_time"]) < 0.05
        ):
            merged[-1]["end_time"] = segment["end_time"]
        else:
            merged.append(segment)
    return merged


def generate_clips(
    manifest: Manifest,
    *,
    limit: int = 5,
    min_duration: float = 20,
    max_duration: float = 120,
    target_duration: float | None = None,
    vertical: bool = False,
    pyannote_token: str | None = None,
    force: bool = False,
    model_size: str | None = None,
    device: str | None = None,
    language: str | None = None,
    progress_callback=None,
) -> list[dict[str, Any]]:
    """Transcribe, find clips, render them to ``<video_dir>/clips/`` and persist."""

    if limit <= 0:
        raise ClipError("--max-clips must be greater than zero.")
    if min_duration < 0:
        raise ClipError("--min-duration cannot be negative.")
    if max_duration <= min_duration:
        raise ClipError("--max-duration must be greater than --min-duration.")
    if vertical and not pyannote_token:
        raise ClipError(
            "--vertical needs a Pyannote token. Set PYANNOTE_AUTH_TOKEN in .env "
            "(see .env.example) and accept the terms at "
            "https://huggingface.co/pyannote/speaker-diarization-3.0."
        )

    source = manifest.source
    if not source or not source.exists():
        raise ClipError(
            f"Source video missing for {manifest.video_dir}. Re-run the download stage."
        )
    source = source.resolve()

    _require_clipsai()
    _require_ffmpeg()

    from clipsai import ClipFinder, MediaEditor, VideoFile

    video_dir = manifest.video_dir
    clips_dir = video_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    def _progress(phase: str, *, current: int = 0, total: int = 0, percent: float | None = None, label: str = "") -> None:
        if not progress_callback:
            return
        try:
            progress_callback(
                {
                    "phase": phase,
                    "current": current,
                    "total": total,
                    "percent": percent,
                    "label": label,
                }
            )
        except Exception:
            return

    _progress("transcribe", percent=None, label="Transcribing audio...")
    transcription = _transcribe(
        video_dir,
        source,
        force=force,
        model_size=model_size,
        device=device,
        language=language,
    )

    _progress("analyze", percent=None, label="Finding clip candidates...")
    log.info("Finding clips (min %.0fs, max %.0fs)...", min_duration, max_duration)
    finder = ClipFinder(
        min_clip_duration=int(round(min_duration)),
        max_clip_duration=int(round(max_duration)),
    )
    discovered = finder.find_clips(transcription=transcription)
    selected = select_clips(
        discovered,
        limit=limit,
        target_duration=target_duration,
    )
    if not selected:
        raise ClipError(
            "ClipsAI found no clips. The video may have no speech, or the "
            "min/max duration filters are too narrow."
        )
    log.info(
        "Selected %d clip(s) from %d candidate(s).",
        len(selected),
        len(discovered),
    )

    crops = None
    if vertical:
        _progress("reframe", percent=None, label="Computing vertical reframing crops...")
        crops = _load_or_compute_crops(
            video_dir,
            source,
            pyannote_token=pyannote_token or "",
            force=force,
        )

    editor = MediaEditor()
    from clipsai.media import audiovideo_file
    video_file = audiovideo_file.AudioVideoFile(str(source))
    previous = {int(clip.get("index", -1)): clip for clip in manifest.clips}

    records: list[dict[str, Any]] = []
    total_clips = len(selected)
    for index, clip in enumerate(selected, start=1):
        output = (clips_dir / f"clip_{index:03d}.mp4").resolve()
        text = _clip_text(transcription, clip)
        title = make_title(text, max_len=90, fallback=f"Clip {index}")

        _progress(
            "render",
            current=index - 1,
            total=total_clips,
            percent=20 + ((index - 1) / max(total_clips, 1)) * 75,
            label=f"Rendering clip {index}/{total_clips}...",
        )

        log.info(
            "Rendering clip %d/%d [%s - %s, %.1fs]%s",
            index,
            len(selected),
            _hms(clip.start_time),
            _hms(clip.end_time),
            float(clip.end_time) - float(clip.start_time),
            " (9:16)" if vertical else "",
        )

        rendered = output.exists() and not force
        if not rendered:
            if vertical:
                segments = _segments_for_clip(crops, clip)
                result = editor.resize_video(
                    original_video_file=video_file,
                    resized_video_file_path=str(output),
                    width=int(crops.crop_width),
                    height=int(crops.crop_height),
                    segments=segments,
                    video_codec="libx264",
                    audio_codec="aac",
                    crf="20",
                    preset="veryfast",
                )
            else:
                result = editor.trim(
                    video_file,
                    float(clip.start_time),
                    float(clip.end_time),
                    str(output),
                    video_codec="libx264",
                    audio_codec="aac",
                    crf="20",
                    preset="veryfast",
                )
            if result is None or not output.exists():
                raise ClipError(
                    f"ffmpeg failed while rendering clip {index}. Re-run with "
                    "--verbose to see the ffmpeg output."
                )
        else:
            log.info("Clip already rendered: %s", output.name)

        (clips_dir / f"clip_{index:03d}.txt").write_text(text + "\n", encoding="utf-8")

        record: dict[str, Any] = {
            "index": index,
            "path": str(output),
            "start_time": round(float(clip.start_time), 3),
            "end_time": round(float(clip.end_time), 3),
            "duration": round(float(clip.end_time) - float(clip.start_time), 3),
            "text": text,
            "title": title,
            "vertical": bool(vertical),
            "rendered_at": output.stat().st_mtime,
            "media": None,
            "posts": [],
        }

        old = previous.get(index)
        if (
            old
            and not force
            and rendered
            and old.get("path") == record["path"]
        ):
            record["media"] = old.get("media")
            record["posts"] = old.get("posts", [])

        records.append(record)
        if progress_callback:
            try:
                progress_callback(
                    {
                        "phase": "render",
                        "current": index,
                        "total": total_clips,
                        "percent": 20 + (index / max(total_clips, 1)) * 75,
                        "label": f"Rendered clip {index}/{total_clips}",
                    }
                )
            except Exception:
                pass

    if progress_callback:
        try:
            progress_callback({"phase": "done", "current": total_clips, "total": total_clips, "percent": 100, "label": f"Finished rendering {total_clips} clip(s)"})
        except Exception:
            pass
    manifest.set_clips(records)
    manifest.mark_stage("clip", "done")
    manifest.save()
    return records


def _hms(seconds: float) -> str:
    from .utils import format_hms

    return format_hms(seconds)
