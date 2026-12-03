"""Tests for song matching, variant rejection, cross-source grouping, and quality selection."""

from __future__ import annotations

from music_toolbox.matcher import (
    is_same_song,
    normalize_compact,
    score_gd_candidate,
    select_best_audio_candidate,
    strip_benign_edition,
)
from music_toolbox.models import AudioQualityInfo, GDTrack


def _track(
    *,
    source: str = "netease",
    tid: str = "1",
    name: str,
    artists: list[str],
    album: str = "",
    bits: int | None = None,
    sr: int | None = None,
    size: int | None = None,
    dur: float | None = None,
) -> GDTrack:
    q = (
        AudioQualityInfo(
            is_flac=(bits is not None),
            bits_per_sample=bits,
            sample_rate_hz=sr,
            channels=2,
            duration_sec=dur,
            total_bytes=size,
            reported_br=999 if bits == 24 else 916,
            extension=".flac",
        )
        if (bits is not None or dur is not None)
        else None
    )
    return GDTrack(
        id=tid,
        name=name,
        artists=artists,
        album=album,
        pic_id="p1",
        lyric_id=tid,
        source=source,
        audio_url=f"https://cdn/{source}/{tid}.flac" if q else "",
        quality=q,
    )


def test_normalization_handles_spacing_and_cjk_variants() -> None:
    assert normalize_compact("star boy") == normalize_compact("Starboy")
    assert normalize_compact("羣青") == normalize_compact("群青")
    assert strip_benign_edition("Save Your Tears (Explicit)") == "save your tears"
    assert strip_benign_edition("Save Your Tears (Remix)") == "save your tears (remix)"


def test_variant_penalty_prevents_remix_or_live_from_winning() -> None:
    studio = _track(name="Save Your Tears (Explicit)", artists=["The Weeknd"], album="After Hours")
    remix = _track(name="Save Your Tears (Remix)", artists=["The Weeknd", "Ariana Grande"], album="Save Your Tears (Remix)")
    live = _track(name="群青 (YOASOBI 5th ANNIVERSARY DOME LIVE 2024)", artists=["YOASOBI"], album="TOKYO DOME")
    gunjo = _track(name="群青", artists=["YOASOBI"], album="羣青")

    s_score, s_pen = score_gd_candidate("save your tears", studio)
    r_score, r_pen = score_gd_candidate("save your tears", remix)
    assert s_pen is False
    assert r_pen is True
    assert s_score > r_score + 35

    g_score, g_pen = score_gd_candidate("群青", gunjo)
    l_score, l_pen = score_gd_candidate("群青", live)
    assert g_pen is False
    assert l_pen is True
    assert g_score > l_score + 35

    # When user explicitly queries a remix, no variant penalty is applied
    _, explicit_remix_pen = score_gd_candidate("save your tears remix", remix)
    assert explicit_remix_pen is False


def test_is_same_song_cross_source_and_variant_guard() -> None:
    ne_starboy = _track(source="netease", tid="431610014", name="Starboy", artists=["The Weeknd", "Daft Punk"], dur=230.45)
    jx_starboy = _track(source="joox", tid="AFn", name="Starboy (Explicit)", artists=["The Weeknd", "Daft Punk"], dur=230.46)
    jx_live = _track(source="joox", tid="live1", name="Starboy (Live)", artists=["The Weeknd"], dur=230.50)
    other_dur = _track(source="joox", tid="short", name="Starboy", artists=["The Weeknd", "Daft Punk"], dur=180.0)

    assert is_same_song(ne_starboy, jx_starboy) is True
    assert is_same_song(ne_starboy, jx_live) is False
    assert is_same_song(ne_starboy, other_dur) is False


def test_select_best_prefers_24bit_then_sample_rate_then_largest_size() -> None:
    ne_16 = _track(source="netease", tid="1", name="Starboy", artists=["The Weeknd"], bits=16, sr=44100, size=26_000_000)
    jx_24_44 = _track(source="joox", tid="2", name="Starboy (Explicit)", artists=["The Weeknd"], bits=24, sr=44100, size=47_000_000)
    jx_24_48_bigger = _track(source="joox", tid="3", name="Starboy", artists=["The Weeknd"], bits=24, sr=48000, size=58_000_000)

    best = select_best_audio_candidate([ne_16, jx_24_44], strict_24bit=False)
    assert best is not None and best.id == "2"

    best_sr = select_best_audio_candidate([jx_24_44, jx_24_48_bigger], strict_24bit=True)
    assert best_sr is not None and best_sr.id == "3"

    # Strict 24-bit rejects 16-bit only candidates
    assert select_best_audio_candidate([ne_16], strict_24bit=True) is None


def test_reversed_multi_artist_and_nightcore_fanzi_variants() -> None:
    love_me = _track(name="Love Me Harder", artists=["The Weeknd", "Ariana Grande"], album="My Everything")
    s_rev, pen_rev = score_gd_candidate(
        "Ariana Grande, The Weeknd Love Me Harder",
        love_me,
        expected_artist="Ariana Grande, The Weeknd",
        expected_title="Love Me Harder",
    )
    assert pen_rev is False
    assert s_rev >= 100.0

    breathe_nc = _track(name="breathe (nightcore)", artists=["Nightcore Radio"], album="Purple")
    _, pen_unreq_nc = score_gd_candidate("breathe", breathe_nc)
    _, pen_req_nc = score_gd_candidate("Nightcore Radio breathe (nightcore)", breathe_nc, expected_title="breathe (nightcore)")
    assert pen_unreq_nc is True
    assert pen_req_nc is False

    hare_cover = _track(name="ハレハレヤ（朗朗晴天）（翻自 v flower）", artists=["猫瑾"], album="ハレハレヤ")
    _, pen_unreq_fz = score_gd_candidate("ハレハレヤ", hare_cover)
    _, pen_req_fz = score_gd_candidate("猫瑾 ハレハレヤ（翻自 v flower）", hare_cover, expected_title="ハレハレヤ（翻自 v flower）")
    assert pen_unreq_fz is True
    assert pen_req_fz is False
