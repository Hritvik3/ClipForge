from __future__ import annotations

import pytest

from clipper.postiz import PostizError, select_integrations


INTEGRATIONS = [
    {"id": "x-1", "identifier": "x", "name": "Personal", "disabled": False},
    {"id": "x-2", "identifier": "x", "name": "Brand", "disabled": False},
    {"id": "tt-1", "identifier": "tiktok", "name": "TikTok", "disabled": False},
    {"id": "off-1", "identifier": "youtube", "name": "Old channel", "disabled": True},
]


def test_select_by_platform_includes_every_account():
    chosen = select_integrations(INTEGRATIONS, platforms=["x"])
    assert {item["id"] for item in chosen} == {"x-1", "x-2"}


def test_select_by_alias():
    chosen = select_integrations(INTEGRATIONS, platforms=["twitter"])
    assert {item["id"] for item in chosen} == {"x-1", "x-2"}


def test_select_by_integration_id():
    chosen = select_integrations(INTEGRATIONS, integration_ids=["tt-1"])
    assert [item["id"] for item in chosen] == ["tt-1"]


def test_select_combines_platform_and_id():
    chosen = select_integrations(
        INTEGRATIONS, platforms=["tiktok"], integration_ids=["x-1"]
    )
    assert {item["id"] for item in chosen} == {"x-1", "tt-1"}


def test_select_all_excludes_disabled():
    chosen = select_integrations(INTEGRATIONS, select_all=True)
    assert "off-1" not in {item["id"] for item in chosen}
    assert len(chosen) == 3


def test_select_all_can_include_disabled():
    chosen = select_integrations(INTEGRATIONS, select_all=True, include_disabled=True)
    assert "off-1" in {item["id"] for item in chosen}


def test_disabled_id_requires_flag():
    with pytest.raises(PostizError, match="disabled"):
        select_integrations(INTEGRATIONS, integration_ids=["off-1"])
    chosen = select_integrations(
        INTEGRATIONS, integration_ids=["off-1"], include_disabled=True
    )
    assert chosen[0]["id"] == "off-1"


def test_unknown_platform_mentions_connected_ones():
    with pytest.raises(PostizError, match="Connected platforms"):
        select_integrations(INTEGRATIONS, platforms=["myspace"])


def test_unknown_id():
    with pytest.raises(PostizError, match="not found"):
        select_integrations(INTEGRATIONS, integration_ids=["nope"])


def test_no_selection_is_an_error():
    with pytest.raises(PostizError, match="No channels selected"):
        select_integrations(INTEGRATIONS)


def test_platform_with_only_disabled_channel_reports_missing():
    integrations = [{"id": "yt", "identifier": "youtube", "name": "Old", "disabled": True}]
    with pytest.raises(PostizError, match="No connected channel"):
        select_integrations(integrations, platforms=["youtube"])
