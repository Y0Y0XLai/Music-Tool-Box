"""Regression tests for connection pooling, two-stage lyric fetch, worker lifecycle, and UI optimizations."""

from __future__ import annotations

import os
import threading
import time
import zipfile
from io import BytesIO
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from LDDC.common.models import Artist, LyricInfo, Lyrics, LyricsData, LyricsLine, LyricsType, LyricsWord, SongInfo, Source
from PIL import Image
from PySide6.QtWidgets import QApplication

from music_toolbox import lyrics_service
from music_toolbox.gd_client import GDClient
from music_toolbox.lyrics_service import (
    fetch_best_lyrics,
    find_active_lyric_line,
    find_active_lyric_line_from_index,
    parse_lyric_timestamps,
)
from music_toolbox.models import (
    AppSettings,
    AudioQualityInfo,
    BatchItem,
    CoverArt,
    DownloadCancelledError,
    GDQueueItem,
    GDTrack,
    TrackBundle,
)
from music_toolbox.pipeline import MusicPipeline
from music_toolbox.ui.main_window import MainWindow
from music_toolbox.ui.theme import _prune_icon_cache_dir
from music_toolbox.updater import install_update_and_restart


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_cover(rgb: tuple[int, int, int] = (40, 120, 210)) -> CoverArt:
    img = Image.new("RGB", (64, 64), color=rgb)
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return CoverArt(data=buf.getvalue(), mime="image/jpeg", width=64, height=64)


def test_gd_client_keepalive_lru_cache_and_cancel() -> None:
    client = GDClient(min_interval_sec=0.0, max_cache_entries=16, max_cover_entries=4)
    try:
        # Both HTTP clients keep connections warm for 60s instead of httpx's 5s default
        for http_c in (client.api_client, client.cdn_client):
            pool = http_c._transport._pool
            assert pool._keepalive_expiry == 60.0

        # JSON cache enforces LRU bound
        for i in range(25):
            client._cache_set(("json", i), {"idx": i})
        assert len(client._cache) <= 16
        assert client._cache_get(("json", 0)) is None
        assert client._cache_get(("json", 24)) == {"idx": 24}

        # Cover cache enforces independent tighter LRU bound
        for i in range(8):
            client._cache_set(("cover", "netease", str(i)), _make_cover((i * 20, 40, 80)))
        assert len(client._cover_cache) <= 4
        assert client._cache_get(("cover", "netease", "0")) is None
        assert client._cache_get(("cover", "netease", "7")) is not None

        # Pre-set cancel_event aborts probe_track_audio immediately before hitting network
        ev = threading.Event()
        ev.set()
        track = GDTrack(id="1", name="Song", artists=["Art"], album="Alb", pic_id="p", lyric_id="1", source="netease")
        with pytest.raises(DownloadCancelledError):
            client.probe_track_audio(track, cancel_event=ev)
    finally:
        client.close()


def test_lyrics_two_stage_skips_lrclib_and_second_candidate_on_clean_verbatim(monkeypatch) -> None:
    s1 = SongInfo(source=Source.QM, title="群青", artist=Artist(["YOASOBI"]), album="群青", duration=248000, id="1")
    s2 = SongInfo(source=Source.QM, title="群青", artist=Artist(["YOASOBI"]), album="群青", duration=248000, id="2")
    lyr1 = Lyrics(LyricInfo(source=Source.QM, songinfo=s1))
    lyr1["orig"] = LyricsData([LyricsLine(1000, 3000, [LyricsWord(1000, 2000, "嗚呼"), LyricsWord(2000, 3000, "青")])])
    lyr1.types["orig"] = LyricsType.VERBATIM

    searched_sources: list[Source] = []
    fetched_ids: list[str] = []

    def fake_search(source: Source, keyword: str, search_type, page: int = 1):
        searched_sources.append(source)
        return [s1, s2] if source == Source.QM else []

    def fake_get_lyrics(info: SongInfo):
        fetched_ids.append(str(info.id))
        return lyr1

    monkeypatch.setattr(lyrics_service, "search", fake_search)
    monkeypatch.setattr(lyrics_service, "get_lyrics", fake_get_lyrics)

    best, all_cands = fetch_best_lyrics("群青", ["YOASOBI"], album="群青", duration_sec=248.0)
    assert best is not None
    assert best.is_verbatim is True
    assert Source.LRCLIB not in searched_sources
    assert fetched_ids == ["1"]  # Stopped early after clean verbatim candidate #1
    assert len(all_cands) == 1


