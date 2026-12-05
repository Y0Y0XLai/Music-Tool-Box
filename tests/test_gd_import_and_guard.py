"""Unit tests for GD JSON import, high-res source priority, and variant-aware duplicate guard."""

from __future__ import annotations

import json
from pathlib import Path

from music_toolbox.duplicate_guard import (
    build_local_search_query,
    find_existing_duplicates,
    is_valid_embedded_tag,
    track_dedupe_key,
)
from music_toolbox.gd_import import (
    extract_netease_playlist_id,
    load_gd_export_file,
    parse_gd_export_payload,
)
from music_toolbox.matcher import select_best_audio_candidate, source_quality_priority
from music_toolbox.models import AudioQualityInfo, GDQueueItem, GDTrack


def _make_track(
    *,
    source: str,
    tid: str,
    name: str = "Starboy",
    artists: list[str] | None = None,
    bits: int = 24,
    sr: int = 48000,
    size: int = 50_000_000,
) -> GDTrack:
    return GDTrack(
        id=tid,
        name=name,
        artists=artists or ["The Weeknd"],
        album="Starboy",
        pic_id="p1",
        lyric_id=tid,
        source=source,
        audio_url=f"https://cdn.example/{source}/{tid}.flac",
        quality=AudioQualityInfo(
            is_flac=True,
            bits_per_sample=bits,
            sample_rate_hz=sr,
            channels=2,
            duration_sec=230.0,
            total_bytes=size,
            reported_br=999,
            extension=".flac",
        ),
    )


def test_source_quality_priority_tiebreaks_identical_specs() -> None:
    assert source_quality_priority("qobuz") > source_quality_priority("tidal")
    assert source_quality_priority("tidal") > source_quality_priority("joox")
    assert source_quality_priority("joox") == source_quality_priority("tencent")
    assert source_quality_priority("joox") > source_quality_priority("netease")

    ne = _make_track(source="netease", tid="ne1", bits=24, sr=48000, size=55_000_000)
    jx = _make_track(source="joox", tid="jx1", bits=24, sr=48000, size=52_000_000)
    td = _make_track(source="tidal", tid="td1", bits=24, sr=48000, size=51_000_000)
    qb = _make_track(source="qobuz", tid="qb1", bits=24, sr=48000, size=50_000_000)

    best = select_best_audio_candidate([ne, jx, td, qb], strict_24bit=True)
    assert best is not None and best.source == "qobuz"

    best_no_qb = select_best_audio_candidate([ne, jx, td], strict_24bit=True)
    assert best_no_qb is not None and best_no_qb.source == "tidal"

    ne_96 = _make_track(source="netease", tid="ne96", bits=24, sr=96000, size=90_000_000)
    best_sr = select_best_audio_candidate([qb, ne_96], strict_24bit=True)
    assert best_sr is not None and best_sr.id == "ne96"


def test_gd_import_parses_solara_and_playlist_json(tmp_path: Path) -> None:
    assert extract_netease_playlist_id("https://music.163.com/#/playlist?id=24381616") == "24381616"
    assert extract_netease_playlist_id("24381616") == "24381616"
    assert extract_netease_playlist_id("not-a-playlist") is None

    solara_cfg = {
        "version": 1,
        "playlists": [
            {
                "id": "pl_1",
                "name": "My Favorites",
                "tracks": [
                    {"id": "1001", "name": "群青", "artist": ["YOASOBI"], "album": "THE BOOK", "source": "netease", "pic_id": "p1"},
                    {"id": "1001", "name": "群青", "artist": ["YOASOBI"], "album": "THE BOOK", "source": "netease", "pic_id": "p1"},
                ],
            }
        ],
        "favorites": [
            {"song_id": "2002", "title": "Starboy", "artists": "The Weeknd / Daft Punk", "source": "qobuz"},
        ],
    }
    parsed = parse_gd_export_payload(solara_cfg)
    assert [(t.source, t.id, t.name) for t in parsed] == [
        ("netease", "1001", "群青"),
        ("qobuz", "2002", "Starboy"),
    ]
    assert parsed[1].artists == ["The Weeknd", "Daft Punk"]

    f = tmp_path / "gdmusic_config_2026.json"
    f.write_text(json.dumps(solara_cfg, ensure_ascii=False), encoding="utf-8")
    assert len(load_gd_export_file(f)) == 2


def test_local_tag_first_and_variant_aware_duplicate_guard(tmp_path: Path) -> None:
    assert is_valid_embedded_tag("群青") is True
    assert is_valid_embedded_tag("Track 01") is False
    assert is_valid_embedded_tag("www.example.com") is False

    dummy = tmp_path / "01_random_name.flac"
    fallback = lambda _p: ("fallback query", "FallbackArtist", "FallbackTitle")

    assert build_local_search_query(dummy, {"title": "群青", "artist": "YOASOBI"}, fallback) == (
        "YOASOBI 群青",
        "YOASOBI",
        "群青",
        "tags",
    )
    assert build_local_search_query(dummy, {"title": "Track 01", "artist": "Unknown"}, fallback) == (
        "fallback query",
        "FallbackArtist",
        "FallbackTitle",
        "filename",
    )

    assert track_dedupe_key("群青", ["YOASOBI"]) != track_dedupe_key("群青 (Live)", ["YOASOBI"])

    out_dir = tmp_path / "music"
    out_dir.mkdir()
    (out_dir / "YOASOBI - 群青.flac").write_bytes(b"fLaC")

    t_studio = _make_track(source="netease", tid="1", name="群青", artists=["YOASOBI"])
    t_live = _make_track(source="netease", tid="2", name="群青 (Live)", artists=["YOASOBI"])
    t_queued = _make_track(source="qobuz", tid="3", name="Starboy", artists=["The Weeknd"])

    dups = find_existing_duplicates(
        [t_studio, t_live, t_queued],
        output_dir=out_dir,
        queued_items=[GDQueueItem(track=t_queued, candidates=[t_queued])],
    )
    assert dups == {
        "netease:1": "資料夾已有同名曲",
        "qobuz:3": "已在佇列中",
    }
