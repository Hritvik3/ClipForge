from __future__ import annotations

import json

import pytest

from clipper.post_builder import (
    PlatformSettingsError,
    build_content,
    build_settings,
    load_overrides,
    normalize_platform,
)


def test_normalize_platform_aliases():
    assert normalize_platform("Twitter") == "x"
    assert normalize_platform("IG") == "instagram"
    assert normalize_platform("YouTube") == "youtube"


def test_x_settings_default():
    settings = build_settings("x", title="A clip")
    assert settings["__type"] == "x"
    assert settings["who_can_reply_post"] == "everyone"


def test_youtube_settings_fill_title_and_visibility():
    settings = build_settings("youtube", title="A very " * 40)
    assert settings["__type"] == "youtube"
    assert settings["type"] == "public"
    assert len(settings["title"]) <= 100


def test_tiktok_defaults_are_complete():
    settings = build_settings("tiktok", title="TikTok clip")
    for field in (
        "privacy_level",
        "duet",
        "stitch",
        "comment",
        "autoAddMusic",
        "brand_content_toggle",
        "brand_organic_toggle",
        "content_posting_method",
    ):
        assert field in settings
    assert settings["content_posting_method"] == "DIRECT_POST"


def test_platform_override_wins_over_default():
    settings = build_settings(
        "tiktok",
        title="Clip",
        overrides={"tiktok": {"privacy_level": "SELF_ONLY"}},
    )
    assert settings["privacy_level"] == "SELF_ONLY"


def test_integration_override_wins_over_platform_override():
    settings = build_settings(
        "youtube",
        title="Clip",
        integration_id="channel-1",
        overrides={
            "youtube": {"type": "unlisted"},
            "channel-1": {"type": "private"},
        },
    )
    assert settings["type"] == "private"


def test_missing_required_settings_raise_with_fields():
    with pytest.raises(PlatformSettingsError) as excinfo:
        build_settings("discord", title="Clip", integration_id="discord-1")
    assert "channel" in str(excinfo.value)
    assert "discord-1" in str(excinfo.value)


def test_required_settings_can_be_supplied():
    settings = build_settings(
        "discord",
        title="Clip",
        overrides={"discord": {"channel": "123"}},
    )
    assert settings["channel"] == "123"


def test_build_content_includes_tags_and_signature_within_limit():
    content = build_content(
        "word " * 200,
        identifier="x",
        hashtags="#shorts, #podcast",
        signature="Full episode: https://example.com",
    )
    assert len(content) <= 280
    assert "#shorts" in content
    assert "#podcast" in content


def test_build_content_keeps_short_text():
    content = build_content("Just a short clip.", identifier="bluesky")
    assert content == "Just a short clip."


def test_unknown_platform_gets_default_limit():
    content = build_content("hello", identifier="something-new")
    assert content == "hello"


def test_load_overrides_valid(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"tiktok": {"privacy_level": "SELF_ONLY"}}), encoding="utf-8")
    assert load_overrides(str(path))["tiktok"]["privacy_level"] == "SELF_ONLY"


def test_load_overrides_missing_file(tmp_path):
    with pytest.raises(Exception, match="not found"):
        load_overrides(str(tmp_path / "missing.json"))


def test_load_overrides_invalid_json(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{nope", encoding="utf-8")
    with pytest.raises(Exception, match="not valid JSON"):
        load_overrides(str(path))


def test_load_overrides_requires_object(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(Exception, match="JSON object"):
        load_overrides(str(path))
