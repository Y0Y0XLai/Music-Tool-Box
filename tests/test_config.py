"""Tests for portable path resolution and frozen settings persistence."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from music_toolbox import app as app_mod
from music_toolbox import config
from music_toolbox.models import LyricsStyle


def test_get_app_root_source_mode_and_frozen_portable_mode(tmp_path: Path, monkeypatch) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    assert config.get_app_root() == repo_root

    portable_dir = tmp_path / "MusicToolBoxPortable"
    portable_dir.mkdir(parents=True)
    fake_exe = portable_dir / "MusicToolBox.exe"
    fake_meipass = portable_dir / "_internal"
    (fake_meipass / "packaging").mkdir(parents=True)
    icon_file = fake_meipass / "packaging" / "icon.ico"
    icon_file.write_bytes(b"ICO")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_meipass), raising=False)

    assert config.get_app_root() == portable_dir
    assert config.get_resource_path("packaging/icon.ico") == icon_file

    loaded_default = config.load_settings()
    assert loaded_default.output_dir == str(portable_dir / "output")

    loaded_default.lyrics_style = LyricsStyle.PLAIN_TEXT
    saved_path = config.save_settings(loaded_default)
    assert saved_path == portable_dir / "settings.json"
    assert saved_path.is_file()

    reloaded = config.load_settings()
    assert reloaded.lyrics_style == LyricsStyle.PLAIN_TEXT
    assert reloaded.output_dir == str(portable_dir / "output")

    # Default portable output path is serialized relatively so relocating the folder follows automatically
    raw_saved = json.loads(saved_path.read_text(encoding="utf-8"))
    assert raw_saved["output_dir"] == "output"

    relocated_dir = tmp_path / "MovedElsewhere" / "MusicToolBox"
    relocated_dir.mkdir(parents=True)
    (relocated_dir / "settings.json").write_text(saved_path.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(relocated_dir / "MusicToolBox.exe"))
    after_move = config.load_settings()
    assert after_move.output_dir == str(relocated_dir / "output")

    # Explicit external output_dir remains absolute across folder moves
    custom_out = tmp_path / "ExternalMusicLibrary"
    after_move.output_dir = str(custom_out)
    config.save_settings(after_move)
    relocated_dir_2 = tmp_path / "ThirdLocation" / "MusicToolBox"
    relocated_dir_2.mkdir(parents=True)
    (relocated_dir_2 / "settings.json").write_text(
        (relocated_dir / "settings.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "executable", str(relocated_dir_2 / "MusicToolBox.exe"))
    assert config.load_settings().output_dir == str(custom_out)


def test_app_smoke_test_flag_writes_report(tmp_path: Path) -> None:
    report = tmp_path / "smoke.json"
    rc = app_mod.main(["--smoke-test", "--smoke-test-report", str(report)])
    assert rc == 0
    assert report.is_file()
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["certifi_exists"] is True
