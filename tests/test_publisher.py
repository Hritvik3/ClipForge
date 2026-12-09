from __future__ import annotations

import pytest

from clipper.config import Settings
from clipper.manifest import Manifest
from clipper.postiz import PostizError
from clipper.publisher import PublishError, publish_clips


INTEGRATIONS = [
    {"id": "x-1", "identifier": "x", "name": "Personal", "disabled": False},
    {"id": "tt-1", "identifier": "tiktok", "name": "TikTok", "disabled": False},
]


class FakePostizClient:
    """Stand-in for :class:`clipper.postiz.PostizClient` used by the tests."""

    instances: list["FakePostizClient"] = []
    integrations = INTEGRATIONS
    upload_error: PostizError | None = None
    create_error: PostizError | None = None

    def __init__(self, base_url: str, api_key: str) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.uploads: list = []
        self.created: list[dict] = []
        FakePostizClient.instances.append(self)

    def list_integrations(self) -> list[dict]:
        return list(self.integrations)

    def upload(self, path, *, adjust: bool = False) -> dict:
        if self.upload_error:
            raise self.upload_error
        self.uploads.append((path, adjust))
        return {"id": f"media-{len(self.uploads)}", "path": f"https://cdn.test/{path.name}"}

    def create_posts(self, payload: dict) -> list[dict]:
        if self.create_error:
            raise self.create_error
        self.created.append(payload)
        return [
            {
                "postId": f"post-{len(self.created)}-{position}",
                "integration": post["integration"]["id"],
            }
            for position, post in enumerate(payload["posts"])
        ]


@pytest.fixture(autouse=True)
def fake_client(monkeypatch):
    FakePostizClient.instances = []
    FakePostizClient.upload_error = None
    FakePostizClient.create_error = None
    monkeypatch.setattr("clipper.publisher.PostizClient", FakePostizClient)
    return FakePostizClient


@pytest.fixture
def settings(tmp_path):
    return Settings(
        work_dir=tmp_path,
        postiz_api_key="test-key",
        postiz_base_url="https://postiz.test/api/public/v1",
    )


@pytest.fixture
def manifest(tmp_path):
    video_dir = tmp_path / "video-1"
    video_dir.mkdir()
    manifest = Manifest.create(video_dir, url="https://example.com/v", video_id="video-1")
    clips = []
    for index in range(2):
        clip_path = video_dir / f"clip-{index}.mp4"
        clip_path.write_bytes(b"fake mp4")
        clips.append(
            {
                "index": index,
                "path": str(clip_path),
                "start_time": index * 60.0,
                "end_time": index * 60.0 + 30.0,
                "duration": 30.0,
                "title": f"Clip {index}",
                "text": f"This is clip number {index}.",
            }
        )
    manifest.set_clips(clips)
    manifest.save()
    return manifest


def test_dry_run_returns_previews_without_uploading(manifest, settings):
    result = publish_clips(
        manifest,
        settings,
        integration_ids=["x-1", "tt-1"],
        dry_run=True,
        hashtags="#shorts",
    )

    client = FakePostizClient.instances[0]
    assert client.uploads == []
    assert client.created == []
    assert len(result["previews"]) == 2
    assert result["published"] == 0

    payload = result["previews"][0]
    assert payload["type"] == "draft"
    assert len(payload["posts"]) == 2
    assert payload["posts"][0]["value"][0]["image"][0]["id"] == "<dry-run-media-id>"
    assert "#shorts" in payload["posts"][0]["value"][0]["content"]
    assert manifest.clips[0].get("posts") in (None, [])


def test_publish_uploads_once_and_records_posts(manifest, settings):
    result = publish_clips(
        manifest,
        settings,
        integration_ids=["x-1", "tt-1"],
        post_type="schedule",
        start="2026-01-05T09:00:00Z",
        interval_hours=2.0,
    )

    client = FakePostizClient.instances[0]
    assert len(client.uploads) == 2
    assert len(client.created) == 2
    assert result["published"] == 4
    assert result["errors"] == []

    first = manifest.clips[0]
    assert first["media"]["id"] == "media-1"
    assert [post["postId"] for post in first["posts"]] == ["post-1-0", "post-1-1"]
    assert {post["integration"] for post in first["posts"]} == {"x-1", "tt-1"}
    assert manifest.stage_status("publish") == "done"

    first_date = client.created[0]["date"]
    second_date = client.created[1]["date"]
    assert first_date == "2026-01-05T09:00:00Z"
    assert second_date == "2026-01-05T11:00:00Z"


def test_already_published_channel_is_skipped(manifest, settings):
    manifest.clips[0]["posts"] = [
        {"integration": "x-1", "postId": "existing", "type": "draft"}
    ]

    result = publish_clips(manifest, settings, integration_ids=["x-1"])

    client = FakePostizClient.instances[0]
    assert len(client.created) == 1
    assert result["published"] == 1
    assert result["skipped_clips"] == 1


def test_publish_limit_defers_remaining_clips(manifest, settings):
    result = publish_clips(manifest, settings, integration_ids=["x-1"], limit=1)

    assert result["published"] == 1
    assert result["skipped_clips"] == 0
    assert result["deferred_clips"] == 1
    assert len(FakePostizClient.instances[0].created) == 1


def test_force_republishes_even_with_existing_posts(manifest, settings):
    manifest.clips[0]["posts"] = [
        {"integration": "x-1", "postId": "existing", "type": "draft"}
    ]

    result = publish_clips(manifest, settings, integration_ids=["x-1"], force=True)

    assert result["published"] == 2
    assert len(FakePostizClient.instances[0].created) == 2


def test_upload_failure_is_reported_and_stage_is_partial(manifest, settings):
    FakePostizClient.upload_error = PostizError("upload failed")

    result = publish_clips(manifest, settings, integration_ids=["x-1"])

    assert result["published"] == 0
    assert len(result["errors"]) == 2
    assert "upload failed" in result["errors"][0]
    assert manifest.stage_status("publish") == "partial"


def test_create_post_failure_is_reported(manifest, settings):
    FakePostizClient.create_error = PostizError("rate limited")

    result = publish_clips(manifest, settings, integration_ids=["x-1"])

    assert result["published"] == 0
    assert any("rate limited" in error for error in result["errors"])


def test_missing_required_settings_aborts_before_upload(manifest, settings):
    integrations = INTEGRATIONS + [
        {"id": "discord-1", "identifier": "discord", "name": "Server", "disabled": False}
    ]
    FakePostizClient.integrations = integrations

    with pytest.raises(PublishError, match="Missing Postiz settings"):
        publish_clips(manifest, settings, integration_ids=["discord-1"])

    client = FakePostizClient.instances[0]
    assert client.uploads == []
    assert client.created == []


def test_dry_run_ignores_missing_media_and_does_not_mark_stage(manifest, settings):
    publish_clips(manifest, settings, integration_ids=["x-1"], dry_run=True)
    assert manifest.stage_status("publish") is None


def test_no_clips_raises(settings, tmp_path):
    manifest = Manifest.create(tmp_path, url="https://example.com/v", video_id="empty")
    with pytest.raises(PublishError, match="no rendered clips"):
        publish_clips(manifest, settings, integration_ids=["x-1"])
