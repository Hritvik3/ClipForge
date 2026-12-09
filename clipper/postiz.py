"""Minimal Postiz Public API client.

Covers the endpoints this pipeline needs: list channels, upload media, check
upload status and create posts. Retries transient failures with backoff.
"""

from __future__ import annotations

import logging
import mimetypes
import time
from pathlib import Path
from typing import Any, Iterable

import requests

from .errors import ClipperError
from .post_builder import normalize_platform

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class PostizError(ClipperError):
    def __init__(self, message: str, *, status_code: int | None = None):
        self.status_code = status_code
        super().__init__(message)


class PostizClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: tuple[float, float] = (20.0, 180.0),
        max_retries: int = 3,
        session: requests.Session | None = None,
    ) -> None:
        if not api_key:
            raise PostizError("A Postiz API key is required.")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Authorization": api_key,
                "Accept": "application/json",
                "User-Agent": "clipper-pipeline/0.1.0",
            }
        )

    # --------------------------------------------------------------- transport

    def _request(
        self,
        method: str,
        path: str,
        *,
        timeout: tuple[float, float] | float | None = None,
        **kwargs: Any,
    ) -> Any:
        url = f"{self.base_url}{path}"
        last_error: str | None = None

        for attempt in range(self.max_retries + 1):
            try:
                response = self.session.request(
                    method,
                    url,
                    timeout=timeout or self.timeout,
                    **kwargs,
                )
            except requests.RequestException as exc:
                last_error = str(exc)
                if attempt < self.max_retries:
                    self._sleep(attempt)
                    continue
                raise PostizError(f"{method} {path} failed: {exc}") from exc

            if response.status_code in RETRYABLE_STATUS and attempt < self.max_retries:
                log.warning(
                    "Postiz responded %s on %s %s; retrying (%d/%d)...",
                    response.status_code,
                    method,
                    path,
                    attempt + 1,
                    self.max_retries,
                )
                self._sleep(attempt)
                continue

            if response.status_code >= 400:
                raise PostizError(
                    self._error_message(method, path, response),
                    status_code=response.status_code,
                )

            if response.status_code == 204 or not response.content:
                return None
            try:
                return response.json()
            except ValueError:
                return response.text

        raise PostizError(f"{method} {path} failed after retries: {last_error}")

    @staticmethod
    def _sleep(attempt: int) -> None:
        time.sleep(min(2**attempt, 30))

    @staticmethod
    def _error_message(method: str, path: str, response: requests.Response) -> str:
        body = (response.text or "").strip()
        if len(body) > 800:
            body = body[:800] + "..."
        hint = ""
        if response.status_code == 401:
            hint = " Check POSTIZ_API_KEY and POSTIZ_BASE_URL."
        elif response.status_code == 413:
            hint = " The file is too large for /posts; it must be uploaded via /upload first."
        elif response.status_code == 429:
            hint = " The create-post rate limit was exceeded; try again later."
        return f"Postiz {method} {path} returned {response.status_code}.{hint} {body}".strip()

    # ------------------------------------------------------------------ reads

    def list_integrations(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/integrations")
        if not isinstance(data, list):
            raise PostizError("Unexpected response from GET /integrations.")
        return data

    # ---------------------------------------------------------------- uploads

    def upload(self, file_path: str | Path, *, adjust: bool = False) -> dict[str, Any]:
        path = Path(file_path)
        if not path.exists():
            raise PostizError(f"Media file not found: {path}")

        mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        log.info("Uploading %s (%.1f MB)", path.name, path.stat().st_size / 1_048_576)
        with path.open("rb") as handle:
            media = self._request(
                "POST",
                "/upload",
                files={"file": (path.name, handle, mime_type)},
                data={"adjust": "true" if adjust else "false"},
                timeout=(30.0, 900.0),
            )

        if not isinstance(media, dict) or not media.get("id") or not media.get("path"):
            raise PostizError(f"Unexpected upload response: {media!r}")

        if media.get("status") == "processing":
            status = self.wait_for_media(media["id"])
            media = {**media, **status}
        return media

    def wait_for_media(
        self,
        media_id: str,
        *,
        timeout_seconds: float = 900.0,
        poll_seconds: float = 5.0,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_seconds
        while True:
            status = self._request("GET", f"/media/{media_id}/status")
            if not isinstance(status, dict):
                raise PostizError(f"Unexpected media status response: {status!r}")
            state = status.get("status")
            if state == "failed":
                raise PostizError(
                    f"Postiz could not process media {media_id}: "
                    f"{status.get('error') or 'unknown error'}"
                )
            if state == "ready":
                if status.get("warning"):
                    log.warning("Media %s adjusted with a warning: %s", media_id, status["warning"])
                return status
            if time.monotonic() >= deadline:
                raise PostizError(
                    f"Timed out waiting for Postiz to finish processing media {media_id}."
                )
            time.sleep(poll_seconds)

    # ------------------------------------------------------------------ write

    def create_posts(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        data = self._request("POST", "/posts", json=payload, timeout=(20.0, 300.0))
        if data is None:
            return []
        if not isinstance(data, list):
            raise PostizError(f"Unexpected response from POST /posts: {data!r}")
        return data


def select_integrations(
    integrations: Iterable[dict[str, Any]],
    *,
    platforms: Iterable[str] | None = None,
    integration_ids: Iterable[str] | None = None,
    include_disabled: bool = False,
    select_all: bool = False,
) -> list[dict[str, Any]]:
    """Resolve ``--platform`` / ``--integration-id`` flags against the API."""

    integrations = list(integrations)
    wanted_platforms = [normalize_platform(value) for value in (platforms or [])]
    wanted_ids = [str(value) for value in (integration_ids or [])]

    if not (wanted_platforms or wanted_ids or select_all):
        raise PostizError(
            "No channels selected. Pass --platform <name>, --integration-id <id>, or --all."
        )

    usable = [
        item for item in integrations if include_disabled or not item.get("disabled")
    ]

    if select_all:
        if not usable:
            raise PostizError("No connected channels found in this Postiz workspace.")
        return sorted(
            usable,
            key=lambda item: (item.get("identifier", ""), item.get("name", "")),
        )

    by_id = {str(item.get("id")): item for item in integrations}
    chosen: dict[str, dict[str, Any]] = {}

    for integration_id in wanted_ids:
        item = by_id.get(integration_id)
        if item is None:
            raise PostizError(
                f"Integration id {integration_id!r} was not found. Run "
                "`clipper integrations` to list connected channels."
            )
        if item.get("disabled") and not include_disabled:
            raise PostizError(
                f"Integration {integration_id} is disabled. Reconnect it in Postiz or "
                "pass --include-disabled."
            )
        chosen[str(item["id"])] = item

    known_platforms = sorted(
        {
            normalize_platform(item.get("identifier", ""))
            for item in integrations
            if item.get("identifier")
        }
    )
    for platform in wanted_platforms:
        matches = [
            item
            for item in usable
            if normalize_platform(item.get("identifier", "")) == platform
        ]
        if not matches:
            raise PostizError(
                f"No connected channel for platform {platform!r}. "
                f"Connected platforms: {', '.join(known_platforms) or 'none'}."
            )
        for item in matches:
            chosen[str(item["id"])] = item

    return sorted(chosen.values(), key=lambda item: (item.get("identifier", ""), item.get("name", "")))
