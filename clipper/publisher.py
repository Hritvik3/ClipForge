"""Stage 3: upload rendered clips to Postiz and create posts."""

from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path
from typing import Any, Mapping

from .config import Settings
from .errors import ClipperError
from .manifest import Manifest
from .post_builder import (
    PlatformSettingsError,
    build_content,
    build_settings,
)
from .postiz import PostizClient, PostizError, select_integrations
from .utils import (
    isoformat_utc,
    make_title,
    parse_iso_datetime,
    utcnow,
)

log = logging.getLogger(__name__)

VALID_POST_TYPES = {"draft", "schedule", "now"}


class PublishError(ClipperError):
    """Raised when a publish run cannot be prepared or completed."""


def publish_clips(
    manifest: Manifest,
    app_settings: Settings,
    *,
    platforms: list[str] | None = None,
    integration_ids: list[str] | None = None,
    select_all: bool = False,
    include_disabled: bool = False,
    post_type: str = "draft",
    start: str | None = None,
    interval_hours: float = 24.0,
    limit: int | None = None,
    hashtags: str = "",
    signature: str = "",
    overrides: Mapping[str, Any] | None = None,
    adjust: bool = False,
    force: bool = False,
    dry_run: bool = False,
    progress_callback=None,
) -> dict[str, Any]:
    """Create Postiz posts for the clips in ``manifest``.

    One API request is made per clip (containing all selected channels), which
    keeps the pipeline far below Postiz's create-post rate limit.
    """

    if not manifest.clips:
        raise PublishError(
            "This video has no rendered clips yet. Run the clip stage first."
        )
    if post_type not in VALID_POST_TYPES:
        raise PublishError(
            f"--post-type must be one of {sorted(VALID_POST_TYPES)}, not {post_type!r}."
        )
    if interval_hours < 0:
        raise PublishError("--interval-hours cannot be negative.")
    if limit is not None and limit <= 0:
        raise PublishError("--publish-limit must be greater than zero.")

    try:
        api_key = app_settings.require_postiz_api_key()
    except ValueError as exc:
        raise PublishError(str(exc)) from exc

    try:
        base_date = _resolve_base_date(post_type, start)
    except ValueError as exc:
        raise PublishError(str(exc)) from exc

    client = PostizClient(app_settings.postiz_base_url, api_key)
    integrations = client.list_integrations()
    selected = select_integrations(
        integrations,
        platforms=platforms,
        integration_ids=integration_ids,
        include_disabled=include_disabled,
        select_all=select_all,
    )

    overrides = overrides or {}

    # Work out which (clip, channel) pairs still need a post. A dry run previews
    # everything, regardless of what was already published.
    eligible: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    skipped_clips = 0
    for clip in manifest.clips:
        posted = {
            str(post.get("integration"))
            for post in (clip.get("posts") or [])
            if post.get("integration")
        }
        pending = [
            integration
            for integration in selected
            if force or dry_run or str(integration["id"]) not in posted
        ]
        if pending:
            eligible.append((clip, pending))
        else:
            skipped_clips += 1

    plan = eligible[:limit] if limit is not None else eligible
    deferred_clips = len(eligible) - len(plan)

    if not plan:
        log.info("Every selected clip already has a post for the selected channels.")
        return {
            "published": 0,
            "skipped_clips": skipped_clips,
            "deferred_clips": 0,
            "errors": [],
            "plan": [],
            "previews": [],
            "post_type": post_type,
        }

    # Validate platform settings before uploading anything. This avoids a
    # half-published batch when, say, a Discord channel id was forgotten.
    settings_errors: list[str] = []
    for clip, pending in plan:
        title = clip.get("title") or make_title(clip.get("text", ""))
        for integration in pending:
            try:
                build_settings(
                    str(integration.get("identifier") or ""),
                    title=title,
                    integration_id=str(integration.get("id")),
                    overrides=overrides,
                )
            except PlatformSettingsError as exc:
                settings_errors.append(f"clip {clip.get('index')}: {exc}")
    if settings_errors:
        raise PublishError(
            "Cannot build Postiz payloads:\n\n" + "\n\n".join(settings_errors)
        )

    errors: list[str] = []
    previews: list[dict[str, Any]] = []
    published = 0
    total = len(plan)

    def _progress(phase: str, *, current: int = 0, total_items: int = 0, label: str = "") -> None:
        if not progress_callback:
            return
        try:
            total_items = total_items or total
            percent = (current / total_items * 100.0) if total_items else None
            progress_callback(
                {"phase": phase, "current": current, "total": total_items, "percent": percent, "label": label}
            )
        except Exception:
            return

    _progress("prepare", current=0, total_items=total, label=f"Publishing 0/{total} clip(s)...")

    for position, (clip, pending) in enumerate(plan):
        clip_index = clip.get("index")
        _progress(
            "publish",
            current=position,
            total_items=total,
            label=f"Publishing clip {clip_index} ({position + 1}/{total})...",
        )
        clip_path = Path(str(clip.get("path") or ""))
        if not clip_path.exists():
            errors.append(f"clip {clip_index}: rendered file is missing: {clip_path}")
            continue

        date = (
            utcnow()
            if post_type == "now"
            else base_date + timedelta(hours=interval_hours * position)
        )
        title = clip.get("title") or make_title(clip.get("text", ""))

        media = dict(clip.get("media") or {})
        rendered_at = float(clip.get("rendered_at") or clip_path.stat().st_mtime)
        stale_upload = (
            not media.get("id")
            or float(media.get("local_mtime", -1)) != rendered_at
        )

        if dry_run:
            if stale_upload:
                media = {"id": "<dry-run-media-id>", "path": str(clip_path)}
        elif force or stale_upload:
            try:
                media = client.upload(clip_path, adjust=adjust)
            except PostizError as exc:
                errors.append(f"clip {clip_index}: {exc}")
                continue
            media = dict(media)
            media["local_mtime"] = rendered_at
            clip["media"] = media
            manifest.save()

        posts = []
        for integration in pending:
            identifier = str(integration.get("identifier") or "")
            post_settings = build_settings(
                identifier,
                title=title,
                integration_id=str(integration.get("id")),
                overrides=overrides,
            )
            content = build_content(
                clip.get("text", ""),
                identifier=identifier,
                hashtags=hashtags,
                signature=signature,
            )
            posts.append(
                {
                    "integration": {"id": integration["id"]},
                    "value": [
                        {
                            "content": content,
                            "image": [
                                {"id": media["id"], "path": media["path"]}
                            ],
                        }
                    ],
                    "settings": post_settings,
                }
            )

        payload = {
            "type": post_type,
            "date": isoformat_utc(date),
            "shortLink": False,
            "tags": [],
            "posts": posts,
        }

        if dry_run:
            previews.append(payload)
            continue

        try:
            response = client.create_posts(payload)
        except PostizError as exc:
            errors.append(f"clip {clip_index}: {exc}")
            continue

        returned: dict[str, str] = {}
        for item in response:
            if not isinstance(item, dict):
                continue
            integration_id = item.get("integration") or item.get("integrationId")
            post_id = item.get("postId") or item.get("id")
            if integration_id and post_id:
                returned[str(integration_id)] = str(post_id)

        for integration in pending:
            integration_id = str(integration["id"])
            post_id = returned.get(integration_id)
            if not post_id:
                errors.append(
                    f"clip {clip_index} -> {integration.get('identifier')}: "
                    "Postiz returned no post id"
                )
                continue
            clip.setdefault("posts", []).append(
                {
                    "integration": integration_id,
                    "identifier": integration.get("identifier"),
                    "postId": post_id,
                    "date": isoformat_utc(date),
                    "type": post_type,
                    "mediaId": media.get("id"),
                }
            )
            published += 1

        manifest.save()
        _progress(
            "publish",
            current=position + 1,
            total_items=total,
            label=f"Finished clip {clip_index} ({position + 1}/{total})",
        )

    if not dry_run:
        manifest.mark_stage("publish", "partial" if errors else "done")
        manifest.save()

    _progress(
        "done",
        current=total,
        total_items=total,
        label=f"Publish complete: {published} post(s) created",
    )

    return {
        "published": published,
        "skipped_clips": skipped_clips,
        "deferred_clips": deferred_clips,
        "errors": errors,
        "plan": [
            {
                "clip": clip.get("index"),
                "integrations": [
                    {
                        "id": integration.get("id"),
                        "identifier": integration.get("identifier"),
                    }
                    for integration in pending
                ],
            }
            for clip, pending in plan
        ],
        "previews": previews,
        "post_type": post_type,
    }


def _resolve_base_date(post_type: str, start: str | None):
    if post_type == "now":
        return utcnow()
    if start:
        base = parse_iso_datetime(start)
        if post_type == "schedule" and base < utcnow():
            log.warning("The requested --start time is in the past; Postiz may publish immediately.")
        return base
    return utcnow() + timedelta(hours=1)
