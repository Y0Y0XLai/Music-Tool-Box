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
