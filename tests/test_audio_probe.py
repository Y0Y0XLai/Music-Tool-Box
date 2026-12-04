"""Tests for FLAC header parsing, magic extension detection, remote probing, and filename parsing."""

from __future__ import annotations

import struct
from pathlib import Path

import httpx

from music_toolbox.audio_probe import (
    detect_audio_extension,
    parse_filename_query,
    parse_flac_streaminfo,
    probe_remote_audio,
)


def _make_flac_header(sample_rate: int, channels: int, bits_per_sample: int, total_samples: int) -> bytes:
    si = bytearray(34)
    si[0:4] = struct.pack(">HH", 4096, 4096)
    val = (sample_rate << 44) | ((channels - 1) << 41) | ((bits_per_sample - 1) << 36) | total_samples
    si[10:18] = val.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80, 0, 0, 34]) + bytes(si) + b"\x00" * 32


def test_parse_24bit_48khz_flac_streaminfo() -> None:
    hdr = _make_flac_header(48000, 2, 24, 48000 * 248)
    info = parse_flac_streaminfo(hdr)
    assert info is not None
    assert info.is_flac is True
    assert info.is_24bit_lossless is True
    assert info.bits_per_sample == 24
    assert info.sample_rate_hz == 48000
    assert info.channels == 2
    assert info.duration_sec == 248.0


def test_parse_16bit_44100_flac_streaminfo() -> None:
    hdr = _make_flac_header(44100, 2, 16, 44100 * 215)
    info = parse_flac_streaminfo(hdr)
    assert info is not None
    assert info.is_flac is True
    assert info.is_24bit_lossless is False
    assert info.bits_per_sample == 16
    assert info.sample_rate_hz == 44100


def test_parse_id3v2_prefixed_flac() -> None:
    id3 = b"ID3\x04\x00\x00\x00\x00\x00\x0a" + b"\x00" * 10
    hdr = id3 + _make_flac_header(96000, 2, 24, 96000 * 120)
    info = parse_flac_streaminfo(hdr)
    assert info is not None
    assert info.is_24bit_lossless is True
    assert info.sample_rate_hz == 96000
    assert detect_audio_extension(hdr, content_type="audio/mpeg") == ".flac"


def test_magic_overrides_misleading_netease_content_type() -> None:
    hdr = _make_flac_header(48000, 2, 24, 48000 * 60)
    assert detect_audio_extension(hdr, url="https://cdn/track", content_type="audio/mpeg; charset=UTF-8") == ".flac"
    assert detect_audio_extension(b"ID3\x04\x00\x00\x00\x00\x00\x00", content_type="audio/mpeg") == ".mp3"
    assert detect_audio_extension(b"\x00\x00\x00\x18ftypM4A ", content_type="") == ".m4a"
    assert detect_audio_extension(b"RIFF\x24\x00\x00\x00WAVEfmt ", content_type="") == ".wav"


