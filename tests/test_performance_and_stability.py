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
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QWheelEvent
from PySide6.QtWidgets import QApplication

from music_toolbox import lyrics_service
from music_toolbox.config import clear_app_caches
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
from music_toolbox.ui.settings_dialog import SettingsDialog
from music_toolbox.ui.theme import _prune_icon_cache_dir, build_app_qss
from music_toolbox.ui.widgets import ROLE_ICON_COLOR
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
        while time.monotonic() < deadline and (
            first_worker.isRunning()
            or first_worker in win._workers.retired_workers
            or "second" not in results
        ):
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


def test_audio_source_switcher_table_highlight_sync_and_cache_cleanup(tmp_path: Path, monkeypatch) -> None:
    app = _get_app()
    assert "QTableWidget::item:selected:!active" in build_app_qss(is_dark=True, preset="oled")
    assert "QTableWidget::item:selected:!active" in build_app_qss(is_dark=False, preset="default")

    win = MainWindow(
        settings=AppSettings(output_dir=str(tmp_path / "out"), adaptive_accent=False),
        settings_path=tmp_path / "settings.json",
        tasks_path=tmp_path / "tasks.json",
    )
    win.show()
    app.processEvents()
    try:
        q16 = AudioQualityInfo(is_flac=True, bits_per_sample=16, sample_rate_hz=44100, total_bytes=28_000_000, duration_sec=230.0)
        q24 = AudioQualityInfo(is_flac=True, bits_per_sample=24, sample_rate_hz=44100, total_bytes=45_000_000, duration_sec=230.0)
        t_ne = GDTrack(
            id="ne_1",
            name="Starboy (Explicit)",
            artists=["The Weeknd", "Daft Punk"],
            album="Starboy",
            pic_id="p1",
            lyric_id="l1",
            source="netease",
            audio_url="https://cdn.invalid/ne.flac",
            quality=q16,
        )
        t_jx = GDTrack(
            id="jx_1",
            name="Starboy (Explicit)",
            artists=["The Weeknd", "Daft Punk"],
            album="Starboy",
            pic_id="p2",
            lyric_id="l2",
            source="joox",
            audio_url="https://cdn.invalid/jx.flac",
            quality=q24,
        )
        called_load: list[str] = []
        monkeypatch.setattr(win, "_load_candidate_bundle", lambda tr: called_load.append(tr.id))
        win.populate_candidates([t_ne, t_jx])
        win.candidate_table.selectRow(0)
        called_load.clear()

        # Auto-upgraded bundle from NetEase -> JOOX enables integrated quality badge dropdown, note, and syncs left highlight
        bundle = TrackBundle(
            selected_track=t_jx,
            probed_counterparts=[t_ne, t_jx],
            selection_note="已自動改選 JOOX 同曲更高音質（24-bit FLAC · 44.1 kHz · 42.9 MiB）",
        )
        win.apply_bundle_to_ui(bundle)
        app.processEvents()

        assert win.quality_badge.has_dropdown is True
        assert win.quality_badge.property("hasDropdown") == "true"
        assert win.quality_badge.property("qualityState") == "hi_res"
        assert win.quality_badge.option_count() == 2
        assert "24-bit 無損" in win.quality_badge.text()
        assert "(JOOX)" in win.quality_badge.text()
        menu = win.quality_badge.build_menu()
        menu_texts = [act.text() for act in menu.actions()]
        assert len(menu_texts) == 2
        assert any("(JOOX)" in txt and "24-bit 無損" in txt for txt in menu_texts)
        assert any("(網易雲)" in txt and "16-bit FLAC" in txt for txt in menu_texts)
        assert win.selection_note_label.isVisible() is True
        assert "已自動擇優" in win.selection_note_label.text()
        assert win.candidate_table.currentRow() == 1

        # Clicking the counterpart row in the table switches instantaneously without re-calling pipeline
        win.candidate_table.selectRow(0)
        app.processEvents()
        assert called_load == []
        assert win._current_bundle.selected_track is t_ne
        assert win.quality_badge.property("qualityState") == "standard"
        assert "16-bit FLAC" in win.quality_badge.text()
        assert "(網易雲)" in win.quality_badge.text()
        assert win._preview_source == "https://cdn.invalid/ne.flac"
        assert win.selection_note_label.isVisible() is False

        # Switching back via integrated quality badge dropdown restores green hi_res state and table row 1
        jx_idx = next(
            i for i in range(win.quality_badge.option_count())
            if "(JOOX)" in win.quality_badge.option_text(i)
        )
        win.quality_badge.select_option(jx_idx, emit=True)
        app.processEvents()
        assert win._current_bundle.selected_track is t_jx
        assert win.quality_badge.property("qualityState") == "hi_res"
        assert "(JOOX)" in win.quality_badge.text()
        assert win.candidate_table.currentRow() == 1
        assert win._preview_source == "https://cdn.invalid/jx.flac"

        # Single-source bundle disables the integrated dropdown cleanly while preserving source label
        win.apply_bundle_to_ui(TrackBundle(selected_track=t_jx, probed_counterparts=[t_jx]))
        assert win.quality_badge.has_dropdown is False
        assert win.quality_badge.property("hasDropdown") == "false"
        assert "(JOOX)" in win.quality_badge.text()

        # LyricOffsetSpinBox parses manual +0 / 0.5 / -0.3 / +0.5s inputs and steps by 0.1s cleanly
        assert win.lyric_offset_spin.textFromValue(0.0) == "+0"
        assert win.lyric_offset_spin.textFromValue(0.1) == "+0.1"
        assert win.lyric_offset_spin.textFromValue(-0.3) == "-0.3"
        assert win.lyric_offset_spin.valueFromText("+0s") == 0.0
        assert win.lyric_offset_spin.valueFromText("0.5") == 0.5
        assert win.lyric_offset_spin.valueFromText("-1.2s") == -1.2

        # SearchHistoryPopup: shows on search bar focus/click, caps visible height at 6 rows (scrollable), removes & selects items
        for idx in range(9):
            win._record_search_history(f"Query {idx + 1}")
        assert len(win.settings.search_history) == 9
        assert win.settings.search_history[0] == "Query 9"

        win._refresh_search_history_popup(win.gd_search_box, filter_text=False)
        app.processEvents()
        popup = win.search_history_popup
        assert popup.isVisible() is True
        assert popup.list_widget.count() == 9
        # Viewport caps at MAX_VISIBLE_ROWS (6) so 7+ items scroll cleanly instead of growing unbounded
        assert popup.list_widget.height() == popup.MAX_VISIBLE_ROWS * popup.ROW_HEIGHT + 8

        # Removing one item updates persistence and keeps popup open with 8 items
        popup.query_removed.emit("Query 9")
        app.processEvents()
        assert "Query 9" not in win.settings.search_history
        assert popup.isVisible() is True
        assert popup.list_widget.count() == 8

        # Selecting an item fills search box and hides popup WITHOUT auto-triggering search
        triggered: list[str] = []
        monkeypatch.setattr(win, "trigger_search", lambda: triggered.append(win.search_input.text()))
        popup.query_selected.emit("Query 5")
        app.processEvents()
        assert win.search_input.text() == "Query 5"
        assert triggered == []
        assert popup.isVisible() is False

        # Candidate / queue table icons use live semantic tokens ("accent") so switching accent recolors immediately
        assert win.candidate_table.item(0, 0).data(ROLE_ICON_COLOR) == "accent"
        assert win.candidate_table.item(1, 0).data(ROLE_ICON_COLOR) == "accent"
        win.apply_theme_settings(theme_mode="dark", theme_preset="oled", accent_color="#F0ABFC")
        app.processEvents()
        assert win._two_line_delegate._resolve_token_color("accent", fallback=QColor("#000000")).name().upper() == "#F0ABFC"
        win.apply_theme_settings(theme_mode="dark", theme_preset="oled", accent_color="#34C759")
        app.processEvents()
        assert win._two_line_delegate._resolve_token_color("accent", fallback=QColor("#000000")).name().upper() == "#34C759"

        # Clear all empties history and hides popup
        win._refresh_search_history_popup(win.gd_search_box, filter_text=False)
        app.processEvents()
        assert popup.isVisible() is True
        popup.clear_all_btn.click()
        app.processEvents()
        assert win.settings.search_history == []
        assert popup.isVisible() is False

        # Dark theme popups (combo, menu, search history) use accent border for crisp visual separation
        oled_pink_qss = build_app_qss(is_dark=True, preset="oled", accent_hex="#F0ABFC")
        assert oled_pink_qss.count("border: 1px solid #F0ABFC;") >= 4

        # Wheel events on combos, unfocused spinboxes, and preview progress slider do not accidentally mutate state
        def _send_wheel(widget) -> None:
            ev = QWheelEvent(
                QPointF(4, 4),
                QPointF(4, 4),
                QPoint(0, 0),
                QPoint(0, -120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(widget, ev)

        style_before = win.lyric_style_combo.currentIndex()
        src_before = win.source_combo.currentIndex()
        _send_wheel(win.lyric_style_combo)
        _send_wheel(win.source_combo)
        assert win.lyric_style_combo.currentIndex() == style_before
        assert win.source_combo.currentIndex() == src_before

        win.lyric_offset_spin.clearFocus()
        win.lyric_offset_spin.setEnabled(True)
        off_before = win.lyric_offset_spin.value()
        _send_wheel(win.lyric_offset_spin)
        assert win.lyric_offset_spin.value() == off_before

        win.preview_slider.setEnabled(True)
        win.preview_slider.setValue(400)
        _send_wheel(win.preview_slider)
        assert win.preview_slider.value() == 400

        # StyledMenu uses translucent frameless flags so rounded borders never clip corners
        assert menu.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) is True

        # SettingsDialog About category exposes cache cleanup button, searchability & wheel-safe controls
        dlg = SettingsDialog(win.settings, parent=win)
        dlg_theme_before = dlg.theme_combo.currentIndex()
        _send_wheel(dlg.theme_combo)
        assert dlg.theme_combo.currentIndex() == dlg_theme_before
        dlg.interval_spin.clearFocus()
        dlg_iv_before = dlg.interval_spin.value()
        _send_wheel(dlg.interval_spin)
        assert dlg.interval_spin.value() == dlg_iv_before
        dlg.search_settings_edit.setText("清理快取")
        app.processEvents()
        assert dlg.page_stack.currentIndex() == 5
        assert dlg.clear_cache_btn.text() == "清理快取"
        dlg.close()
    finally:
        win._quit_completely()
        app.processEvents()

    # clear_app_caches removes only targeted temp subdirs without touching unrelated files
    icons_dir = tmp_path / "music_toolbox_ui_icons"
    upd_dir = tmp_path / "music_toolbox_updates"
    keep_file = tmp_path / "keep.txt"
    icons_dir.mkdir()
    upd_dir.mkdir()
    (icons_dir / "a.png").write_bytes(b"12345")
    (upd_dir / "old.zip").write_bytes(b"0" * 100)
    keep_file.write_text("safe", encoding="utf-8")

    removed, freed = clear_app_caches(temp_root=tmp_path, include_lddc=False)
    assert removed == 2
    assert freed == 105
    assert list(icons_dir.iterdir()) == []
    assert list(upd_dir.iterdir()) == []
    assert keep_file.read_text(encoding="utf-8") == "safe"

