from __future__ import annotations

from datetime import timezone

import pytest

from clipper.utils import (
    format_hms,
    isoformat_utc,
    make_title,
    parse_hashtags,
    parse_iso_datetime,
    truncate,
)


def test_parse_hashtags_normalizes_and_deduplicates():
    assert parse_hashtags("#shorts, podcast  #FYP #shorts") == [
        "#shorts",
        "#podcast",
        "#FYP",
    ]


def test_parse_hashtags_empty():
    assert parse_hashtags("") == []
    assert parse_hashtags(None) == []


def test_truncate_prefers_word_boundary_and_respects_limit():
    result = truncate("hello world this is a long sentence", 14)
    assert len(result) <= 14
    assert result.endswith("\u2026")
    assert "hello world" in result


def test_truncate_short_text_unchanged():
    assert truncate("short", 20) == "short"


def test_make_title_uses_first_sentence():
    assert make_title("This is the hook. Then more detail follows.") == "This is the hook"


def test_make_title_falls_back_when_empty():
    assert make_title("   ", fallback="Clip 3") == "Clip 3"


def test_make_title_truncates():
    title = make_title("word " * 100, max_len=20)
    assert len(title) <= 20


def test_parse_iso_datetime_assumes_utc_for_naive_values():
    parsed = parse_iso_datetime("2026-01-05T09:00:00")
    assert parsed.tzinfo == timezone.utc


def test_parse_iso_datetime_accepts_z():
    parsed = parse_iso_datetime("2026-01-05T09:00:00Z")
    assert parsed.hour == 9


def test_isoformat_utc_ends_with_z():
    assert isoformat_utc().endswith("Z")


def test_parse_iso_datetime_rejects_empty():
    with pytest.raises(ValueError):
        parse_iso_datetime("")


def test_format_hms():
    assert format_hms(3661) == "1:01:01"
    assert format_hms(-10) == "0:00:00"
