"""Batch folder completion controller: table management, right-pane sync, matching, and single-item rematch."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox, QTableWidgetItem

from ..audio_probe import parse_filename_query, read_local_audio_info
from ..models import BatchItem, GDQueueItem, TrackBundle
from ..pipeline import scan_audio_folder
from .widgets import ROLE_ICON_COLOR, ROLE_ICON_NAME, ROLE_PRIMARY, ROLE_SUBTITLE, StyledMenu


def _batch_item_state(item: BatchItem) -> str:
    if item.status == "已備妥":
        return "ready"
    if item.status.startswith("已完成") or item.status.startswith("已跳過"):
        return "done"
    if item.status.startswith("失敗") or bool(item.error):
        return "failed"
    return "pending"


class _BatchMixin:
    """Batch folder scanning, row state, right-pane editing sync, and batch matching methods."""

    def _pick_batch_folder(self) -> None:
        start_dir = str(self._batch_folder) if self._batch_folder else ""
        chosen = QFileDialog.getExistingDirectory(self, "選擇要批次補全的音訊資料夾", start_dir)
        if chosen:
            self.load_batch_folder(Path(chosen))

    def _rescan_batch_folder(self) -> None:
        if self._batch_folder is not None and self._batch_folder.is_dir():
            self.load_batch_folder(self._batch_folder)

    def load_batch_folder(self, folder: Path) -> None:
        """Scan `folder` for audio files and populate the batch table."""
        self.set_mode("batch")
        self._batch_folder = folder
        self._active_batch_idx = None
        paths = scan_audio_folder(folder, recursive=self.batch_recursive_cb.isChecked())
        self._batch_items = [BatchItem(audio_path=p) for p in paths]
        self.batch_folder_label.setText(folder.name)
        self._populate_batch_table()
        self.batch_match_btn.setEnabled(bool(self._batch_items))
        self._sync_mode_ui()
        self._update_batch_counts()
        self._update_export_enabled()
        self.status_label.setText(
            f"已載入資料夾 {folder.name} 共 {len(paths)} 首" if paths else "該資料夾內沒有支援的音訊檔案"
        )

    def _populate_batch_table(self) -> None:
        self._suppress_batch_events = True
        self.batch_table.setRowCount(len(self._batch_items))
        for row, item in enumerate(self._batch_items):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Checked if item.checked else Qt.CheckState.Unchecked)
            self.batch_table.setItem(row, 0, chk)
            self._refresh_batch_row(row, item)
        self._suppress_batch_events = False
        self.batch_table_wrap.set_empty(len(self._batch_items) == 0)
        if self._mode == "batch":
            self.apply_sidebar_filter(self._batch_filter)

    @staticmethod
    def _batch_match_summary(item: BatchItem) -> str:
        if item.bundle is None:
            return "尚未匹配"
        artist = item.edited_artist or item.bundle.selected_track.artist_str
        title = item.edited_title or item.bundle.selected_track.name
        return f"{artist} - {title}".strip(" -")

    @staticmethod
    def _batch_lyric_summary(item: BatchItem) -> str:
        if item.bundle is None or item.bundle.lyrics is None:
            return "-"
        lyr = item.bundle.lyrics
        if not lyr.is_verbatim:
            return "逐行"
        if lyr.censor_count > 0:
            return f"逐字 (含*{lyr.censor_count})"
        if lyr.uncensored_from:
            return "逐字 (已還原*)"
        return "逐字"

    def _refresh_batch_row(self, row: int, item: BatchItem) -> None:
        if not (0 <= row < self.batch_table.rowCount()):
            return
        pal = self._palette
        self._suppress_batch_events = True
        chk_item = self.batch_table.item(row, 0)
        if chk_item is not None:
            chk_item.setCheckState(Qt.CheckState.Checked if item.checked else Qt.CheckState.Unchecked)

        is_hires = bool(item.bundle and item.bundle.local_quality and item.bundle.local_quality.is_24bit_lossless)
        st = _batch_item_state(item)
        main_cell = QTableWidgetItem(item.audio_path.name)
        main_cell.setData(ROLE_PRIMARY, item.audio_path.name)
        main_cell.setData(ROLE_SUBTITLE, self._batch_match_summary(item))
        main_cell.setData(ROLE_ICON_NAME, "disc" if is_hires else "music")
        main_cell.setData(ROLE_ICON_COLOR, {"done": "success", "ready": "accent"}.get(st, "muted"))
        self.batch_table.setItem(row, 1, main_cell)
        self.batch_table.setItem(row, 2, QTableWidgetItem(self._batch_lyric_summary(item)))

        status_item = QTableWidgetItem(item.status)
        status_color = {"failed": pal.error, "done": pal.success, "ready": pal.accent}.get(st)
        if item.status.startswith("已跳過"):
            status_color = pal.warning
        if status_color:
            status_item.setForeground(QColor(status_color))
        self.batch_table.setItem(row, 3, status_item)
        self._suppress_batch_events = False

    def _retheme_batch_status_colors(self) -> None:
        pal = self._palette
        for row, item in enumerate(self._batch_items):
            if row >= self.batch_table.rowCount():
                break
            status_item = self.batch_table.item(row, 3)
            if status_item is None:
                continue
            st = _batch_item_state(item)
            status_color = {"failed": pal.error, "done": pal.success, "ready": pal.accent}.get(st)
            if item.status.startswith("已跳過"):
                status_color = pal.warning
            if status_color:
                status_item.setForeground(QColor(status_color))

    def _on_batch_cell_changed(self, row: int, col: int) -> None:
        if self._suppress_batch_events or col != 0 or not (0 <= row < len(self._batch_items)):
            return
        cell = self.batch_table.item(row, 0)
        if cell is not None:
            self._batch_items[row].checked = cell.checkState() == Qt.CheckState.Checked
            self._update_batch_counts()
            self._update_export_enabled()

    def _toggle_batch_select_all(self) -> None:
        if not self._batch_items:
            return
        new_state = any(not item.checked for item in self._batch_items)
        self._suppress_batch_events = True
        for row, item in enumerate(self._batch_items):
            item.checked = new_state
            cell = self.batch_table.item(row, 0)
            if cell is not None:
                cell.setCheckState(Qt.CheckState.Checked if new_state else Qt.CheckState.Unchecked)
        self._suppress_batch_events = False
        self._update_batch_counts()
        self._update_export_enabled()

    def _update_batch_counts(self) -> None:
        checked = sum(1 for it in self._batch_items if it.checked)
        total = len(self._batch_items)
        failed = sum(1 for it in self._batch_items if _batch_item_state(it) == "failed")
        self.batch_count_label.setText(f"{checked} / {total} 首")
        busy = self._workers.is_busy()
        self.batch_retry_failed_btn.setEnabled(not busy and failed > 0)
        if self._mode == "batch":
            self._refresh_filter_bars()

    def _sync_right_pane_to_active_batch_item(self) -> None:
        if self._suppress_editor_sync or self._active_batch_idx is None:
            return
        if not (0 <= self._active_batch_idx < len(self._batch_items)):
            return
        item = self._batch_items[self._active_batch_idx]
        if item.bundle is None:
            return
        item.edited_title = self.title_edit.text().strip()
        item.edited_artist = self.artist_edit.text().strip()
        item.edited_album = self.album_edit.text().strip()
        item.edited_track_number = self.track_num_edit.text().strip()
        item.edited_year = self.year_edit.text().strip()
        item.edited_album_artist = self.album_artist_edit.text().strip()
        item.edited_lyrics = self.lyrics_edit.toPlainText()
        item.edited_cover = self._current_cover
        self._refresh_batch_row(self._active_batch_idx, item)

    def _on_editor_field_changed(self) -> None:
        self.save_lyrics_btn.setEnabled(bool(self.lyrics_edit.toPlainText().strip()))
        self._refresh_tag_diff()
        if self._mode == "batch" and not self._suppress_editor_sync:
            self._sync_right_pane_to_active_batch_item()

    def _apply_batch_item_to_right_pane(self, item: BatchItem) -> None:
        if item.bundle is None:
            self._show_unmatched_batch_preview(item)
            return
        self.apply_bundle_to_ui(item.bundle, apply_cover=False)
        self._suppress_editor_sync = True
        self.title_edit.setText(item.edited_title)
        self.artist_edit.setText(item.edited_artist)
        self.album_edit.setText(item.edited_album)
        orig = item.bundle.original_meta or {}
        self.track_num_edit.setText(item.edited_track_number or orig.get("track_number", ""))
        self.year_edit.setText(item.edited_year or orig.get("year", ""))
        self.album_artist_edit.setText(item.edited_album_artist or orig.get("album_artist", ""))
        self.lyrics_edit.setPlainText(item.edited_lyrics)
        self._set_cover(item.edited_cover)
        self._suppress_editor_sync = False
        self.save_lyrics_btn.setEnabled(bool(self.lyrics_edit.toPlainText().strip()))
        self._refresh_tag_diff()

    def _on_batch_row_selected(self) -> None:
        if self._suppress_batch_events:
            return
        self._sync_right_pane_to_active_batch_item()
        row = self.batch_table.currentRow()
        if not (0 <= row < len(self._batch_items)):
            return
        self._active_batch_idx = row
        self._apply_batch_item_to_right_pane(self._batch_items[row])

    def _show_unmatched_batch_preview(self, item: BatchItem) -> None:
        self._current_bundle = None
        self._suppress_editor_sync = True
        _, exp_artist, exp_title = parse_filename_query(item.audio_path)
        self.title_edit.setText(exp_title or item.audio_path.stem)
        self.artist_edit.setText(exp_artist or "")
        self.album_edit.setText("")
        self.track_num_edit.setText("")
        self.year_edit.setText("")
        self.album_artist_edit.setText("")
        self.quality_badge.set_options([])
        self._set_cover(None)
        self._populate_lyric_candidates([], None)
        local_dur: float | None = None
        self._original_meta = {}
        try:
            q, meta = read_local_audio_info(item.audio_path)
            local_dur = q.duration_sec
            self._original_meta = dict(meta)
            self.track_num_edit.setText(meta.get("track_number", ""))
            self.year_edit.setText(meta.get("year", ""))
            self.album_artist_edit.setText(meta.get("album_artist", ""))
            self.quality_badge.setText(f"本地音質：{q.quality_label()}")
            self._set_widget_prop(self.quality_badge, "qualityState", "hi_res" if q.is_24bit_lossless else "standard")
        except Exception:
            self.quality_badge.setText(f"本地音檔：{item.audio_path.name}")
            self._set_widget_prop(self.quality_badge, "qualityState", "neutral")
        self.quality_badge.setToolTip(self.quality_badge.text())
        self.selection_note_label.setText(item.error or "")
        self.selection_note_label.setVisible(bool(item.error))
        self._update_preview_source(str(item.audio_path), local_dur)
        self._suppress_editor_sync = False
        self._refresh_tag_diff()
        self._update_export_enabled()

    def _on_batch_item_updated(self, row: int, item: Any) -> None:
        if isinstance(item, GDQueueItem):
            self._on_gd_queue_item_updated(row, item)
            return
        self._refresh_batch_row(row, item)
        self._update_batch_counts()
        # Only populate right pane when the active row transitions to a newly matched bundle
        if (
            self._mode == "batch"
            and row == self._active_batch_idx
            and item.bundle is not None
            and item.bundle is not self._current_bundle
        ):
            self._apply_batch_item_to_right_pane(item)

    def _trigger_batch_match(self) -> None:
        if not any(it.checked for it in self._batch_items):
            QMessageBox.information(self, "提示", "請先勾選至少一首待匹配歌曲。")
            return
        self._sync_right_pane_to_active_batch_item()
        self._launch_worker(
            self.pipeline.run_batch_match,
            self._batch_items,
            on_success=self._on_batch_match_finished,
            status_text="正在批次匹配歌曲資訊與逐字歌詞...",
            use_worker_callbacks=True,
            use_item_callback=True,
        )

    def _trigger_batch_retry_failed(self) -> None:
        if not any(_batch_item_state(it) == "failed" for it in self._batch_items):
            return
        self._sync_right_pane_to_active_batch_item()
        self._launch_worker(
            self.pipeline.run_batch_retry_failed,
            self._batch_items,
            on_success=self._on_batch_match_finished,
            status_text="正在重試失敗項目的 GD 與歌詞匹配...",
            use_worker_callbacks=True,
            use_item_callback=True,
        )

    def _on_batch_context_menu(self, pos: Any) -> None:
        row = self.batch_table.rowAt(pos.y())
        if not (0 <= row < len(self._batch_items)):
            return
        item = self._batch_items[row]
        menu = StyledMenu(self)
        act_custom = menu.addAction("自訂關鍵字重搜...")
        act_retry = menu.addAction("重試自動匹配此首")
        act_toggle = menu.addAction("切換勾選狀態")
        menu.addSeparator()
        act_reveal = menu.addAction("在檔案總管中顯示")

        chosen = menu.exec(self.batch_table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen == act_toggle:
            item.checked = not item.checked
            self._refresh_batch_row(row, item)
            self._update_batch_counts()
            self._update_export_enabled()
        elif chosen == act_reveal:
            self._reveal_in_explorer(item.audio_path)
        elif chosen == act_retry:
            query, _, _ = parse_filename_query(item.audio_path)
            self._run_single_batch_rematch(row, query or item.audio_path.stem)
        elif chosen == act_custom:
            default_q, _, _ = parse_filename_query(item.audio_path)
            text, ok = QInputDialog.getText(
                self,
                "自訂關鍵字重搜",
                f"為 {item.audio_path.name} 輸入「歌手 - 歌名」或關鍵字：",
                text=default_q or item.audio_path.stem,
            )
            if ok and text.strip():
                self._run_single_batch_rematch(row, text.strip())

    @staticmethod
    def _reveal_in_explorer(path: Path) -> None:
        try:
            subprocess.Popen(["explorer", "/select,", str(path)])
        except Exception:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _run_single_batch_rematch(self, row: int, custom_query: str) -> None:
        if not (0 <= row < len(self._batch_items)):
            return
        item = self._batch_items[row]
        item.bundle = None
        item.error = ""
        item.checked = True
        item.status = "手動重搜中..."
        self._refresh_batch_row(row, item)

        def _work(status_cb: Any = None, cancel_event: Any = None) -> TrackBundle:
            try:
                return self.pipeline.prepare_local_file_with_query(
                    item.audio_path,
                    custom_query,
                    status_cb=status_cb,
                    cancel_event=cancel_event,
                )
            except Exception as exc:
                item.error = str(exc) or exc.__class__.__name__
                item.status = f"失敗：{item.error}"
                raise

        def _done(bundle: TrackBundle) -> None:
            self.pipeline._populate_batch_item_from_bundle(item, bundle)
            self._refresh_batch_row(row, item)
            self._update_batch_counts()
            if self._mode == "batch" and row == self._active_batch_idx:
                self._apply_batch_item_to_right_pane(item)
            self.status_label.setText(f"已重新匹配：{bundle.selected_track.artist_str} - {bundle.selected_track.name}")

        self._launch_worker(
            _work,
            on_success=_done,
            status_text=f"正在手動搜尋「{custom_query}」...",
            use_status_callback=True,
            use_cancel_callback=True,
        )

    def _on_batch_match_finished(self, summary: tuple[int, int]) -> None:
        ok, failed = summary
        self._populate_batch_table()
        self._update_batch_counts()
        if self._active_batch_idx is not None and 0 <= self._active_batch_idx < len(self._batch_items):
            active = self._batch_items[self._active_batch_idx]
            if active.bundle is not None:
                self._apply_batch_item_to_right_pane(active)
        elif self._batch_items and self._batch_items[0].bundle is not None:
            self._active_batch_idx = 0
            self.batch_table.selectRow(0)
            self._apply_batch_item_to_right_pane(self._batch_items[0])
        msg = f"批次匹配完成：成功 {ok} 首，失敗 {failed} 首"
        self.status_label.setText(msg)
        self.toast.show_toast(msg, level="success" if failed == 0 else "warning")
