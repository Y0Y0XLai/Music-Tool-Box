"""Tests for zero-dependency Windows native AudioPreviewPlayer (mfplay.dll)."""

from __future__ import annotations

import os
import sys
import time
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from music_toolbox.audio_player import AudioPreviewPlayer, format_mmss, hresult_to_message


def _make_silent_wav(path: Path, duration_sec: float = 2.0, sample_rate: int = 44100) -> Path:
    nframes = int(duration_sec * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00\x00\x00" * nframes)
    return path


def _wait_until(app: QApplication, predicate, timeout_sec: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.03)
    return False


def test_format_mmss_and_hresult_messages() -> None:
    assert format_mmss(None) == "00:00"
    assert format_mmss(-5.0) == "00:00"
    assert format_mmss(0.0) == "00:00"
    assert format_mmss(230.4) == "03:50"

    assert "4 MB" in hresult_to_message(0xC00D36C4)
    assert "串流" in hresult_to_message(0x80072EFD)
    assert "0x12345678" in hresult_to_message(0x12345678)


@pytest.mark.skipif(sys.platform != "win32" or not AudioPreviewPlayer.is_available(), reason="Windows mfplay.dll required")
def test_audio_preview_player_play_pause_seek_stop_sync_and_unlock(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    wav_path = _make_silent_wav(tmp_path / "silence.wav", duration_sec=2.0)

    player = AudioPreviewPlayer()
    states: list[str] = []
    errors: list[str] = []
    positions: list[tuple[float, float]] = []
    player.state_changed.connect(states.append)
    player.error_occurred.connect(errors.append)
    player.position_changed.connect(lambda p, d: positions.append((p, d)))

    try:
        player.play(str(wav_path), volume=0.0, mute=True)
        assert _wait_until(app, lambda: player.state == "playing", timeout_sec=5.0), f"states={states}, errors={errors}"
        assert errors == []

        player.pause()
        assert _wait_until(app, lambda: player.state == "paused", timeout_sec=3.0)

        player.resume()
        assert _wait_until(app, lambda: player.state == "playing", timeout_sec=3.0)

        player.seek(0.5)
        assert _wait_until(app, lambda: any(p >= 0.45 for p, _ in positions), timeout_sec=3.0)

        player.stop_sync()
        app.processEvents()
        assert player.state == "stopped"

        # Ensure Windows file lock is completely released right after stop_sync
        moved = tmp_path / "renamed.wav"
        wav_path.replace(moved)
        assert moved.is_file()

        # Invalid source reports error cleanly and transitions back to stopped
        player.play(str(tmp_path / "missing_file.flac"), mute=True)
        assert _wait_until(app, lambda: len(errors) >= 1 and player.state == "stopped", timeout_sec=4.0)
    finally:
        player.close()
