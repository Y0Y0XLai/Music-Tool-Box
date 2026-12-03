"""Workspace controller: mode switching, filtering, settings dialog, drag-and-drop, local load, and GD search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor, QDesktopServices, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QTableWidgetItem

from ..audio_probe import parse_filename_query, read_local_audio_info
from ..config import save_settings
from ..models import AppSettings, GDTrack
from ..pipeline import SUPPORTED_AUDIO_EXTS
from ..tagger import load_cover_from_file
from .batch_controller import _batch_item_state
from .main_window_builders import SUPPORTED_IMAGE_EXTS
from .queue_controller import _queue_item_state
from .settings_dialog import SettingsDialog
from .theme import extract_cover_accent
from .widgets import ROLE_DIMMED, ROLE_ICON_COLOR, ROLE_ICON_NAME, ROLE_PRIMARY, ROLE_SUBTITLE, StyledMenu


class _WorkspaceMixin:
    """Mode coordination, filter bars, settings wiring, drag-and-drop, and search/candidate loading."""

    # --- Mode Switching & Inline Filtering ---

    def set_mode(self, mode: str) -> None:
        self._hide_search_history_popup()
        if self._mode == "batch" and mode != "batch":
            self._sync_right_pane_to_active_batch_item()
        if mode != self._mode:
            self._update_preview_source("")
            if mode == "gd":
                self._original_meta = {}
        self._mode = mode
        self.gd_mode_btn.setChecked(mode == "gd")
        self.local_mode_btn.setChecked(mode == "local")
        self.batch_mode_btn.setChecked(mode == "batch")
        self.queue_mode_btn.setChecked(mode == "queue")
        self._sync_mode_ui()
        self._refresh_icons(self._palette)

    def _sync_mode_ui(self) -> None:
        show_inspector = (self._mode != "queue") and (not self._inspector_hidden_by_user)

        if self._mode == "gd":
            self.mode_stack.setCurrentIndex(0)
            self.left_table_stack.setCurrentIndex(0)
            self.export_btn.setText("下載並內嵌輸出")
            if self._gd_searched and not self._candidates:
                self.cand_table_wrap.set_content("查無相符歌曲", "調整上方關鍵字或切換音源", "search")
            else:
                self.cand_table_wrap.set_content("搜尋歌曲", "於上方輸入歌名或歌手", "search")
        elif self._mode == "local":
            self.mode_stack.setCurrentIndex(1)
            self.left_table_stack.setCurrentIndex(0)
            self.local_file_label.setVisible(self._local_audio_path is not None)
            self.export_btn.setText(
                "內嵌並覆寫原檔" if self.settings.local_overwrite_in_place else "內嵌並輸出檔案"
            )
            if self._local_audio_path is not None:
                self.cand_table_wrap.set_content("查無相符歌曲", "調整上方關鍵字重新搜尋", "music")
            else:
                self.cand_table_wrap.set_content(
                    "選擇或拖放音檔",
                    "支援 FLAC · MP3 · M4A · WAV · OGG · OPUS",
                    "music",
                    cta_text="選擇音檔",
                    on_cta=self._pick_local_file,
                )
        elif self._mode == "batch":
            self.mode_stack.setCurrentIndex(2)
            self.left_table_stack.setCurrentIndex(1)
            self.export_btn.setText(
                "批次覆寫原檔（已勾選）"
                if self.settings.local_overwrite_in_place
                else "批次內嵌輸出（已勾選）"
            )
            if self._batch_folder is not None and not self._batch_items:
                self.batch_table_wrap.set_content(
                    "資料夾內無支援音檔",
                    "重新選擇資料夾或勾選「含子資料夾」",
                    "folder",
                    cta_text="選擇資料夾",
                    on_cta=self._pick_batch_folder,
                )
            else:
                self.batch_table_wrap.set_content(
                    "選擇或拖放資料夾",
                    "支援 FLAC · MP3 · M4A · WAV · OGG · OPUS",
                    "folder",
                    cta_text="選擇資料夾",
                    on_cta=self._pick_batch_folder,
                )
        else:
            self.mode_stack.setCurrentIndex(3)
            self.left_table_stack.setCurrentIndex(2)

        self.view_toggle_btn.setVisible(self._mode != "queue")
        self._animate_inspector_visibility(show_inspector)

        self.gd_queue_bar.setVisible(self._mode == "gd")
        self.cand_table_wrap.set_icon_color(self._palette.muted)
        self.cand_table_wrap.set_empty(len(self._candidates) == 0)
        self.batch_table_wrap.set_empty(len(self._batch_items) == 0)
        self.queue_table_wrap.set_empty(len(self._gd_queue) == 0)
        self._refresh_gd_queue_bar()
        self._sync_copy_url_visibility()
        self._refresh_tag_diff()
        self._update_export_enabled()
        self._refresh_filter_bars()

    def _refresh_filter_bars(self) -> None:
        if self._mode in ("gd", "local"):
            has_cands = bool(self._candidates)
            self.cand_filter_bar.setVisible(has_cands)
            if has_cands:
                specs = [
                    ("all", "全部", len(self._candidates)),
                    ("joox", "JOOX", sum(1 for t in self._candidates if t.source == "joox")),
                    ("netease", "網易雲", sum(1 for t in self._candidates if t.source == "netease")),
                    ("clean", "原版", sum(1 for t in self._candidates if not t.is_variant_penalized)),
                    ("variant", "Live / 改編", sum(1 for t in self._candidates if t.is_variant_penalized)),
                ]
                self.cand_filter_bar.set_pills(specs, self._source_filter, self.apply_sidebar_filter)
        elif self._mode == "batch":
            has_items = bool(self._batch_items)
            self.batch_filter_bar.setVisible(has_items)
            if has_items:
                states = [_batch_item_state(it) for it in self._batch_items]
                specs = [
                    ("all", "全部", len(states)),
                    ("ready", "已備妥", states.count("ready")),
                    ("pending", "待處理", states.count("pending")),
                    ("done", "已完成", states.count("done")),
                    ("failed", "失敗", states.count("failed")),
                ]
                self.batch_filter_bar.set_pills(specs, self._batch_filter, self.apply_sidebar_filter)
        else:
            has_q = bool(self._gd_queue)
            self.queue_filter_bar.setVisible(has_q)
            if has_q:
                states = [_queue_item_state(it) for it in self._gd_queue]
                hires = sum(1 for it in self._gd_queue if self._is_hires_queue_item(it))
                flac = sum(
                    1
                    for it in self._gd_queue
                    if self._is_flac_queue_item(it) and not self._is_hires_queue_item(it)
                )
                specs = [
                    ("all", "全部", len(self._gd_queue)),
                    ("hires", "24-bit 無損", hires),
                    ("flac", "FLAC 標準", flac),
                    ("active", "下載中", states.count("active")),
                    ("done", "已完成", states.count("done") + states.count("skipped")),
                    ("failed", "失敗", states.count("error")),
                    ("pending", "等待中", states.count("pending")),
                ]
                self.queue_filter_bar.set_pills(specs, self._queue_filter, self.apply_sidebar_filter)

    def apply_sidebar_filter(self, filter_key: str) -> None:
        """Filter the currently active table combining inline pill filter and search box text."""
        if self._mode in ("gd", "local"):
            self._source_filter = filter_key
            for row, t in enumerate(self._candidates):
                show = (
                    filter_key == "all"
                    or (filter_key == "joox" and t.source == "joox")
                    or (filter_key == "netease" and t.source == "netease")
                    or (filter_key == "clean" and not t.is_variant_penalized)
                    or (filter_key == "variant" and t.is_variant_penalized)
                )
                self.candidate_table.setRowHidden(row, not show)
        elif self._mode == "batch":
            self._batch_filter = filter_key
            q = self.batch_filter_input.text().strip().lower()
            for row, it in enumerate(self._batch_items):
                cat_ok = filter_key == "all" or _batch_item_state(it) == filter_key
                text_ok = (not q) or (q in it.audio_path.name.lower()) or (q in self._batch_match_summary(it).lower())
                self.batch_table.setRowHidden(row, not (cat_ok and text_ok))
        else:
            self._queue_filter = filter_key
            q = self.queue_filter_input.text().strip().lower()
            for row, it in enumerate(self._gd_queue):
                st = _queue_item_state(it)
                cat_ok = (
                    filter_key == "all"
                    or (filter_key == "hires" and self._is_hires_queue_item(it))
                    or (filter_key == "flac" and self._is_flac_queue_item(it) and not self._is_hires_queue_item(it))
                    or (filter_key == "active" and st == "active")
                    or (filter_key == "done" and st in ("done", "skipped"))
                    or (filter_key == "failed" and st == "error")
                    or (filter_key == "pending" and st == "pending")
                )
                hay = f"{it.track.name} {it.track.artist_str} {it.track.source_label} {it.quality_text}".lower()
                self.queue_table.setRowHidden(row, not (cat_ok and ((not q) or (q in hay))))

    # --- Settings & Output Folder ---

    def _sync_style_combo_to_settings(self) -> None:
        self.lyric_style_combo.blockSignals(True)
        idx = self.lyric_style_combo.findData(self.settings.lyrics_style)
        if idx >= 0:
            self.lyric_style_combo.setCurrentIndex(idx)
        self.lyric_style_combo.blockSignals(False)

    def _update_output_label(self) -> None:
        out_str = self.settings.output_dir
        name = Path(out_str).name or out_str
        self.open_output_btn.setText(f"輸出：{name}")
        self.open_output_btn.setToolTip(f"開啟輸出資料夾：{out_str}")

    def _choose_output_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "選擇輸出資料夾", self.settings.output_dir)
        if chosen:
            self._save_persisted_settings(output_dir=chosen)
            self.pipeline.update_settings(self.settings)
            self._update_output_label()
            self.toast.show_toast("已更新預設輸出資料夾", level="success")

    def _commit_dialog_settings(self, updated: AppSettings) -> None:
        old_style = self.settings.lyrics_style
        old_digits = self.settings.lrc_ms_digits
        old_theme = self.settings.theme_mode
        old_preset = self.settings.theme_preset
        old_accent = self.settings.adaptive_accent
        old_accent_color = self.settings.accent_color
        old_font_size = self.settings.ui_font_size
        self._persisted_settings = updated
        self.settings = updated
        self.pipeline.update_settings(self.settings)
        save_settings(self._persisted_settings, path=self._settings_path)
        self._update_output_label()
        self._sync_style_combo_to_settings()
        self._sync_mode_ui()
        self._sync_offset_controls()
        font_px = 14 if self.settings.ui_font_size == 14 else 12
        if (
            self.settings.theme_mode != old_theme
            or self.settings.theme_preset != old_preset
            or self.settings.adaptive_accent != old_accent
            or self.settings.accent_color != old_accent_color
            or self.settings.ui_font_size != old_font_size
            or self._last_theme_key != (self._is_dark, self.settings.theme_preset, self._current_accent, font_px)
        ):
            self._apply_theme()
        else:
            self._refresh_status_pills()
        if self._current_bundle is not None:
            self._refresh_quality_badge(self._current_bundle)
        if self.settings.lyrics_style != old_style or self.settings.lrc_ms_digits != old_digits:
            self._reformat_current_candidates()
        self.toast.show_toast("已套用設定", level="success")

    def _open_settings(self, _checked: bool = False, category_index: int = 0) -> None:
        cover_accent = (
            extract_cover_accent(self._current_cover.data, is_dark=self._is_dark)
            if self._current_cover is not None
            else None
        )
        dlg = SettingsDialog(
            self.settings,
            parent=self,
            accent_hex=cover_accent,
            on_preview_theme=lambda m, p, a, c, fs: self.apply_theme_settings(
                theme_mode=m, theme_preset=p, adaptive_accent=a, accent_color=c, ui_font_size=fs
            ),
            on_check_updates=lambda repo, cb=None: self.check_for_updates_async(
                silent=False, repo_override=repo, on_status=cb
            ),
        )
        if 0 <= category_index < len(dlg.nav_buttons):
            dlg.select_category(category_index)
        if dlg.exec():
            self._commit_dialog_settings(dlg.result_settings())

    def _open_output_dir(self) -> None:
        out_dir = Path(self.settings.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(out_dir)))

    # --- Drag & Drop / Local File Selection ---

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    p = Path(url.toLocalFile())
                    if p.is_dir():
                        event.acceptProposedAction()
                        self.drop_overlay.show_hint(
                            "放開以載入資料夾",
                            p.name,
                            icon_name="folder",
                            icon_color=self._palette.accent,
                        )
                        return
                    ext = p.suffix.lower()
                    if ext in SUPPORTED_IMAGE_EXTS:
                        event.acceptProposedAction()
                        self.drop_overlay.show_hint(
                            "放開以更換封面",
                            p.name,
                            icon_name="sparkles",
                            icon_color=self._palette.accent,
                        )
                        return
                    if ext in SUPPORTED_AUDIO_EXTS:
                        event.acceptProposedAction()
                        self.drop_overlay.show_hint(
                            "放開以載入音檔",
                            p.name,
                            icon_name="music",
                            icon_color=self._palette.accent,
                        )
                        return
        event.ignore()

    def dragLeaveEvent(self, event: Any) -> None:
        self.drop_overlay.hide_hint()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.drop_overlay.hide_hint()
        for url in event.mimeData().urls():
            if url.isLocalFile():
                p = Path(url.toLocalFile())
                if p.is_dir():
                    self.load_batch_folder(p)
                    event.acceptProposedAction()
                    return
                ext = p.suffix.lower()
                if ext in SUPPORTED_IMAGE_EXTS and p.is_file():
                    self._apply_dropped_cover_file(p)
                    event.acceptProposedAction()
                    return
                if ext in SUPPORTED_AUDIO_EXTS and p.is_file():
                    self.load_local_file(p)
                    event.acceptProposedAction()
                    return

    def _apply_dropped_cover_file(self, path: Path) -> None:
        try:
            cover = load_cover_from_file(path)
            self._set_cover(cover)
            self._on_editor_field_changed()
            self.status_label.setText(f"已套用拖放封面：{path.name} ({cover.width}×{cover.height})")
            self.toast.show_toast(f"已套用封面：{path.name}", level="success")
        except Exception as exc:
            QMessageBox.warning(self, "讀取封面失敗", str(exc))

    def _pick_local_file(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "選擇本地音訊檔案",
            "",
            "音訊檔案 (*.flac *.mp3 *.m4a *.wav *.ogg *.opus);;所有檔案 (*.*)",
        )
        if chosen:
            self.load_local_file(Path(chosen))

    def load_local_file(self, path: Path) -> None:
        """Switch to local mode, inspect file specs, and trigger GD search from filename."""
        self.set_mode("local")
        self._local_audio_path = path
        query, exp_artist, exp_title = parse_filename_query(path)
        self.local_search_input.setText(query)
        self.local_search_input.setCursorPosition(0)
        local_dur: float | None = None
        self._original_meta = {}
        try:
            q, meta = read_local_audio_info(path)
            local_dur = q.duration_sec
            self._original_meta = dict(meta)
            label_text = f"{path.name} ({q.quality_label()})"
            self.local_file_label.setText(label_text)
            self.local_file_label.setToolTip(f"{path}\n{q.quality_label()}")
            self._suppress_editor_sync = True
            if meta.get("title"):
                self.title_edit.setText(meta["title"])
            if meta.get("artist"):
                self.artist_edit.setText(meta["artist"])
            if meta.get("album"):
                self.album_edit.setText(meta["album"])
            self.track_num_edit.setText(meta.get("track_number", ""))
            self.year_edit.setText(meta.get("year", ""))
            self.album_artist_edit.setText(meta.get("album_artist", ""))
            self._suppress_editor_sync = False
        except Exception:
            self.local_file_label.setText(path.name)
            self.local_file_label.setToolTip(str(path))

        self._sync_mode_ui()
        self._update_preview_source(str(path), local_dur)
        if query:
            self._start_search(query, "auto", expected_artist=exp_artist, expected_title=exp_title)

    # --- Search & Candidate Loading ---

    def trigger_search(self) -> None:
        self._hide_search_history_popup()
        if self._mode == "local":
            kw = self.local_search_input.text().strip()
            if not kw:
                return
            self._record_search_history(kw)
            _, exp_artist, exp_title = (
                parse_filename_query(self._local_audio_path) if self._local_audio_path else (kw, None, None)
            )
            if exp_artist and exp_title and kw != f"{exp_artist} {exp_title}":
                exp_artist, exp_title = None, None
            self._start_search(kw, "auto", expected_artist=exp_artist, expected_title=exp_title)
        elif self._mode == "gd":
            kw = self.search_input.text().strip()
            if not kw:
                return
            self._record_search_history(kw)
            self._start_search(kw, str(self.source_combo.currentData() or "auto"))

    def _start_search(
        self,
        keyword: str,
        source_mode: str,
        expected_artist: str | None = None,
        expected_title: str | None = None,
    ) -> None:
        self._launch_worker(
            self.pipeline.search_gd,
            keyword,
            source_mode,
            expected_artist,
            expected_title,
            on_success=self._on_search_finished,
            status_text=f"正在搜尋 GD「{keyword}」...",
            use_cancel_callback=True,
        )

    def _on_search_finished(self, tracks: list[GDTrack]) -> None:
        if self._mode == "gd":
            self._gd_searched = True
        self.populate_candidates(tracks)
        if not tracks:
            self._sync_mode_ui()
            self.status_label.setText("查無相符歌曲，請調整關鍵字或切換音源")
            return
        self.status_label.setText(f"找到 {len(tracks)} 筆結果，正在載入最佳匹配詳情...")
        self._suppress_table_select = True
        self.candidate_table.selectRow(0)
        self._suppress_table_select = False
        self._load_candidate_bundle(tracks[0])

    def populate_candidates(self, tracks: list[GDTrack]) -> None:
        """Render GD search candidates into the two-line candidate table."""
        self._candidates = list(tracks)
        pal = self._palette
        self._suppress_table_select = True
        self.candidate_table.setRowCount(len(tracks))
        muted = QColor(pal.muted)
        for row, t in enumerate(tracks):
            sub_parts = [p for p in (t.artist_str, t.album) if p]
            main_item = QTableWidgetItem(t.name)
            main_item.setData(ROLE_PRIMARY, t.name)
            main_item.setData(ROLE_SUBTITLE, " · ".join(sub_parts))
            main_item.setData(ROLE_DIMMED, bool(t.is_variant_penalized))
            main_item.setData(ROLE_ICON_NAME, "disc" if t.source == "joox" else "music")
            main_item.setData(
                ROLE_ICON_COLOR,
                "muted" if t.is_variant_penalized else "accent",
            )

            src_item = QTableWidgetItem(t.source_label)
            ver_item = QTableWidgetItem("Live / 改編" if t.is_variant_penalized else "錄音室原版")
            if t.is_variant_penalized:
                src_item.setForeground(muted)
                ver_item.setForeground(muted)

            self.candidate_table.setItem(row, 0, main_item)
            self.candidate_table.setItem(row, 1, src_item)
            self.candidate_table.setItem(row, 2, ver_item)
        self._suppress_table_select = False
        self.cand_table_wrap.set_empty(len(tracks) == 0)
        self._refresh_gd_queue_bar()
        if self._mode in ("gd", "local"):
            self._refresh_filter_bars()
            self.apply_sidebar_filter(self._source_filter)

    def _sync_candidate_table_selection(self, track: GDTrack) -> None:
        target_key = (track.source, track.id)
        for row, cand in enumerate(self._candidates):
            if (cand.source, cand.id) == target_key:
                if self.candidate_table.currentRow() != row:
                    self._suppress_table_select = True
                    self.candidate_table.selectRow(row)
                    self._suppress_table_select = False
                return

    def _on_candidate_selected(self) -> None:
        if self._suppress_table_select:
            return
        sel_model = self.candidate_table.selectionModel()
        if sel_model is not None and len(sel_model.selectedRows()) > 1:
            return
        row = self.candidate_table.currentRow()
        if 0 <= row < len(self._candidates):
            clicked = self._candidates[row]
            if self._mode == "gd" and self._select_probed_counterpart(clicked):
                return
            self._load_candidate_bundle(clicked)

    def _selected_candidate_rows(self) -> list[int]:
        sel_model = self.candidate_table.selectionModel()
        if sel_model is not None:
            rows = sorted({idx.row() for idx in sel_model.selectedRows() if 0 <= idx.row() < len(self._candidates)})
            if rows:
                return rows
        cur = self.candidate_table.currentRow()
        return [cur] if 0 <= cur < len(self._candidates) else []

    def _on_candidate_context_menu(self, pos: Any) -> None:
        row = self.candidate_table.rowAt(pos.y())
        if not (0 <= row < len(self._candidates)):
            return
        rows = self._selected_candidate_rows()
        if row not in rows:
            rows = [row]

        menu = StyledMenu(self)
        act_preview = menu.addAction("載入並預覽詳情")
        act_queue = menu.addAction(f"加入下載佇列（{len(rows)} 首）") if self._mode == "gd" else None
        act_copy = menu.addAction("複製「歌手 - 歌名」")

        chosen = menu.exec(self.candidate_table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen == act_preview:
            self._load_candidate_bundle(self._candidates[row])
        elif act_queue is not None and chosen == act_queue:
            self._add_selected_to_gd_queue(rows)
        elif chosen == act_copy:
            t = self._candidates[row]
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(f"{t.artist_str} - {t.name}".strip(" -"))
            self.status_label.setText(f"已複製：{t.artist_str} - {t.name}")
            self.toast.show_toast(f"已複製：{t.artist_str} - {t.name}", level="info")

    def _load_candidate_bundle(self, track: GDTrack) -> None:
        if self._mode == "local":
            if self._local_audio_path is None or not self._local_audio_path.is_file():
                QMessageBox.information(self, "提示", "請先選擇或拖放一個本地音訊檔案。")
                return
            self._launch_worker(
                self.pipeline.prepare_local_bundle,
                self._local_audio_path,
                track,
                on_success=self.apply_bundle_to_ui,
                status_text="正在取得封面與逐字歌詞...",
                use_status_callback=True,
                use_cancel_callback=True,
            )
        else:
            self._launch_worker(
                self.pipeline.prepare_gd_bundle,
                track,
                list(self._candidates),
                on_success=self.apply_bundle_to_ui,
                status_text="正在驗證最高音質與抓取逐字歌詞...",
                use_status_callback=True,
                use_cancel_callback=True,
            )
