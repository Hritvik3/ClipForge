"""Command line interface for the yt-dlp -> ClipsAI -> Postiz pipeline."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from .clipping import generate_clips
from .config import load_settings
from .downloader import download
from .errors import ClipperError
from .manifest import Manifest
from .pipeline import run_all
from .post_builder import load_overrides
from .postiz import PostizClient
from .publisher import publish_clips
from .utils import format_hms

log = logging.getLogger(__name__)


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def _non_negative_float(value: str) -> float:
    parsed = float(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("cannot be negative")
    return parsed


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--work-dir",
        metavar="DIR",
        default=None,
        help="Pipeline output directory (default: CLIPPER_WORK_DIR or ./work).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Redo cached work for the selected stage(s).",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show debug logging and full tracebacks.",
    )


def _add_download_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cookies",
        metavar="FILE",
        default=None,
        help="Netscape cookie file for yt-dlp (age-restricted / members-only videos).",
    )
    parser.add_argument(
        "--cookies-from-browser",
        metavar="BROWSER",
        default=None,
        help="Read cookies from a browser, e.g. chrome, firefox, edge.",
    )
    parser.add_argument(
        "--max-height",
        type=_positive_int,
        default=1080,
        help="Maximum downloaded video height (default: 1080).",
    )


def _add_clip_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--max-clips",
        type=_positive_int,
        default=5,
        help="Maximum number of clips to render (default: 5).",
    )
    parser.add_argument(
        "--min-duration",
        type=_non_negative_float,
        default=20.0,
        help="Minimum clip duration in seconds (default: 20).",
    )
    parser.add_argument(
        "--max-duration",
        type=float,
        default=120.0,
        help="Maximum clip duration in seconds (default: 120).",
    )
    parser.add_argument(
        "--target-duration",
        type=float,
        default=None,
        help="Preferred clip length used to rank candidates (default: 60s).",
    )
    parser.add_argument(
        "--vertical",
        action="store_true",
        help="Reframe clips to 9:16 with speaker tracking (requires PYANNOTE_AUTH_TOKEN).",
    )
    parser.add_argument(
        "--pyannote-token",
        default=None,
        help="Pyannote/Hugging Face token (default: PYANNOTE_AUTH_TOKEN).",
    )
    parser.add_argument(
        "--model-size",
        choices=["tiny", "base", "small", "medium", "large-v1", "large-v2"],
        default=None,
        help="WhisperX model size (default: auto; large-v2 on CUDA, tiny on CPU).",
    )
    parser.add_argument(
        "--device",
        choices=["cpu", "cuda"],
        default=None,
        help="Torch device for transcription and reframing (default: auto).",
    )
    parser.add_argument(
        "--language",
        metavar="ISO6391",
        default=None,
        help="Force a transcription language, e.g. en, es, de (default: auto-detect).",
    )


def _add_publish_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--platform",
        action="append",
        metavar="NAME",
        help="Publish to every connected channel of this platform; repeatable.",
    )
    parser.add_argument(
        "--integration-id",
        action="append",
        metavar="ID",
        help="Publish to one specific connected channel; repeatable.",
    )
    parser.add_argument(
        "--all",
        dest="select_all",
        action="store_true",
        help="Publish to every connected, enabled channel.",
    )
    parser.add_argument(
        "--include-disabled",
        action="store_true",
        help="Allow channels that are disabled in Postiz.",
    )
    parser.add_argument(
        "--post-type",
        choices=["draft", "schedule", "now"],
        default="draft",
        help="Create drafts (default), schedule posts, or publish immediately.",
    )
    parser.add_argument(
        "--start",
        metavar="ISO8601",
        default=None,
        help="First scheduled date, e.g. 2026-01-05T09:00:00Z (default: now + 1h).",
    )
    parser.add_argument(
        "--interval-hours",
        type=_non_negative_float,
        default=24.0,
        help="Hours between consecutive clips when scheduling (default: 24).",
    )
    parser.add_argument(
        "--publish-limit",
        type=_positive_int,
        default=None,
        help="Only publish the first N clips that still need a post.",
    )
    parser.add_argument(
        "--hashtags",
        default=None,
        help="Caption hashtags, e.g. \"#shorts #podcast\" (default: DEFAULT_HASHTAGS).",
    )
    parser.add_argument(
        "--signature",
        default="",
        help="Text appended to every caption, e.g. a credit or link.",
    )
    parser.add_argument(
        "--settings-file",
        metavar="FILE",
        default=None,
        help="JSON overrides for platform settings (see README).",
    )
    parser.add_argument(
        "--adjust",
        action="store_true",
        help="Ask Postiz to re-encode uploads to platform media limits.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the post payloads without uploading media or creating posts.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clipper",
        description=(
            "Download a long video with yt-dlp, cut clips with ClipsAI, then "
            "publish them through Postiz."
        ),
    )

    common = argparse.ArgumentParser(add_help=False)
    _add_common(common)

    download_options = argparse.ArgumentParser(add_help=False)
    _add_download_options(download_options)

    clip_options = argparse.ArgumentParser(add_help=False)
    _add_clip_options(clip_options)

    publish_options = argparse.ArgumentParser(add_help=False)
    _add_publish_options(publish_options)

    subparsers = parser.add_subparsers(dest="command", required=True)

    download_parser = subparsers.add_parser(
        "download",
        parents=[common, download_options],
        help="Download a video and create its manifest.",
        description="Stage 1: download a video with yt-dlp.",
    )
    download_parser.add_argument("url", help="Video URL supported by yt-dlp.")
    download_parser.set_defaults(func=cmd_download)

    clip_parser = subparsers.add_parser(
        "clip",
        parents=[common, clip_options],
        help="Transcribe a downloaded video and render clips.",
        description="Stage 2: transcribe and cut clips with ClipsAI.",
    )
    clip_parser.add_argument(
        "video",
        help="Video directory (or video id under --work-dir), or 'latest'.",
    )
    clip_parser.set_defaults(func=cmd_clip)

    publish_parser = subparsers.add_parser(
        "publish",
        parents=[common, publish_options],
        help="Upload rendered clips to Postiz and create posts.",
        description="Stage 3: upload clips to Postiz and create posts.",
    )
    publish_parser.add_argument(
        "video",
        help="Video directory (or video id under --work-dir), or 'latest'.",
    )
    publish_parser.set_defaults(func=cmd_publish)

    run_parser = subparsers.add_parser(
        "run",
        parents=[common, download_options, clip_options, publish_options],
        help="Run download, clip and publish in one command.",
        description=(
            "Run all stages. Publishing only happens when --platform, "
            "--integration-id or --all is provided."
        ),
    )
    run_parser.add_argument("url", help="Video URL supported by yt-dlp.")
    run_parser.set_defaults(func=cmd_run)

    integrations_parser = subparsers.add_parser(
        "integrations",
        parents=[common],
        help="List connected Postiz channels.",
        description="List Postiz integrations (channels) so you can pick ids/platforms.",
    )
    integrations_parser.add_argument(
        "--json",
        action="store_true",
        help="Print the raw JSON response.",
    )
    integrations_parser.set_defaults(func=cmd_integrations)

    ui_parser = subparsers.add_parser(
        "ui",
        parents=[common],
        help="Launch the local web UI.",
        description="Start a local web interface for downloading, clipping and publishing.",
    )
    ui_parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1).")
    ui_parser.add_argument("--port", type=_positive_int, default=8765, help="Port to bind (default: 8765).")
    ui_parser.add_argument("--reload", action="store_true", help="Auto-reload on code changes (dev).")
    ui_parser.set_defaults(func=cmd_ui)

    return parser


# --------------------------------------------------------------------- commands


def cmd_download(args: argparse.Namespace) -> int:
    settings = load_settings(args.work_dir)
    manifest = download(
        args.url,
        settings.work_dir,
        cookies_file=args.cookies or settings.ytdlp_cookies_file,
        cookies_from_browser=args.cookies_from_browser,
        max_height=args.max_height,
        force=args.force,
    )
    print(f"Source:   {manifest.source}")
    print(f"Work dir: {manifest.video_dir}")
    return 0


def cmd_clip(args: argparse.Namespace) -> int:
    settings = load_settings(args.work_dir)
    manifest = _resolve_manifest(args.video, settings.work_dir)
    records = generate_clips(
        manifest,
        limit=args.max_clips,
        min_duration=args.min_duration,
        max_duration=args.max_duration,
        target_duration=args.target_duration,
        vertical=args.vertical,
        pyannote_token=args.pyannote_token or settings.pyannote_auth_token,
        force=args.force,
        model_size=args.model_size,
        device=args.device,
        language=args.language,
    )
    _print_clips(manifest, records)
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    settings = load_settings(args.work_dir)
    manifest = _resolve_manifest(args.video, settings.work_dir)
    result = _publish_from_args(manifest, settings, args)
    return _report_publish(result, dry_run=args.dry_run)


def cmd_run(args: argparse.Namespace) -> int:
    settings = load_settings(args.work_dir)

    publish_options: dict[str, Any] | None = None
    if args.select_all or args.platform or args.integration_id:
        publish_options = _publish_kwargs(settings, args)

    manifest, result = run_all(
        settings,
        args.url,
        download_options={
            "cookies_file": args.cookies or settings.ytdlp_cookies_file,
            "cookies_from_browser": args.cookies_from_browser,
            "max_height": args.max_height,
            "force": args.force,
        },
        clip_options={
            "limit": args.max_clips,
            "min_duration": args.min_duration,
            "max_duration": args.max_duration,
            "target_duration": args.target_duration,
            "vertical": args.vertical,
            "pyannote_token": args.pyannote_token or settings.pyannote_auth_token,
            "force": args.force,
            "model_size": args.model_size,
            "device": args.device,
            "language": args.language,
        },
        publish_options=publish_options,
    )

    _print_clips(manifest, manifest.clips)
    if result is None:
        log.info(
            "No channels selected; stopping after clipping. Use --platform, "
            "--integration-id or --all to publish."
        )
        return 0
    return _report_publish(result, dry_run=args.dry_run)


def cmd_integrations(args: argparse.Namespace) -> int:
    settings = load_settings(args.work_dir)
    try:
        api_key = settings.require_postiz_api_key()
    except ValueError as exc:
        raise ClipperError(str(exc)) from exc

    client = PostizClient(settings.postiz_base_url, api_key)
    integrations = client.list_integrations()

    if args.json:
        print(json.dumps(integrations, indent=2, ensure_ascii=False))
        return 0

    if not integrations:
        print("No channels are connected in this Postiz workspace.")
        return 0

    rows = sorted(
        integrations,
        key=lambda item: (item.get("identifier", ""), item.get("name", "")),
    )
    print(f"{'ID':<28} {'PLATFORM':<22} {'NAME':<28} {'PROFILE':<20} STATUS")
    for item in rows:
        print(
            f"{str(item.get('id', '')):<28} "
            f"{str(item.get('identifier', '')):<22} "
            f"{str(item.get('name', ''))[:27]:<28} "
            f"{str(item.get('profile', '') or '-'):<20} "
            f"{'disabled' if item.get('disabled') else 'active'}"
        )
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    from .web import serve

    settings = load_settings(args.work_dir)
    url = f"http://{args.host}:{args.port}"
    print(f"Clipper UI running at {url}")
    print("Press Ctrl+C to stop.")
    serve(settings, host=args.host, port=args.port, reload=bool(args.reload))
    return 0


# ---------------------------------------------------------------------- helpers


def _publish_kwargs(settings, args: argparse.Namespace) -> dict[str, Any]:
    overrides = load_overrides(args.settings_file)
    hashtags = args.hashtags if args.hashtags is not None else settings.default_hashtags
    return {
        "platforms": args.platform,
        "integration_ids": args.integration_id,
        "select_all": args.select_all,
        "include_disabled": args.include_disabled,
        "post_type": args.post_type,
        "start": args.start,
        "interval_hours": args.interval_hours,
        "limit": args.publish_limit,
        "hashtags": hashtags,
        "signature": args.signature,
        "overrides": overrides,
        "adjust": args.adjust,
        "force": args.force,
        "dry_run": args.dry_run,
    }


def _publish_from_args(
    manifest: Manifest, settings, args: argparse.Namespace
) -> dict[str, Any]:
    return publish_clips(manifest, settings, **_publish_kwargs(settings, args))


def _report_publish(result: dict[str, Any], *, dry_run: bool) -> int:
    if dry_run:
        print(f"# Dry run: {len(result['previews'])} post payload(s)")
        for payload in result["previews"]:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        log.info("No media was uploaded and no posts were created.")
        return 0

    print(f"Created {result['published']} post(s).")
    if result.get("skipped_clips"):
        print(f"Skipped {result['skipped_clips']} clip(s) that were already posted.")
    if result.get("deferred_clips"):
        print(
            f"Deferred {result['deferred_clips']} clip(s) due to --publish-limit; "
            "run publish again to continue."
        )
    if result["errors"]:
        for error in result["errors"]:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


def _resolve_manifest(target: str, work_dir: str | Path) -> Manifest:
    work_dir = Path(work_dir)

    if target == "latest":
        candidates = [
            directory
            for directory in work_dir.iterdir()
            if directory.is_dir() and (directory / "manifest.json").exists()
        ] if work_dir.exists() else []
        if not candidates:
            raise ClipperError(f"No manifests found under {work_dir}. Run download first.")
        latest = max(candidates, key=lambda directory: (directory / "manifest.json").stat().st_mtime)
        return Manifest.load(latest)

    path = Path(target)
    if path.is_file() and path.name == "manifest.json":
        path = path.parent
    if path.is_dir() and (path / "manifest.json").exists():
        return Manifest.load(path)
    if (work_dir / target / "manifest.json").exists():
        return Manifest.load(work_dir / target)

    raise ClipperError(
        f"Could not find a video for {target!r}. Pass a video directory, a video id "
        f"under {work_dir}, or 'latest'."
    )


def _print_clips(manifest: Manifest, clips: list[dict[str, Any]]) -> None:
    print(f"Video: {manifest.data.get('metadata', {}).get('title') or manifest.data.get('video_id')}")
    print(f"Dir:   {manifest.video_dir}")
    print(f"Clips: {len(clips)}")
    for clip in clips:
        print(
            f"  [{clip.get('index')}] "
            f"{format_hms(float(clip.get('start_time', 0)))} - "
            f"{format_hms(float(clip.get('end_time', 0)))} "
            f"({float(clip.get('duration', 0)):.1f}s)  "
            f"{clip.get('title', '')}"
        )
        print(f"       {clip.get('path')}")


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(levelname)s %(message)s" if verbose else "%(message)s",
        stream=sys.stderr,
    )
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _configure_logging(getattr(args, "verbose", False))

    try:
        return int(args.func(args) or 0)
    except ClipperError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except Exception as exc:  # pragma: no cover - last-resort UX
        if getattr(args, "verbose", False):
            raise
        log.error("Unexpected error: %s", exc)
        log.debug("Traceback:", exc_info=True)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