def test_lyrics_fetch_respects_cancel_event_without_blocking(monkeypatch) -> None:
    ev = threading.Event()

    def slow_search(source: Source, keyword: str, search_type, page: int = 1):
        time.sleep(2.5)
        return []

    monkeypatch.setattr(lyrics_service, "search", slow_search)
    timer = threading.Timer(0.15, ev.set)
    timer.start()
    t0 = time.monotonic()
    try:
        with pytest.raises(DownloadCancelledError):
            fetch_best_lyrics("Slow Song", ["Artist"], cancel_event=ev)
        elapsed = time.monotonic() - t0
        assert elapsed < 1.2
    finally:
        timer.cancel()


def test_parse_lyric_timestamps_bisect_matches_linear_lookup() -> None:
    sample = (
        "[ti:Demo]\n"
        "[00:01.000]Line 1\n"
        "[00:01.000]Line 1 duplicate ts\n"
        "[00:05.500]Line 3\n"
        "[999:00.00]***credit***\n"
    )
    idx = parse_lyric_timestamps(sample)
    for sec in (0.0, 0.5, 1.0, 1.2, 5.46, 5.5, 12.0):
        assert find_active_lyric_line_from_index(idx, sec) == find_active_lyric_line(sample, sec)


def test_export_bundle_throttles_progress_callbacks(tmp_path: Path, monkeypatch) -> None:
    out_dir = tmp_path / "out"
    pipe = MusicPipeline(settings=AppSettings(output_dir=str(out_dir), gd_min_interval_sec=0.0))
    try:
        t = GDTrack(
            id="1",
            name="ThrottleTest",
            artists=["Artist"],
            album="Alb",
            pic_id="",
            lyric_id="",
            source="netease",
            audio_url="https://cdn.example/a.flac",
            quality=AudioQualityInfo(is_flac=True, bits_per_sample=24, sample_rate_hz=48000, extension=".flac"),
        )
        bundle = TrackBundle(selected_track=t)

        def fake_download(url, dest_path, progress_cb=None, cancel_event=None):
            total = 200 * 65536
            if progress_cb:
                progress_cb(0, total)
                for step in range(1, 201):
                    progress_cb(step * 65536, total)
            dest_path.write_bytes(b"fLaC")
            return dest_path

        def fake_embed(src, dest, **kwargs):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(src.read_bytes())
            return dest

        monkeypatch.setattr(pipe.gd_client, "download_audio", fake_download)
        monkeypatch.setattr("music_toolbox.pipeline.embed_all_metadata", fake_embed)

        prog_events: list[tuple[int, int | None]] = []
        pipe.export_bundle(
            bundle,
            title="ThrottleTest",
            artist="Artist",
            album="Alb",
            lyrics="",
            cover=None,
            progress_cb=lambda d, tot: prog_events.append((d, tot)),
        )
        # 200 synchronous chunks in <1ms should coalesce to boundary events (start + end) instead of 201 signals
        assert len(prog_events) <= 5
        assert prog_events[0][0] == 0
        assert prog_events[-1][0] == 200 * 65536
    finally:
        pipe.close()


