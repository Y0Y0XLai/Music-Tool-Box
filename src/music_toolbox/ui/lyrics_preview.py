"""Dual-mode lyrics view: clean synced preview mode and raw LRC timestamp editor."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .theme import lyric_highlight_colors

_LINE_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?\]")
_WORD_TS_RE = re.compile(r"<\d{1,3}:\d{2}(?:\.\d{1,3})?>")
_META_TAG_RE = re.compile(r"^\[(?:ti|ar|al|by|offset|re|ve):.*\]$", re.IGNORECASE)


def parse_clean_lyric_lines(raw_lrc: str) -> list[tuple[float | None, str]]:
    """Parse LRC/Enhanced-LRC into ``(timestamp_sec_or_none, clean_display_text)`` entries."""
    lines: list[tuple[float | None, str]] = []
    for raw_line in (raw_lrc or "").splitlines():
        stripped = raw_line.strip()
        if not stripped or _META_TAG_RE.fullmatch(stripped):
            continue
        ts_sec: float | None = None
        m = _LINE_TS_RE.search(stripped)
        if m:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac = m.group(3) or "0"
            ms = int(frac.ljust(3, "0")[:3])
            ts_sec = mins * 60.0 + secs + ms / 1000.0
        clean = _LINE_TS_RE.sub("", stripped)
        clean = _WORD_TS_RE.sub("", clean).strip()
        if clean:
            lines.append((ts_sec, clean))
    return lines


class DualModeLyricsView(QWidget):
    """Lyrics pane offering one-click toggle between clean synced preview and raw timestamp editing."""

    lyrics_changed = Signal(str)
    seek_requested = Signal(float)
    mode_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mode = "preview"
        self._is_dark = False
        self._accent_hex = "#2563EB"
        self._parsed_lines: list[tuple[float | None, str]] = []
        self._active_row = -1
        self._syncing_editor = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        header.addStretch(1)

        self.preview_btn = QPushButton("純淨預覽")
        self.preview_btn.setCheckable(True)
        self.preview_btn.setChecked(True)
        self.preview_btn.setFixedHeight(26)
        self.preview_btn.setObjectName("ModePillBtn")
        self.preview_btn.clicked.connect(lambda: self.set_view_mode("preview"))

        self.edit_btn = QPushButton("原始碼編輯")
        self.edit_btn.setCheckable(True)
        self.edit_btn.setFixedHeight(26)
        self.edit_btn.setObjectName("ModePillBtn")
        self.edit_btn.clicked.connect(lambda: self.set_view_mode("edit"))

        header.addWidget(self.preview_btn)
        header.addWidget(self.edit_btn)
        layout.addLayout(header)

        self.stack = QStackedWidget()
        self.preview_list = QListWidget()
        self.preview_list.setWordWrap(True)
        self.preview_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.preview_list.itemClicked.connect(self._on_preview_item_clicked)

        self.raw_editor = QPlainTextEdit()
        self.raw_editor.setPlaceholderText("在此檢視或編輯含時間軸的 LRC / 逐字歌詞...")
        self.raw_editor.textChanged.connect(self._on_editor_text_changed)

        self.stack.addWidget(self.preview_list)
        self.stack.addWidget(self.raw_editor)
        layout.addWidget(self.stack, 1)

    @property
    def view_mode(self) -> str:
        return self._mode

    def set_theme_colors(self, *, is_dark: bool, accent_hex: str) -> None:
        self._is_dark = is_dark
        self._accent_hex = accent_hex
        self._apply_active_highlight()

    def set_view_mode(self, mode: str) -> None:
        if mode not in ("preview", "edit"):
            return
        changed = mode != self._mode
        self._mode = mode
        self.preview_btn.setChecked(mode == "preview")
        self.edit_btn.setChecked(mode == "edit")
        self.stack.setCurrentIndex(0 if mode == "preview" else 1)
        if mode == "preview":
            self._rebuild_preview(self.raw_editor.toPlainText())
        if changed:
            self.mode_changed.emit(mode)

    def set_lyrics(self, raw_lrc: str) -> None:
        self._syncing_editor = True
        try:
            self.raw_editor.setPlainText(raw_lrc or "")
        finally:
            self._syncing_editor = False
        self._rebuild_preview(raw_lrc or "")

    def raw_lyrics(self) -> str:
        return self.raw_editor.toPlainText()

    def _on_editor_text_changed(self) -> None:
        if self._syncing_editor:
            return
        text = self.raw_editor.toPlainText()
        self._rebuild_preview(text)
        self.lyrics_changed.emit(text)

    def _rebuild_preview(self, raw_lrc: str) -> None:
        self._parsed_lines = parse_clean_lyric_lines(raw_lrc)
        self._active_row = -1
        self.preview_list.clear()
        for ts, text in self._parsed_lines:
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, ts)
            self.preview_list.addItem(item)

    def _on_preview_item_clicked(self, item: QListWidgetItem) -> None:
        ts = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(ts, (int, float)):
            self.seek_requested.emit(float(ts))

    def set_playback_position(self, position_sec: float) -> int:
        """Highlight the active lyric line for ``position_sec`` and return its row index (or -1)."""
        target = -1
        for idx, (ts, _txt) in enumerate(self._parsed_lines):
            if ts is not None and ts <= position_sec + 0.05:
                target = idx
        if target != self._active_row:
            self._active_row = target
            self._apply_active_highlight()
            if 0 <= target < self.preview_list.count():
                self.preview_list.scrollToItem(
                    self.preview_list.item(target),
                    QListWidget.ScrollHint.PositionAtCenter,
                )
        return self._active_row

    def _apply_active_highlight(self) -> None:
        bg_col, fg_col = lyric_highlight_colors(is_dark=self._is_dark, accent_hex=self._accent_hex)
        clear_bg = QColor(0, 0, 0, 0)
        for idx in range(self.preview_list.count()):
            item = self.preview_list.item(idx)
            if item is None:
                continue
            font = item.font()
            if idx == self._active_row:
                font.setBold(True)
                item.setFont(font)
                item.setBackground(bg_col)
                item.setForeground(fg_col)
            else:
                font.setBold(False)
                item.setFont(font)
                item.setBackground(clear_bg)
                item.setData(Qt.ItemDataRole.ForegroundRole, None)
