from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

from clipper.clipping import _segments_for_clip, select_clips


@dataclass
class FakeClip:
    start_time: float
    end_time: float

    @property
    def duration(self) -> float:
        return self.end_time - self.start_time


def test_select_clips_drops_overlaps_and_keeps_chronological_order():
    clips = [
        FakeClip(0, 300),      # full media: worst score for a 60s target
        FakeClip(10, 70),      # exact target
        FakeClip(20, 80),      # overlaps the previous one heavily
        FakeClip(100, 160),    # exact target, no overlap
    ]
    chosen = select_clips(clips, limit=2, target_duration=60)
    assert [(clip.start_time, clip.end_time) for clip in chosen] == [
        (10, 70),
        (100, 160),
    ]


def test_select_clips_respects_limit():
    clips = [FakeClip(i * 100, i * 100 + 60) for i in range(5)]
    assert len(select_clips(clips, limit=3, target_duration=60)) == 3


def test_select_clips_zero_limit():
    assert select_clips([FakeClip(0, 60)], limit=0) == []


def test_select_clips_empty():
    assert select_clips([], limit=5) == []


def test_select_clips_uses_duration_closest_to_target():
    clips = [FakeClip(0, 30), FakeClip(100, 190)]
    chosen = select_clips(clips, limit=1, target_duration=80)
    assert chosen[0].start_time == 100


def test_segments_for_clip_fills_gaps_and_merges_adjacent():
    crops = SimpleNamespace(
        original_width=1920,
        original_height=1080,
        crop_width=608,
        crop_height=1080,
        segments=[
            SimpleNamespace(start_time=8.0, end_time=12.0, x=100, y=0),
            SimpleNamespace(start_time=14.0, end_time=20.0, x=100, y=0),
            SimpleNamespace(start_time=20.0, end_time=24.0, x=500, y=0),
        ],
    )
    clip = FakeClip(10.0, 22.0)
    segments = _segments_for_clip(crops, clip)

    assert segments[0]["start_time"] == 10.0
    assert segments[-1]["end_time"] == 22.0
    # The 12-14s gap is filled with the previous framing, then merged with the
    # following 14-20s segment because the position is identical.
    assert any(
        segment["x"] == 100
        and segment["start_time"] == 10.0
        and segment["end_time"] == 20.0
        for segment in segments
    )
    assert segments[-1]["x"] == 500
    for left, right in zip(segments, segments[1:]):
        assert abs(left["end_time"] - right["start_time"]) < 0.01


def test_segments_for_clip_falls_back_to_center_when_no_overlap():
    crops = SimpleNamespace(
        original_width=1920,
        original_height=1080,
        crop_width=608,
        crop_height=1080,
        segments=[],
    )
    segments = _segments_for_clip(crops, FakeClip(5.0, 20.0))
    assert len(segments) == 1
    assert segments[0]["x"] == (1920 - 608) // 2
    assert segments[0]["start_time"] == 5.0
    assert segments[0]["end_time"] == 20.0
