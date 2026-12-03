"""Secondary modal dialogs: CoverLightboxDialog, UpdateDialog, and CloseConfirmDialog."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ..config import get_app_root
from ..formatting import format_bytes, format_speed
from ..models import CloseBehavior, CoverArt
from ..updater import APP_VERSION, ReleaseInfo, download_update_asset, install_update_and_restart
from .icons import make_pixmap
from .theme import ThemePalette
from .win_chrome import apply_windows_titlebar_theme
from .workers import TaskWorker


def _rounded_large_cover(pix: QPixmap, max_side: int = 384, radius: int = 12) -> QPixmap:
    dpr = 2
    scaled = pix.scaled(
        max_side * dpr,
        max_side * dpr,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    out = QPixmap(scaled.size())
    out.fill(Qt.GlobalColor.transparent)
    out.setDevicePixelRatio(float(dpr))
    w_pt = scaled.width() / dpr
    h_pt = scaled.height() / dpr
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(0.0, 0.0, w_pt, h_pt, float(radius), float(radius))
    p.setClipPath(path)
    p.drawPixmap(
        QRectF(0.0, 0.0, w_pt, h_pt),
        scaled,
        QRectF(0.0, 0.0, float(scaled.width()), float(scaled.height())),
    )
    p.setClipping(False)
    p.setPen(QPen(QColor(128, 128, 128, 48), 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(0.5, 0.5, w_pt - 1.0, h_pt - 1.0), float(radius), float(radius))
    p.end()
    return out


class CoverLightboxDialog(QDialog):
    """Modal preview lightbox for full-size album cover inspection, download, and replacement."""

    def __init__(
        self,
        cover: CoverArt,
        palette: ThemePalette,
        *,
        on_download: Callable[[], None] | None = None,
        on_replace: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._on_download = on_download
        self._on_replace = on_replace
        self.setWindowTitle("專輯封面檢視")
        self.setMinimumWidth(440)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = QWidget()
        body_vbox = QVBoxLayout(body)
        body_vbox.setContentsMargins(24, 24, 24, 20)
        body_vbox.setSpacing(12)

        img_card = QFrame()
        img_card.setObjectName("CoverLightboxCard")
        img_box = QVBoxLayout(img_card)
        img_box.setContentsMargins(12, 12, 12, 12)
        img_box.setAlignment(Qt.AlignmentFlag.AlignCenter)

        preview_lbl = QLabel()
        preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = QPixmap()
        if pix.loadFromData(cover.data):
            pm = _rounded_large_cover(pix, max_side=384, radius=12)
            preview_lbl.setPixmap(pm)
        else:
            preview_lbl.setText("無法預覽封面圖片")
        img_box.addWidget(preview_lbl)

        fmt = cover.mime.split("/")[-1].upper()
        info_lbl = QLabel(f"{cover.width} × {cover.height} · {fmt} · {format_bytes(len(cover.data))}")
        info_lbl.setObjectName("MutedLabel")
        info_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        body_vbox.addWidget(img_card)
        body_vbox.addWidget(info_lbl)
        root.addWidget(body, 1)

        footer = QFrame()
        footer.setObjectName("StatusBar")
        foot = QHBoxLayout(footer)
        foot.setContentsMargins(16, 12, 16, 12)
        foot.setSpacing(8)

        dl_btn = QPushButton("下載封面")
        dl_btn.clicked.connect(self._handle_download)
        self.download_btn = dl_btn

        rep_btn = QPushButton("更換封面...")
        rep_btn.clicked.connect(self._handle_replace)

        close_btn = QPushButton("關閉")
        close_btn.setObjectName("PrimaryButton")
        close_btn.clicked.connect(self.accept)

        foot.addWidget(dl_btn)
        foot.addWidget(rep_btn)
        foot.addStretch(1)
        foot.addWidget(close_btn)
        root.addWidget(footer)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        apply_windows_titlebar_theme(
            self,
            is_dark=self._palette.is_dark,
            caption_hex=self._palette.chrome,
            text_hex=self._palette.text,
            border_hex=self._palette.hairline,
        )

    def _handle_download(self) -> None:
        if self._on_download is not None:
            self._on_download()

    def _handle_replace(self) -> None:
        self.accept()
        if self._on_replace is not None:
            self._on_replace()


class UpdateDialog(QDialog):
    """Software update dialog with SHA-256 verification, progress bar, and auto-restart."""

    def __init__(
        self,
        release: ReleaseInfo,
        palette: ThemePalette,
        *,
        current_version: str = APP_VERSION,
        app_root: Path | None = None,
        is_frozen: bool | None = None,
        on_skip_version: Callable[[str], None] | None = None,
        on_restart_requested: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.release = release
        self._palette = palette
        self._current_version = current_version
        self._app_root = app_root or get_app_root()
        self._is_frozen = bool(getattr(sys, "frozen", False)) if is_frozen is None else bool(is_frozen)
        self._on_skip = on_skip_version
        self._on_restart = on_restart_requested
        self._worker: TaskWorker | None = None

        self.setWindowTitle("軟體更新")
        self.setMinimumWidth(520)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = QWidget()
        vbox = QVBoxLayout(body)
        vbox.setContentsMargins(24, 20, 24, 20)
        vbox.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        icon_lbl = QLabel()
        icon_lbl.setFixedSize(36, 36)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setPixmap(make_pixmap("arrow_up_circle", palette.accent, size=32))

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(4)
        self.heading_label = QLabel(f"發現新版本 v{release.version}")
        self.heading_label.setStyleSheet("font-size: 16px; font-weight: 700;")
        sub_txt = f"目前版本 v{current_version}"
        if release.title and release.title != release.tag_name:
            sub_txt = f"{sub_txt} · {release.title}"
        self.sub_label = QLabel(sub_txt)
        self.sub_label.setObjectName("MutedLabel")
        title_col.addWidget(self.heading_label)
        title_col.addWidget(self.sub_label)
        hdr.addWidget(icon_lbl)
        hdr.addLayout(title_col, 1)
        vbox.addLayout(hdr)

        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setReadOnly(True)
        self.notes_edit.setMinimumHeight(160)
        self.notes_edit.setPlainText(release.body or "此版本包含效能優化與錯誤修正。")
        vbox.addWidget(self.notes_edit, 1)

        meta_parts: list[str] = []
        if release.asset_name:
            meta_parts.append(release.asset_name)
        if release.asset_size > 0:
            meta_parts.append(format_bytes(release.asset_size))
        if release.sha256_url:
            meta_parts.append("SHA-256 校驗")
        if release.asset_url and not self._is_frozen:
            meta_parts.append("原始碼模式請至 Releases 下載或執行 git pull")
        self.asset_info_label = QLabel(" · ".join(meta_parts) if meta_parts else "請前往 GitHub Releases 頁面檢視檔案")
        self.asset_info_label.setObjectName("MutedLabel")
        self.asset_info_label.setWordWrap(True)
        vbox.addWidget(self.asset_info_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("UpdateProgress")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        vbox.addWidget(self.progress_bar)

        self.dl_status_label = QLabel("")
        self.dl_status_label.setObjectName("MutedLabel")
        self.dl_status_label.setVisible(False)
        vbox.addWidget(self.dl_status_label)

        root.addWidget(body, 1)

        footer = QFrame()
        footer.setObjectName("StatusBar")
        foot = QHBoxLayout(footer)
        foot.setContentsMargins(16, 12, 16, 12)
        foot.setSpacing(8)

        self.skip_btn = QPushButton("略過此版本")
        self.skip_btn.clicked.connect(self._handle_skip)

        self.web_btn = QPushButton("發行說明")
        self.web_btn.setVisible(bool(release.html_url))
        self.web_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.release.html_url)))

        self.later_btn = QPushButton("稍後提醒")
        self.later_btn.clicked.connect(self.reject)

        self._can_auto_install = bool(release.asset_url) and self._is_frozen
        self.install_btn = QPushButton("下載並安裝" if self._can_auto_install else "前往下載頁面")
        self.install_btn.setObjectName("PrimaryButton")
        self.install_btn.clicked.connect(self._handle_install_or_cancel)

        foot.addWidget(self.skip_btn)
        foot.addWidget(self.web_btn)
        foot.addStretch(1)
        foot.addWidget(self.later_btn)
        foot.addWidget(self.install_btn)
        root.addWidget(footer)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        apply_windows_titlebar_theme(
            self,
            is_dark=self._palette.is_dark,
            caption_hex=self._palette.chrome,
            text_hex=self._palette.text,
            border_hex=self._palette.hairline,
        )

    def _handle_skip(self) -> None:
        if self._on_skip is not None:
            self._on_skip(self.release.version)
        self.reject()

    def _handle_install_or_cancel(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self.install_btn.setEnabled(False)
            self.dl_status_label.setText("正在取消下載...")
            return

        if not self._can_auto_install:
            if self.release.html_url:
                QDesktopServices.openUrl(QUrl(self.release.html_url))
            self.accept()
            return

        self.skip_btn.setEnabled(False)
        self.later_btn.setEnabled(False)
        self.install_btn.setText("取消下載")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.dl_status_label.setText("正在連線下載更新套件...")
        self.dl_status_label.setVisible(True)

        dl_dir = Path(tempfile.gettempdir()) / "music_toolbox_updates"
        worker = TaskWorker(
            download_update_asset,
            self.release,
            dl_dir,
            parent=self,
        )
        worker.set_kwarg("progress_cb", worker.emit_progress)
        worker.set_kwarg("speed_cb", worker.emit_speed)
        worker.set_kwarg("cancel_event", worker.cancel_event)
        worker.status_changed.connect(self.dl_status_label.setText)
        worker.progress_changed.connect(self._on_download_progress)
        worker.speed_changed.connect(self._on_download_speed)
        worker.result_ready.connect(self._on_download_finished)
        worker.error_occurred.connect(self._on_download_error)
        worker.finished.connect(self._cleanup_worker)
        self._worker = worker
        worker.start()

    def _on_download_progress(self, cur: int, tot: int) -> None:
        if tot > 0:
            self.progress_bar.setRange(0, tot)
            self.progress_bar.setValue(max(0, min(tot, cur)))
        else:
            self.progress_bar.setRange(0, 0)

    def _on_download_speed(self, bps: float) -> None:
        if bps > 0:
            pct = self.progress_bar.value() if self.progress_bar.maximum() > 0 else 0
            self.dl_status_label.setText(f"正在下載更新套件... {pct}% ({format_speed(bps)})")

    def _on_download_finished(self, pkg_path: Path) -> None:
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.dl_status_label.setText("正在解壓縮並準備自動重啟...")
        QApplication.processEvents()
        try:
            install_update_and_restart(
                pkg_path,
                app_root=self._app_root,
                is_frozen=self._is_frozen,
                cleanup_package=True,
            )
        except Exception as exc:
            self._on_download_failed(str(exc) or exc.__class__.__name__)
            return
        self.accept()
        if self._on_restart is not None:
            self._on_restart()

    def _on_download_error(self, msg: str) -> None:
        if self._worker is not None and self._worker.cancel_event.is_set():
            self._on_download_cancelled()
            return
        self._on_download_failed(msg)

    def _on_download_failed(self, msg: str) -> None:
        self.progress_bar.setVisible(False)
        self.dl_status_label.setText(f"更新失敗：{msg}")
        self.skip_btn.setEnabled(True)
        self.later_btn.setEnabled(True)
        self.install_btn.setEnabled(True)
        self.install_btn.setText("重試下載")

    def _on_download_cancelled(self) -> None:
        self.progress_bar.setVisible(False)
        self.dl_status_label.setText("已取消下載更新")
        self.skip_btn.setEnabled(True)
        self.later_btn.setEnabled(True)
        self.install_btn.setEnabled(True)
        self.install_btn.setText("下載並安裝")

    def _cleanup_worker(self) -> None:
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None

    def closeEvent(self, event: Any) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(1500)
        super().closeEvent(event)


class CloseConfirmDialog(QDialog):
    """Standard desktop close confirmation dialog (minimize to tray vs exit + don't ask again)."""

    def __init__(
        self,
        palette: ThemePalette,
        *,
        has_active_task: bool = False,
        show_remember: bool = True,
        default_behavior: CloseBehavior = CloseBehavior.MINIMIZE_TO_TRAY,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._show_remember = bool(show_remember)
        self.setWindowTitle("關閉提示")
        self.setMinimumWidth(360)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = QWidget()
        vbox = QVBoxLayout(body)
        vbox.setContentsMargins(24, 20, 24, 16)
        vbox.setSpacing(12)

        msg = "仍有任務進行中" if has_active_task else "關閉視窗時"
        self.prompt_label = QLabel(msg)
        self.prompt_label.setStyleSheet("font-weight: 600;")
        self.prompt_label.setWordWrap(True)
        vbox.addWidget(self.prompt_label)

        radio_col = QVBoxLayout()
        radio_col.setContentsMargins(4, 2, 4, 2)
        radio_col.setSpacing(10)
        self.tray_radio = QRadioButton("縮小至系統匣")
        self.exit_radio = QRadioButton("直接退出")
        if default_behavior == CloseBehavior.EXIT:
            self.exit_radio.setChecked(True)
        else:
            self.tray_radio.setChecked(True)
        radio_col.addWidget(self.tray_radio)
        radio_col.addWidget(self.exit_radio)
        vbox.addLayout(radio_col)

        self.remember_cb = QCheckBox("不再提示")
        self.remember_cb.setToolTip("可於設定中修改")
        self.remember_cb.setVisible(show_remember)
        vbox.addWidget(self.remember_cb)

        root.addWidget(body, 1)

        footer = QFrame()
        footer.setObjectName("StatusBar")
        foot = QHBoxLayout(footer)
        foot.setContentsMargins(16, 12, 16, 12)
        foot.setSpacing(8)
        foot.addStretch(1)

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)

        self.ok_btn = QPushButton("確定")
        self.ok_btn.setObjectName("PrimaryButton")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self.accept)

        foot.addWidget(self.cancel_btn)
        foot.addWidget(self.ok_btn)
        root.addWidget(footer)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        apply_windows_titlebar_theme(
            self,
            is_dark=self._palette.is_dark,
            caption_hex=self._palette.chrome,
            text_hex=self._palette.text,
            border_hex=self._palette.hairline,
        )

    @property
    def selected_behavior(self) -> CloseBehavior:
        return CloseBehavior.EXIT if self.exit_radio.isChecked() else CloseBehavior.MINIMIZE_TO_TRAY

    @property
    def remember_choice(self) -> bool:
        return bool(self._show_remember and self.remember_cb.isChecked())