def test_probe_remote_audio_reads_range_and_flac_bits() -> None:
    hdr = _make_flac_header(48000, 2, 24, 48000 * 200)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Range") == "bytes=0-127"
        return httpx.Response(
            206,
            content=hdr,
            headers={
                "Content-Type": "audio/mpeg; charset=UTF-8",
                "Content-Range": f"bytes 0-{len(hdr) - 1}/58089541",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        q = probe_remote_audio(client, "https://cdn.example/track", reported_br=1870, reported_size=58089541)

    assert q.is_24bit_lossless is True
    assert q.bits_per_sample == 24
    assert q.sample_rate_hz == 48000
    assert q.total_bytes == 58089541
    assert q.extension == ".flac"


def test_parse_filename_query() -> None:
    q1, a1, t1 = parse_filename_query(Path("01. YOASOBI - 群青.flac"))
    assert (q1, a1, t1) == ("YOASOBI 群青", "YOASOBI", "群青")

    q2, a2, t2 = parse_filename_query(Path("24K Magic.mp3"))
    assert (q2, a2, t2) == ("24K Magic", None, "24K Magic")

    q3, a3, t3 = parse_filename_query(Path("The Weeknd - Save Your Tears (Explicit).flac"))
    assert (q3, a3, t3) == ("The Weeknd Save Your Tears (Explicit)", "The Weeknd", "Save Your Tears (Explicit)")

    # NFD Japanese dakuten filename normalizes cleanly to NFC
    q4, a4, t4 = parse_filename_query(Path("YOASOBI - \u305f\u3075\u3099\u3093.flac"))
    assert (q4, a4, t4) == ("YOASOBI たぶん", "YOASOBI", "たぶん")


def test_probe_remote_audio_rejects_html_error_page() -> None:
    import pytest

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"<!doctype html><html><body>404 Not Found</body></html>",
            headers={"Content-Type": "text/html; charset=utf-8"},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="非音訊串流回應"):
            probe_remote_audio(client, "https://cdn.example/missing.flac", reported_br=999, reported_size=100)


def test_probe_track_audio_downgrades_joox_404_skipping_740_and_clears_dead_cache() -> None:
    from music_toolbox.gd_client import GDClient
    from music_toolbox.models import GDTrack

    seen_brs: list[int] = []
    mp3_bytes = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 16

    def api_handler(request: httpx.Request) -> httpx.Response:
        br = int(request.url.params["br"])
        seen_brs.append(br)
        if br == 999:
            return httpx.Response(
                200,
                json={"url": "https://hk.stream.music.joox.com/F000DEAD.flac?vkey=bad", "br": 999, "size": 30000000},
            )
        if br == 320:
            return httpx.Response(
                200,
                json={"url": "https://hk.stream.music.joox.com/M800LIVE.mp3?vkey=ok", "br": 320, "size": 9000000},
            )
        return httpx.Response(200, json={"url": "", "br": -1, "size": 0})

    def cdn_handler(request: httpx.Request) -> httpx.Response:
        if "F000DEAD.flac" in str(request.url):
            return httpx.Response(404)
        return httpx.Response(
            206,
            content=mp3_bytes,
            headers={"Content-Type": "audio/mpeg", "Content-Range": f"bytes 0-{len(mp3_bytes) - 1}/9000000"},
        )

    api_client = httpx.Client(transport=httpx.MockTransport(api_handler))
    cdn_client = httpx.Client(transport=httpx.MockTransport(cdn_handler))
    client = GDClient(min_interval_sec=0.0, api_client=api_client, cdn_client=cdn_client)
    try:
        track = GDTrack(id="j1", name="Song", artists=["Art"], album="Alb", pic_id="", lyric_id="j1", source="joox")
        probed = client.probe_track_audio(track, br=999)
        assert seen_brs == [999, 320]  # Skipped redundant 740 on JOOX
        assert "M800LIVE.mp3" in probed.audio_url
        assert probed.quality is not None
        assert probed.quality.extension == ".mp3"
        assert probed.quality.reported_br == 320
        assert probed.quality.downgraded_from_br == 999
        assert probed.quality.compact_label() == "320K MP3"
        # Dead 999 URL must not remain cached
        dead_key = ("json", tuple(sorted((("br", "999"), ("id", "j1"), ("source", "joox"), ("types", "url")))))
        assert client._cache_get(dead_key) is None

        # Verify MusicPipeline surfaces explicit downgrade notice when staying on downgraded source
        from music_toolbox.models import AppSettings
        from music_toolbox.pipeline import MusicPipeline

        pipe = MusicPipeline(settings=AppSettings(gd_audio_br=999), gd_client=client)
        best, _probed_list, note = pipe.resolve_best_version(track, [track], strict_24bit=False)
        assert best.quality is not None and best.quality.downgraded_from_br == 999
        assert "已自動降階" in note
    finally:
        client.close()
        api_client.close()
        cdn_client.close()


def test_probe_track_audio_refreshes_expired_cached_url_once_before_downgrading() -> None:
    from music_toolbox.gd_client import GDClient
    from music_toolbox.models import GDTrack

    hdr = _make_flac_header(48000, 2, 24, 48000 * 180)
    api_calls: list[int] = []

    def api_handler(request: httpx.Request) -> httpx.Response:
        br = int(request.url.params["br"])
        api_calls.append(br)
        vkey = "expired" if len(api_calls) == 1 else "fresh"
        return httpx.Response(
            200,
            json={"url": f"https://cdn.example/track.flac?vkey={vkey}", "br": 999, "size": 45000000},
        )

    def cdn_handler(request: httpx.Request) -> httpx.Response:
        if "vkey=expired" in str(request.url):
            return httpx.Response(403)
        return httpx.Response(
            206,
            content=hdr,
            headers={"Content-Type": "audio/flac", "Content-Range": f"bytes 0-{len(hdr) - 1}/45000000"},
        )

    api_client = httpx.Client(transport=httpx.MockTransport(api_handler))
    cdn_client = httpx.Client(transport=httpx.MockTransport(cdn_handler))
    client = GDClient(min_interval_sec=0.0, api_client=api_client, cdn_client=cdn_client)
    try:
        # Populate URL cache first (simulating an older cached vkey)
        url1, _, _ = client.get_audio_url("netease", "n1", br=999)
        assert "vkey=expired" in url1

        track = GDTrack(id="n1", name="Song", artists=["Art"], album="Alb", pic_id="", lyric_id="n1", source="netease")
        probed = client.probe_track_audio(track, br=999)
        assert api_calls == [999, 999]  # Refreshed 999 without downgrading
        assert "vkey=fresh" in probed.audio_url
        assert probed.quality is not None
        assert probed.quality.is_24bit_lossless is True
    finally:
        client.close()
        api_client.close()
        cdn_client.close()


def test_resolve_best_version_falls_back_to_other_source_and_handles_all_404() -> None:
    from music_toolbox.gd_client import GDClient
    from music_toolbox.models import AppSettings, GDTrack
    from music_toolbox.pipeline import MusicPipeline

    hdr = _make_flac_header(48000, 2, 24, 48000 * 210)
    netease_ok = [True]

    def api_handler(request: httpx.Request) -> httpx.Response:
        src = request.url.params["source"]
        br = int(request.url.params["br"])
        if src == "joox":
            return httpx.Response(
                200,
                json={"url": f"https://hk.stream.music.joox.com/dead_{br}.flac", "br": br, "size": 10000000},
            )
        return httpx.Response(
            200,
            json={"url": f"https://m7.music.126.net/ok_{br}.flac", "br": 999, "size": 52000000},
        )

    def cdn_handler(request: httpx.Request) -> httpx.Response:
        if "joox.com" in str(request.url) or not netease_ok[0]:
            return httpx.Response(404)
        return httpx.Response(
            206,
            content=hdr,
            headers={"Content-Type": "audio/flac", "Content-Range": f"bytes 0-{len(hdr) - 1}/52000000"},
        )

    api_client = httpx.Client(transport=httpx.MockTransport(api_handler))
    cdn_client = httpx.Client(transport=httpx.MockTransport(cdn_handler))
    gd = GDClient(min_interval_sec=0.0, api_client=api_client, cdn_client=cdn_client)
    pipe = MusicPipeline(settings=AppSettings(gd_audio_br=999), gd_client=gd)
    try:
        t_joox = GDTrack(id="j404", name="Starboy", artists=["The Weeknd"], album="Starboy", pic_id="", lyric_id="", source="joox")
        t_ne = GDTrack(id="n200", name="Starboy", artists=["The Weeknd"], album="Starboy", pic_id="", lyric_id="", source="netease")

        # 1. Selected JOOX returns 404 on every tier -> seamlessly falls back to Netease 24-bit FLAC
        best, probed_list, note = pipe.resolve_best_version(t_joox, [t_joox, t_ne], strict_24bit=False)
        assert best.source == "netease"
        assert best.quality is not None and best.quality.is_24bit_lossless is True
        assert "已自動改選" in note
        assert len(probed_list) == 2

        # 2. All sources 404 -> no exception raised, returns clean unavailable state
        netease_ok[0] = False
        gd.invalidate_track_audio_cache("netease", "n200")
        best2, _probed2, note2 = pipe.resolve_best_version(t_joox, [t_joox, t_ne], strict_24bit=False)
        assert best2.audio_url == ""
        assert best2.quality is None
        assert "未取得可播放音訊連結" in note2
    finally:
        pipe.close()
        api_client.close()
        cdn_client.close()


def test_export_bundle_refreshes_expired_url_on_download_404(tmp_path: Path) -> None:
    from music_toolbox.gd_client import GDClient
    from music_toolbox.models import AppSettings, AudioQualityInfo, GDTrack, TrackBundle
    from music_toolbox.pipeline import MusicPipeline

    # Minimal valid MPEG-1 Layer III frame (128kbps, 44.1kHz, 417 bytes) for mutagen MP3 tagging
    mp3_frame = b"\xff\xfb\x90\x00" + (b"\x00" * 413)
    valid_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + mp3_frame * 4

    def api_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"url": "https://cdn.example/refreshed.mp3?vkey=new", "br": 320, "size": len(valid_mp3)},
        )

    def cdn_handler(request: httpx.Request) -> httpx.Response:
        if "vkey=stale" in str(request.url):
            return httpx.Response(404)
        return httpx.Response(
            200,
            content=valid_mp3,
            headers={"Content-Type": "audio/mpeg", "Content-Length": str(len(valid_mp3))},
        )

    api_client = httpx.Client(transport=httpx.MockTransport(api_handler))
    cdn_client = httpx.Client(transport=httpx.MockTransport(cdn_handler))
    gd = GDClient(min_interval_sec=0.0, api_client=api_client, cdn_client=cdn_client)
    pipe = MusicPipeline(settings=AppSettings(output_dir=str(tmp_path / "out"), gd_audio_br=320), gd_client=gd)
    try:
        stale_track = GDTrack(
            id="t1",
            name="Retry Song",
            artists=["Tester"],
            album="Album",
            pic_id="",
            lyric_id="",
            source="joox",
            audio_url="https://cdn.example/old.mp3?vkey=stale",
            quality=AudioQualityInfo(is_flac=False, total_bytes=len(valid_mp3), reported_br=320, extension=".mp3"),
        )
        bundle = TrackBundle(selected_track=stale_track)
        out = pipe.export_bundle(
            bundle,
            title="Retry Song",
            artist="Tester",
            album="Album",
            lyrics="",
            cover=None,
        )
        assert out.is_file()
        assert out.suffix == ".mp3"
        assert "vkey=new" in bundle.selected_track.audio_url
    finally:
        pipe.close()
        api_client.close()
        cdn_client.close()