def test_worker_retirement_queue_guard_soft_wrap_highlight_and_batch_non_clobber(tmp_path: Path, monkeypatch) -> None:
    app = _get_app()
    win = MainWindow(
        settings=AppSettings(output_dir=str(tmp_path / "out"), adaptive_accent=False),
        settings_path=tmp_path / "settings.json",
        tasks_path=tmp_path / "tasks.json",
    )
    win.show()
    app.processEvents()
    try:
        # 1. Soft-wrap lyric highlight uses logical block number (findBlockByNumber), not visual wrapped line
        long_line = "[00:01.000]" + ("LongWrappedLyricSegment " * 12)
        second_line = "[00:05.000]Second Logical Line"
        win.lyrics_edit.setFixedWidth(220)
        win.lyrics_edit.setPlainText(f"{long_line}\n{second_line}\n")
        app.processEvents()
        monkeypatch.setattr(win.audio_player, "_state", "playing")
        win._on_preview_position_changed(5.2, 120.0)
        sels = win.lyrics_edit.extraSelections()
        assert len(sels) == 1
        assert sels[0].cursor.block().text() == second_line
        win._on_preview_state_changed("stopped")

        # 2. Batch export status updates must NOT overwrite active item's edited fields in right pane
        dummy_flac = tmp_path / "Track.flac"
        dummy_flac.write_bytes(b"fLaC")
        tr = GDTrack(id="1", name="Original Title", artists=["Art"], album="Alb", pic_id="", lyric_id="", source="joox")
        bundle = TrackBundle(
            selected_track=tr,
            local_audio_path=dummy_flac,
            local_quality=AudioQualityInfo(is_flac=True, bits_per_sample=24, sample_rate_hz=48000),
        )
        item = BatchItem(
            audio_path=dummy_flac,
            checked=True,
            status="已備妥",
            bundle=bundle,
            edited_title="User Custom Title",
            edited_artist="Art",
            edited_album="Alb",
            edited_lyrics="[00:01.000]Custom Lyric",
        )
        win._mode = "batch"
        win._batch_items = [item]
        win._populate_batch_table()
        win._active_batch_idx = 0
        win._apply_batch_item_to_right_pane(item)
        assert win.title_edit.text() == "User Custom Title"

        # Simulate background export updating item status on same bundle
        item.status = "內嵌中..."
        win._on_batch_item_updated(0, item)
        assert win.title_edit.text() == "User Custom Title"
        assert "Custom Lyric" in win.lyrics_edit.toPlainText()

        # 3. Queue mutations are blocked while a queue worker is active
        q1 = GDQueueItem(track=tr, status="處理中...")
        q2 = GDQueueItem(track=GDTrack(id="2", name="Second", artists=["B"], album="", pic_id="", lyric_id="", source="netease"))
        win._gd_queue = [q1, q2]
        win._refresh_queue_table()

        class _RunningStub:
            def isRunning(self) -> bool:
                return True

            def cancel(self) -> None:
                pass

            def wait(self, _ms: int = 0) -> bool:
                return True

        win._workers.active_worker = _RunningStub()
        win._workers._queue_job_seq = 1
        win._remove_queue_row(0)
        win._move_queue_row(0, 1)
        win._clear_gd_queue()
        assert len(win._gd_queue) == 2
        assert win._gd_queue[0] is q1
        win._workers.active_worker = None
        win._workers._queue_job_seq = None

        # 4. Delegate respects 14px comfortable UI font size
        win.apply_theme_settings(ui_font_size=14)
        assert win._two_line_delegate._font_px == 14
        assert win.lyrics_edit.font().pixelSize() == 14

        # 5. Non-blocking worker launch retires previous slow worker cleanly without freezing UI
        blocker = threading.Event()

        def slow_job(cancel_event: threading.Event | None = None):
            while not blocker.is_set() and (cancel_event is None or not cancel_event.is_set()):
                time.sleep(0.02)
            return "first"

        results: list[str] = []
        win._launch_worker(slow_job, on_success=results.append, status_text="first", use_cancel_callback=True)
        first_worker = win._active_worker
        t0 = time.monotonic()
        win._launch_worker(lambda: "second", on_success=results.append, status_text="second")
        switch_elapsed = time.monotonic() - t0
        assert switch_elapsed < 0.25  # No 500ms blocking wait()
        blocker.set()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and (first_worker.isRunning() or "second" not in results):
            app.processEvents()
            time.sleep(0.02)
        assert results == ["second"]
        assert first_worker not in win._workers.retired_workers
    finally:
        win._quit_completely()
        app.processEvents()


def test_temp_icon_pruning_and_update_package_cleanup(tmp_path: Path) -> None:
    icon_dir = tmp_path / "icons"
    icon_dir.mkdir()
    for i in range(10):
        p = icon_dir / f"icon_{i:02d}.png"
        p.write_bytes(b"PNG")
        os.utime(p, (1000 + i, 1000 + i))
    _prune_icon_cache_dir(icon_dir, max_files=4)
    remaining = sorted(p.name for p in icon_dir.glob("*.png"))
    assert remaining == ["icon_06.png", "icon_07.png", "icon_08.png", "icon_09.png"]

    upd_dir = tmp_path / "music_toolbox_updates"
    upd_dir.mkdir()
    zip_path = upd_dir / "pkg.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("MusicToolBox/MusicToolBox.exe", b"EXE")
    app_root = tmp_path / "app"
    app_root.mkdir()
    script = install_update_and_restart(
        zip_path,
        app_root=app_root,
        is_frozen=True,
        launch_helper=False,
        cleanup_package=True,
    )
    assert script.is_file()
    assert not zip_path.exists()
    assert not upd_dir.exists()
