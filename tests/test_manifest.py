from __future__ import annotations

import pytest

from clipper.manifest import Manifest, ManifestError


def test_create_save_and_reload(tmp_path):
    manifest = Manifest.create(tmp_path / "vid", url="https://example.com/v", video_id="vid")
    assert manifest.path.exists()
    assert manifest.stage_done("download") is False

    source = tmp_path / "vid" / "source.mp4"
    source.write_bytes(b"fake")
    manifest.set_source(source, {"title": "A video"})

    reloaded = Manifest.load(tmp_path / "vid")
    assert reloaded.source == source.resolve()
    assert reloaded.metadata["title"] == "A video"
    assert reloaded.stage_done("download") is True


def test_clips_round_trip(tmp_path):
    manifest = Manifest.create(tmp_path / "vid", url="u", video_id="vid")
    manifest.set_clips([{"index": 1, "path": "clip.mp4"}])
    manifest.mark_stage("clip", "done")
    manifest.save()

    reloaded = Manifest.load(tmp_path / "vid")
    assert reloaded.clips == [{"index": 1, "path": "clip.mp4"}]
    assert reloaded.stage_done("clip")


def test_get_clip_missing_raises(tmp_path):
    manifest = Manifest.create(tmp_path / "vid", url="u", video_id="vid")
    with pytest.raises(ManifestError):
        manifest.get_clip(99)


def test_load_missing_raises(tmp_path):
    with pytest.raises(ManifestError, match="download stage"):
        Manifest.load(tmp_path / "nope")


def test_load_rejects_json_without_video_id(tmp_path):
    video_dir = tmp_path / "vid"
    video_dir.mkdir()
    (video_dir / "manifest.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ManifestError, match="not a clipper manifest"):
        Manifest.load(video_dir)


def test_create_is_idempotent(tmp_path):
    first = Manifest.create(tmp_path / "vid", url="u", video_id="vid")
    first.set_source(tmp_path / "vid" / "source.mp4", {})
    second = Manifest.create(tmp_path / "vid", url="u", video_id="vid")
    assert second.source == first.source
