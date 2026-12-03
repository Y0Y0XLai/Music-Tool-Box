"""Custom Qt widgets: ToggleSwitch, ToastManager, Delegates, CommandPalette, and DropOverlay."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QKeyEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
    QValidator,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionButton,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from .icons import make_icon, make_pixmap
from .theme import ACCENT_COLOR_OPTIONS

ROLE_PRIMARY = int(Qt.ItemDataRole.UserRole) + 10
ROLE_SUBTITLE = int(Qt.ItemDataRole.UserRole) + 11
ROLE_DIMMED = int(Qt.ItemDataRole.UserRole) + 12
ROLE_ICON_NAME = int(Qt.ItemDataRole.UserRole) + 13
ROLE_ICON_COLOR = int(Qt.ItemDataRole.UserRole) + 14
ROLE_PRIMARY_COLOR = int(Qt.ItemDataRole.UserRole) + 15

ROLE_PROGRESS = int(Qt.ItemDataRole.UserRole) + 20
ROLE_TASK_STATE = int(Qt.ItemDataRole.UserRole) + 21


class NavSidebarButton(QPushButton):
    """Collapsible left-rail navigation button: [icon] [title] <stretch> [badge]."""

    def __init__(
        self,
        title: str,
        icon_name: str,
        *,
        icon_color: str = "#71717A",
        checkable: bool = True,
        tooltip: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("NavBtn")
        self.setCheckable(checkable)
        self.setFixedHeight(36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        if tooltip:
            self.setToolTip(tooltip)

        self._collapsed = False
        self._badge_count = 0
        self._icon_name = icon_name

        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(12, 0, 12, 0)
        self._row.setSpacing(8)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(20, 20)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("NavTitle")
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.badge_label = QLabel("")
        self.badge_label.setObjectName("NavBadge")
        self.badge_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.badge_label.hide()

        self._row.addWidget(self.icon_label)
        self._row.addWidget(self.title_label, 1)
        self._row.addWidget(self.badge_label)

        self.toggled.connect(self.set_active)
        self.set_active(False)
        self.set_icon(icon_name, icon_color)

    def set_active(self, active: bool) -> None:
        self.title_label.setProperty("active", "true" if active else "false")
        self.title_label.style().unpolish(self.title_label)
        self.title_label.style().polish(self.title_label)

    def set_icon(self, icon_name: str, color_hex: str, size: int = 16) -> None:
        self._icon_name = icon_name
        self.icon_label.setPixmap(make_pixmap(icon_name, color_hex, size=size))

    def set_title(self, title: str) -> None:
        self.title_label.setText(title)
        self.setAccessibleName(title)

    def set_badge_count(self, count: int) -> None:
        self._badge_count = max(0, int(count))
        self.badge_label.setText(str(self._badge_count) if self._badge_count > 0 else "")
        self.badge_label.setVisible((not self._collapsed) and self._badge_count > 0)

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self.title_label.setVisible(not self._collapsed)
        self.badge_label.setVisible((not self._collapsed) and self._badge_count > 0)
        if self._collapsed:
            self._row.setContentsMargins(0, 0, 0, 0)
            self._row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        else:
            self._row.setContentsMargins(12, 0, 12, 0)
            self._row.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)


class FilterPillBar(QFrame):
    """Lightweight horizontal inline filter pill bar placed directly above a view's table."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FilterPillBar")
        self.setFixedHeight(40)

        self._outer = QHBoxLayout(self)
        self._outer.setContentsMargins(12, 4, 12, 4)
        self._outer.setSpacing(8)

        self._pills_layout = QHBoxLayout()
        self._pills_layout.setContentsMargins(0, 0, 0, 0)
        self._pills_layout.setSpacing(4)
        self._outer.addLayout(self._pills_layout)
        self._outer.addStretch(1)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        self._pill_order: list[str] = []
        self._on_select: Callable[[str], None] | None = None
        self._right_widget: QWidget | None = None

    def set_right_widget(self, widget: QWidget | None) -> None:
        if self._right_widget is not None:
            self._outer.removeWidget(self._right_widget)
            self._right_widget = None
        if widget is not None:
            self._outer.addWidget(widget)
            self._right_widget = widget

    def set_pills(
        self,
        specs: list[tuple[str, str, int]],
        active_key: str,
        on_select: Callable[[str], None],
    ) -> None:
        self._on_select = on_select
        new_keys = [k for k, _, _ in specs]
        if new_keys == self._pill_order:
            for key, title, count in specs:
                btn = self._buttons[key]
                btn.setText(f"{title} ({count})" if (count > 0 or key == "all") else title)
                btn.setChecked(key == active_key)
            return

        for btn in list(self._group.buttons()):
            self._group.removeButton(btn)
        while self._pills_layout.count():
            item = self._pills_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._buttons.clear()
        self._pill_order = new_keys

        for key, title, count in specs:
            label = f"{title} ({count})" if (count > 0 or key == "all") else title
            btn = QPushButton(label)
            btn.setObjectName("FilterPill")
            btn.setCheckable(True)
            btn.setChecked(key == active_key)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, k=key: self._handle_click(k))
            self._group.addButton(btn)
            self._pills_layout.addWidget(btn)
            self._buttons[key] = btn

    def _handle_click(self, key: str) -> None:
        if self._on_select is not None:
            self._on_select(key)


class TableWithEmptyState(QWidget):
    """Wraps a table widget with a clean centered empty-state guide when rowCount() == 0."""

    def __init__(self, table: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.table = table
        self._icon_name = "music"
        self._cta_cb: Callable[[], None] | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.stack = QStackedWidget()
        root.addWidget(self.stack)

        self.empty_pane = QFrame()
        self.empty_pane.setObjectName("EmptyStatePane")
        outer = QHBoxLayout(self.empty_pane)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)

        inner = QWidget()
        inner.setObjectName("ToolbarPage")
        inner.setMaximumWidth(400)
        vbox = QVBoxLayout(inner)
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.setSpacing(8)
        vbox.addStretch(1)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(40, 40)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vbox.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignHCenter)

        self.title_label = QLabel("")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setStyleSheet("font-size: 16px; font-weight: 600;")
        vbox.addWidget(self.title_label)

        self.subtitle_label = QLabel("")
        self.subtitle_label.setObjectName("MutedLabel")
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        vbox.addWidget(self.subtitle_label)

        self.cta_btn = QPushButton("")
        self.cta_btn.setObjectName("PrimaryButton")
        self.cta_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cta_btn.clicked.connect(self._on_cta_clicked)
        self.cta_btn.hide()
        vbox.addSpacing(4)
        vbox.addWidget(self.cta_btn, 0, Qt.AlignmentFlag.AlignHCenter)

        vbox.addStretch(1)
        outer.addWidget(inner, 8)
        outer.addStretch(1)
        self.stack.addWidget(self.empty_pane)
        self.stack.addWidget(table)

    def _on_cta_clicked(self) -> None:
        if self._cta_cb is not None:
            self._cta_cb()

    def set_content(
        self,
        title: str,
        subtitle: str,
        icon_name: str,
        *,
        cta_text: str = "",
        on_cta: Callable[[], None] | None = None,
    ) -> None:
        self._icon_name = icon_name
        self.title_label.setText(title)
        self.subtitle_label.setText(subtitle)
        self.subtitle_label.setVisible(bool(subtitle))
        self._cta_cb = on_cta
        if cta_text and on_cta is not None:
            self.cta_btn.setText(cta_text)
            self.cta_btn.show()
        else:
            self.cta_btn.hide()

    def set_icon_color(self, color_hex: str) -> None:
        self.icon_label.setPixmap(make_pixmap(self._icon_name, color_hex, size=32))

    def set_empty(self, is_empty: bool) -> None:
        self.stack.setCurrentIndex(0 if is_empty else 1)


class FluxSearchBox(QFrame):
    """Top search bar with left search icon and auto-hiding shortcut chip."""

    def __init__(
        self,
        placeholder: str,
        *,
        shortcut_hint: str = "Ctrl+F",
        accessible_name: str = "搜尋框",
        min_width: int = 220,
        max_width: int = 440,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ToolbarSearchBox")
        self.setProperty("focused", "false")
        self.setFixedHeight(32)
        self.setMinimumWidth(min_width)
        self.setMaximumWidth(max_width)

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 0, 8, 0)
        row.setSpacing(8)

        self.icon_btn = QPushButton()
        self.icon_btn.setObjectName("SearchBoxIconBtn")
        self.icon_btn.setFixedSize(20, 20)
        self.icon_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.icon_btn.setAccessibleName("執行搜尋")

        self.edit = QLineEdit()
        self.edit.setObjectName("SearchBoxInput")
        self.edit.setPlaceholderText(placeholder)
        self.edit.setAccessibleName(accessible_name)
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(self._sync_keycap)
        self.edit.installEventFilter(self)

        self.keycap = QLabel(shortcut_hint)
        self.keycap.setObjectName("KeycapHint")
        self.keycap.setFixedHeight(20)
        self.keycap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.keycap.setVisible(bool(shortcut_hint))

        row.addWidget(self.icon_btn)
        row.addWidget(self.edit, 1)
        row.addWidget(self.keycap)

    def set_icon_color(self, color_hex: str) -> None:
        self.icon_btn.setIcon(make_icon("search", color_hex, size=16))

    def _sync_keycap(self, text: str) -> None:
        self.keycap.setVisible(not bool(text) and bool(self.keycap.text()))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.edit:
            if event.type() == QEvent.Type.FocusIn:
                self.setProperty("focused", "true")
                self.style().unpolish(self)
                self.style().polish(self)
            elif event.type() == QEvent.Type.FocusOut:
                self.setProperty("focused", "false")
                self.style().unpolish(self)
                self.style().polish(self)
        return super().eventFilter(watched, event)


class ToggleSwitch(QAbstractButton):
    """Apple-proportioned pill toggle switch with QCheckBox-compatible API."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(40, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._accent_color = QColor("#007AFF")
        self._off_track = QColor("#D1D5DB")
        self._is_dark = False

    def set_theme_colors(self, *, accent_hex: str, is_dark: bool) -> None:
        self._accent_color = QColor(accent_hex)
        self._is_dark = is_dark
        self._off_track = QColor("#424246") if is_dark else QColor("#D8D8DF")
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(40, 24)

    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        checked = self.isChecked()
        enabled = self.isEnabled()

        track_color = QColor(self._accent_color if checked else self._off_track)
        if not enabled:
            track_color.setAlpha(110)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track_color)
        p.drawRoundedRect(QRectF(0.0, 0.0, float(self.width()), float(self.height())), 12.0, 12.0)

        knob_d = 16.0
        knob_x = (self.width() - knob_d - 4.0) if checked else 4.0
        knob_y = (self.height() - knob_d) / 2.0
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(knob_x, knob_y, knob_d, knob_d))
        p.end()


class ToastManager(QObject):
    """Non-intrusive floating bottom-right toast banner anchored inside a QWidget window."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self._banner = QFrame(host)
        self._banner.setObjectName("ToastBanner")
        self._banner.setProperty("toastLevel", "info")
        self._banner.setVisible(False)
        self._banner.setCursor(Qt.CursorShape.PointingHandCursor)
        self._banner.installEventFilter(self)

        row = QHBoxLayout(self._banner)
        row.setContentsMargins(12, 10, 16, 10)
        row.setSpacing(12)
        self._accent_bar = QFrame()
        self._accent_bar.setObjectName("ToastAccentBar")
        self._accent_bar.setFixedSize(4, 20)
        self._accent_bar.setProperty("toastLevel", "info")
        self._label = QLabel("")
        self._label.setWordWrap(True)
        self._label.setMaximumWidth(340)
        row.addWidget(self._accent_bar)
        row.addWidget(self._label)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._banner.hide)

        host.installEventFilter(self)

    def show_toast(self, message: str, *, level: str = "info", duration_ms: int = 3200) -> None:
        self._timer.stop()
        self._banner.setProperty("toastLevel", level)
        self._banner.style().unpolish(self._banner)
        self._banner.style().polish(self._banner)
        self._accent_bar.setProperty("toastLevel", level)
        self._accent_bar.style().unpolish(self._accent_bar)
        self._accent_bar.style().polish(self._accent_bar)
        self._label.setText(message)
        self._banner.adjustSize()
        self._reposition()
        self._banner.show()
        self._banner.raise_()
        if duration_ms > 0:
            self._timer.start(duration_ms)

    def _reposition(self) -> None:
        hw = self._host.width()
        hh = self._host.height()
        bw = self._banner.width()
        bh = self._banner.height()
        x = max(16, hw - bw - 16)
        y = max(12, hh - bh - 96)
        self._banner.move(QPoint(x, y))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._host and event.type() == QEvent.Type.Resize:
            if self._banner.isVisible():
                self._reposition()
        elif watched is self._banner and event.type() == QEvent.Type.MouseButtonPress:
            self._timer.stop()
            self._banner.hide()
            return True
        return super().eventFilter(watched, event)


class TwoLineItemDelegate(QStyledItemDelegate):
    """Paints compact two-line cells (optional icon tile + bold title + muted subtitle)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._is_dark = False
        self._muted_color = QColor("#71717A")
        self._dimmed_color = QColor("#9CA3AF")
        self._badge_bg = QColor("#F1F3F5")
        self._accent_color = QColor("#007AFF")
        self._success_color = QColor("#34C759")
        self._warning_color = QColor("#FF9F0A")
        self._error_color = QColor("#FF3B30")
        self._font_px = 12

    def set_palette_colors(
        self,
        *,
        is_dark: bool,
        muted_hex: str,
        font_px: int = 12,
        accent_hex: str = "#007AFF",
        success_hex: str | None = None,
        warning_hex: str | None = None,
        error_hex: str | None = None,
    ) -> None:
        self._is_dark = is_dark
        self._muted_color = QColor(muted_hex)
        self._dimmed_color = QColor("#6E737D") if is_dark else QColor("#9CA3AF")
        self._badge_bg = QColor("#2C2C2E") if is_dark else QColor("#F1F3F5")
        self._accent_color = QColor(accent_hex)
        if success_hex:
            self._success_color = QColor(success_hex)
        if warning_hex:
            self._warning_color = QColor(warning_hex)
        if error_hex:
            self._error_color = QColor(error_hex)
        self._font_px = 14 if font_px == 14 else 12

    def _resolve_token_color(self, raw: Any, *, fallback: QColor) -> QColor:
        if not raw:
            return fallback
        key = str(raw)
        token_map = {
            "accent": self._accent_color,
            "muted": self._muted_color,
            "success": self._success_color,
            "warning": self._warning_color,
            "error": self._error_color,
        }
        if key in token_map:
            return token_map[key]
        return QColor(key)

    def sizeHint(self, option: QStyleOptionViewItem, index: Any) -> QSize:
        base = super().sizeHint(option, index)
        if index.data(ROLE_PRIMARY):
            min_h = 56 if self._font_px >= 14 else 52
            return QSize(base.width(), max(min_h, base.height()))
        return base

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: Any) -> None:
        primary = index.data(ROLE_PRIMARY)
        if not primary:
            super().paint(painter, option, index)
            return

        subtitle = str(index.data(ROLE_SUBTITLE) or "")
        dimmed = bool(index.data(ROLE_DIMMED))
        icon_name = index.data(ROLE_ICON_NAME)
        icon_color = self._resolve_token_color(index.data(ROLE_ICON_COLOR), fallback=self._muted_color).name()
        primary_color_raw = index.data(ROLE_PRIMARY_COLOR)

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = opt.rect.adjusted(12, 8, -12, -8)
        is_selected = bool(opt.state & QStyle.StateFlag.State_Selected)

        if is_selected and index.column() in (0, 1):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._accent_color)
            bar_h = max(16.0, float(opt.rect.height()) - 14.0)
            bar_y = float(opt.rect.top()) + (float(opt.rect.height()) - bar_h) / 2.0
            painter.drawRoundedRect(QRectF(float(opt.rect.left()) + 2.0, bar_y, 3.0, bar_h), 1.5, 1.5)

        if icon_name:
            badge_sz = 32
            bx = rect.left()
            by = rect.top() + (rect.height() - badge_sz) // 2
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._badge_bg)
            painter.drawRoundedRect(QRectF(float(bx), float(by), float(badge_sz), float(badge_sz)), 8.0, 8.0)
            pm = make_pixmap(str(icon_name), icon_color, size=16)
            painter.drawPixmap(bx + (badge_sz - 16) // 2, by + (badge_sz - 16) // 2, pm)
            rect = rect.adjusted(badge_sz + 12, 0, 0, 0)

        primary_font = QFont(opt.font)
        primary_font.setPixelSize(self._font_px)
        primary_font.setWeight(QFont.Weight.DemiBold)
        sub_font = QFont(opt.font)
        sub_font.setPixelSize(max(12, self._font_px - 1))

        if dimmed and not is_selected:
            p_color = self._dimmed_color
            s_color = self._dimmed_color
        else:
            if primary_color_raw:
                p_color = self._resolve_token_color(primary_color_raw, fallback=opt.palette.text().color())
            else:
                p_color = opt.palette.text().color()
            s_color = self._muted_color

        top_h = rect.height() // 2 if subtitle else rect.height()
        top_rect = QRect(rect.left(), rect.top(), rect.width(), top_h)

        painter.setFont(primary_font)
        painter.setPen(p_color)
        fm_top = QFontMetrics(primary_font)
        elided_top = fm_top.elidedText(str(primary), Qt.TextElideMode.ElideRight, top_rect.width())
        painter.drawText(top_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_top)

        if subtitle:
            bot_rect = QRect(rect.left(), rect.top() + top_h, rect.width(), rect.height() - top_h)
            painter.setFont(sub_font)
            painter.setPen(s_color)
            fm_bot = QFontMetrics(sub_font)
            elided_bot = fm_bot.elidedText(subtitle, Qt.TextElideMode.ElideRight, bot_rect.width())
            painter.drawText(bot_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_bot)

        painter.restore()


class TaskProgressDelegate(QStyledItemDelegate):
    """Paints segmented progress track + percentage label."""

    SEGMENTS = 12

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._accent = QColor("#007AFF")
        self._success = QColor("#34C759")
        self._warning = QColor("#FF9F0A")
        self._error = QColor("#FF3B30")
        self._track = QColor("#E8E8EE")
        self._text = QColor("#6E6E73")

    def set_theme_colors(self, *, accent_hex: str, is_dark: bool, success_hex: str, warning_hex: str, error_hex: str) -> None:
        self._accent = QColor(accent_hex)
        self._success = QColor(success_hex)
        self._warning = QColor(warning_hex)
        self._error = QColor(error_hex)
        self._track = QColor("#3A3A3C") if is_dark else QColor("#E4E4E7")
        self._text = QColor("#98989F") if is_dark else QColor("#6E6E73")

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: Any) -> None:
        raw_pct = index.data(ROLE_PROGRESS)
        if raw_pct is None:
            super().paint(painter, option, index)
            return

        pct = max(0, min(100, int(raw_pct)))
        state = str(index.data(ROLE_TASK_STATE) or "pending")

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        inner = opt.rect.adjusted(8, 8, -8, -8)
        label_w = 36
        bar_w = max(48, inner.width() - label_w - 8)
        bar_h = 4
        bar_y = inner.top() + (inner.height() - bar_h) / 2.0

        fill_color = {
            "done": self._success,
            "error": self._error,
            "skipped": self._warning,
            "active": self._accent,
        }.get(state, self._accent)
        if state == "pending" and pct == 0:
            fill_color = self._track

        filled_segs = int(round((pct / 100.0) * self.SEGMENTS))
        gap = 4.0
        seg_w = max(2.0, (bar_w - gap * (self.SEGMENTS - 1)) / self.SEGMENTS)

        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(self.SEGMENTS):
            sx = inner.left() + i * (seg_w + gap)
            painter.setBrush(fill_color if i < filled_segs else self._track)
            painter.drawRoundedRect(QRectF(sx, bar_y, seg_w, float(bar_h)), 2.0, 2.0)

        txt_rect = QRect(inner.left() + int(bar_w) + 8, inner.top(), label_w, inner.height())
        painter.setPen(self._text)
        painter.drawText(txt_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{pct}%")
        painter.restore()


@dataclass(frozen=True, slots=True)
class PaletteCommand:
    """One actionable command entry inside the Ctrl+K Command Palette."""

    title: str
    subtitle: str
    shortcut: str
    callback: Callable[[], None]


class CommandPaletteDialog(QDialog):
    """Quick keyboard command launcher (`Ctrl+K`)."""

    def __init__(self, commands: list[PaletteCommand], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("指令面板")
        self.setMinimumWidth(520)
        self.resize(520, 360)
        self.setMaximumHeight(440)
        self._all_commands = list(commands)
        self._filtered: list[PaletteCommand] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(8)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("搜尋指令")
        self.filter_edit.setAccessibleName("搜尋指令")
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.filter_edit.installEventFilter(self)
        root.addWidget(self.filter_edit)

        self.cmd_list = QListWidget()
        self.cmd_list.setObjectName("PaletteList")
        self.cmd_list.itemActivated.connect(self._execute_selected)
        root.addWidget(self.cmd_list, 1)

        self._apply_filter("")
        self.filter_edit.setFocus()

    def _apply_filter(self, text: str) -> None:
        q = text.strip().lower()
        self.cmd_list.clear()
        self._filtered.clear()
        for cmd in self._all_commands:
            hay = f"{cmd.title} {cmd.subtitle} {cmd.shortcut}".lower()
            if q and q not in hay:
                continue
            self._filtered.append(cmd)
            label = f"{cmd.title}    [{cmd.shortcut}]" if cmd.shortcut else cmd.title
            if cmd.subtitle:
                label = f"{label} — {cmd.subtitle}"
            item = QListWidgetItem(label)
            self.cmd_list.addItem(item)
        if self.cmd_list.count() > 0:
            self.cmd_list.setCurrentRow(0)

    def _execute_selected(self) -> None:
        row = self.cmd_list.currentRow()
        if 0 <= row < len(self._filtered):
            cmd = self._filtered[row]
            self.accept()
            cmd.callback()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.filter_edit and isinstance(event, QKeyEvent) and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.cmd_list.count() > 0:
                cur = self.cmd_list.currentRow()
                nxt = min(self.cmd_list.count() - 1, cur + 1) if key == Qt.Key.Key_Down else max(0, cur - 1)
                self.cmd_list.setCurrentRow(nxt)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._execute_selected()
                return True
            if key == Qt.Key.Key_Escape:
                self.reject()
                return True
        return super().eventFilter(watched, event)


def make_color_dot_icon(color_hex: str, size: int = 12) -> QIcon:
    """Create a crisp 2x circular color dot icon for menus, pills, and custom pickers."""
    dpr = 2
    px = size * dpr
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(float(dpr))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    margin = 1.0
    diam = float(size) - margin * 2.0
    p.setPen(QPen(QColor(0, 0, 0, 42), 0.75))
    p.setBrush(QColor(color_hex))
    p.drawEllipse(QRectF(margin, margin, diam, diam))
    p.end()
    return QIcon(pm)


class AccentSwatchButton(QAbstractButton):
    """Apple System Settings circular color swatch with crisp selection ring."""

    def __init__(
        self,
        color_hex: str,
        label: str,
        *,
        preset_default: str = "#007AFF",
        is_dark: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.color_hex = color_hex.upper() if color_hex else ""
        self._preset_default = preset_default
        self._is_dark = is_dark
        self.setCheckable(True)
        self.setFixedSize(24, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(label)
        self.setAccessibleName(f"主題色：{label}")

    def set_preset_default(self, hex_color: str, *, is_dark: bool) -> None:
        self._preset_default = hex_color
        self._is_dark = is_dark
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(24, 24)

    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        display_color = QColor(self.color_hex or self._preset_default)

        if self.isChecked():
            ring_pen = QPen(display_color, 2.0)
            p.setPen(ring_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(2.0, 2.0, 20.0, 20.0))
        elif self.underMouse():
            hover_col = QColor(255, 255, 255, 70) if self._is_dark else QColor(0, 0, 0, 50)
            p.setPen(QPen(hover_col, 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(2.0, 2.0, 20.0, 20.0))

        inner_border = QColor(255, 255, 255, 45) if self._is_dark else QColor(0, 0, 0, 35)
        p.setPen(QPen(inner_border, 1.0))
        p.setBrush(display_color)
        p.drawEllipse(QRectF(4.5, 4.5, 15.0, 15.0))

        # Subtle center dot indicates "Follow Theme Preset" even if hue matches an explicit swatch
        if not self.color_hex:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QRectF(10.0, 10.0, 4.0, 4.0))
        p.end()


class AccentSwatchRow(QWidget):
    """Horizontal row of Apple circular accent swatches + Custom color picker button."""

    color_changed = Signal(str)

    def __init__(
        self,
        *,
        initial_color: str = "",
        preset_default: str = "#007AFF",
        is_dark: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("TransparentWrap")
        self._color = initial_color.upper() if initial_color else ""
        self._preset_default = preset_default
        self._is_dark = is_dark
        self._swatches: list[AccentSwatchButton] = []

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        for hex_val, label in ACCENT_COLOR_OPTIONS:
            sw = AccentSwatchButton(hex_val, label, preset_default=preset_default, is_dark=is_dark)
            sw.clicked.connect(lambda _checked=False, hx=sw.color_hex: self._on_swatch_clicked(hx))
            self._group.addButton(sw)
            self._swatches.append(sw)
            row.addWidget(sw)

        row.addSpacing(4)
        self.custom_btn = QPushButton("自訂")
        self.custom_btn.setObjectName("InlineBtn")
        self.custom_btn.setCheckable(True)
        self.custom_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.custom_btn.setAccessibleName("選擇自訂主題色")
        self.custom_btn.clicked.connect(self._pick_custom_color)
        row.addWidget(self.custom_btn)

        self.set_color(self._color, emit=False)

    def current_color(self) -> str:
        return self._color

    def set_preset_default(self, hex_color: str, *, is_dark: bool = False) -> None:
        self._preset_default = hex_color
        self._is_dark = is_dark
        for sw in self._swatches:
            sw.set_preset_default(hex_color, is_dark=is_dark)
        self._sync_custom_btn()

    def set_color(self, hex_color: str, *, emit: bool = False) -> None:
        normalized = hex_color.strip().upper() if isinstance(hex_color, str) and hex_color.strip() else ""
        self._color = normalized
        matched = False
        self._group.setExclusive(False)
        for sw in self._swatches:
            hit = sw.color_hex == normalized
            sw.setChecked(hit)
            if hit:
                matched = True
        self._group.setExclusive(True)
        self.custom_btn.setChecked(bool(normalized) and not matched)
        self._sync_custom_btn()
        if emit:
            self.color_changed.emit(self._color)

    def _sync_custom_btn(self) -> None:
        is_custom = bool(self._color) and all(sw.color_hex != self._color for sw in self._swatches)
        if is_custom:
            self.custom_btn.setIcon(make_color_dot_icon(self._color, size=12))
            self.custom_btn.setChecked(True)
        else:
            self.custom_btn.setIcon(QIcon())
            self.custom_btn.setChecked(False)

    def _on_swatch_clicked(self, hex_color: str) -> None:
        self.set_color(hex_color, emit=True)

    def _pick_custom_color(self) -> None:
        initial = QColor(self._color or self._preset_default)
        chosen = QColorDialog.getColor(initial, self, "選擇自訂主題色")
        if chosen.isValid():
            self.set_color(chosen.name().upper(), emit=True)
        else:
            self._sync_custom_btn()


class DropOverlay(QFrame):
    """Non-blocking translucent drag-and-drop overlay displayed over MainWindow during file drags."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self.setObjectName("DropOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setVisible(False)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)

        card = QFrame()
        card.setObjectName("DropOverlayCard")
        card.setFixedWidth(360)
        card_row = QVBoxLayout(card)
        card_row.setContentsMargins(24, 24, 24, 24)
        card_row.setSpacing(8)
        card_row.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._icon_label = QLabel()
        self._icon_label.setFixedSize(40, 40)
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._title_label = QLabel("放開以載入檔案")
        self._title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title_label.setStyleSheet("font-size: 16px; font-weight: 700;")

        self._subtitle_label = QLabel("")
        self._subtitle_label.setObjectName("MutedLabel")
        self._subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._subtitle_label.setWordWrap(True)

        card_row.addWidget(self._icon_label, 0, Qt.AlignmentFlag.AlignHCenter)
        card_row.addWidget(self._title_label)
        card_row.addWidget(self._subtitle_label)

        outer.addWidget(card, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(1)
        host.installEventFilter(self)

    def show_hint(
        self,
        title: str,
        subtitle: str,
        *,
        icon_name: str = "folder",
        icon_color: str = "#007AFF",
    ) -> None:
        self._icon_label.setPixmap(make_pixmap(icon_name, icon_color, size=32))
        self._title_label.setText(title)
        self._subtitle_label.setText(subtitle)
        self.setGeometry(self._host.rect())
        self.show()
        self.raise_()

    def hide_hint(self) -> None:
        self.hide()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._host and event.type() == QEvent.Type.Resize and self.isVisible():
            self.setGeometry(self._host.rect())
        return super().eventFilter(watched, event)


class ClipDrawerFrame(QFrame):
    """Side drawer frame that holds an inner widget at a fixed width while sliding smoothly."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._inner: QWidget | None = None
        self._slide_width: int | None = None

    def set_inner(self, inner: QWidget) -> None:
        self._inner = inner
        inner.setParent(self)
        self._sync_inner_geometry()

    def begin_slide(self, content_width: int) -> None:
        self._slide_width = max(440, int(content_width))
        self.setMinimumWidth(0)
        self.updateGeometry()
        self._sync_inner_geometry()

    def end_slide(self, *, visible: bool) -> None:
        self._slide_width = None
        self.setMaximumWidth(16777215)
        self.setMinimumWidth(440)
        self.setVisible(visible)
        self.updateGeometry()
        self._sync_inner_geometry()

    def sizeHint(self) -> QSize:
        if self._inner is not None:
            return self._inner.sizeHint()
        return super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        if self._slide_width is not None:
            return QSize(0, 0)
        if self._inner is not None:
            return self._inner.minimumSizeHint()
        return super().minimumSizeHint()

    def _sync_inner_geometry(self) -> None:
        if self._inner is None:
            return
        cr = self.contentsRect()
        target_w = cr.width() if self._slide_width is None else max(0, self._slide_width - cr.x())
        self._inner.setGeometry(cr.x(), cr.y(), target_w, max(0, cr.height()))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._sync_inner_geometry()


_OFFSET_INPUT_RE = re.compile(r"^[+-]?\d*(?:\.\d{0,2})?$")


class StyledMenu(QMenu):
    """QMenu with translucent frameless window flags so rounded QSS borders never clip corners on Windows."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)


class SafeComboBox(QComboBox):
    """QComboBox that ignores accidental mouse-wheel changes and renders clean unclipped rounded popups."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._popup_configured = False

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()

    def _configure_popup_frame(self) -> None:
        view = self.view()
        if view is not None:
            view.setFrameShape(QFrame.Shape.NoFrame)
            view.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
            container = view.parentWidget()
            if container is not None and not self._popup_configured:
                container.setObjectName("ComboPopupContainer")
                container.setWindowFlags(
                    container.windowFlags()
                    | Qt.WindowType.FramelessWindowHint
                    | Qt.WindowType.NoDropShadowWindowHint
                )
                container.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
                container.setFrameShape(QFrame.Shape.NoFrame)
                lay = container.layout()
                if lay is not None:
                    lay.setContentsMargins(0, 0, 0, 0)
                    lay.setSpacing(0)
                self._popup_configured = True

    def showPopup(self) -> None:
        self._configure_popup_frame()
        super().showPopup()
        view = self.view()
        if view is None:
            return
        container = view.parentWidget()
        if container is None:
            return
        visible_count = min(self.count(), self.maxVisibleItems())
        if visible_count > 0:
            row_h = max(28, view.sizeHintForRow(0))
            # Account for QSS 4px top+bottom padding + 1px top+bottom border + 2px clearance
            needed_h = visible_count * row_h + 12
            if container.height() < needed_h:
                container.resize(container.width(), needed_h)
                view.resize(container.size())
        combo_bottom = self.mapToGlobal(QPoint(0, self.height())).y()
        if container.y() >= combo_bottom - 2:
            container.move(container.x(), combo_bottom + 2)


class SafeDoubleSpinBox(QDoubleSpinBox):
    """QDoubleSpinBox that ignores mouse wheel when not focused to prevent accidental edits."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.hasFocus():
            event.ignore()
            return
        super().wheelEvent(event)


class QualityBadgeButton(QPushButton):
    """Color-coded quality badge with an integrated source dropdown when multiple sources exist."""

    option_selected = Signal(int)

    def __init__(self, text: str = "未選取歌曲", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("QualityBadge")
        self.setProperty("qualityState", "neutral")
        self.setProperty("hasDropdown", "false")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._options: list[tuple[str, Any]] = []
        self._current_index: int = -1
        self.clicked.connect(self._on_clicked)

    @property
    def has_dropdown(self) -> bool:
        return len(self._options) >= 2

    def option_count(self) -> int:
        return len(self._options)

    def current_index(self) -> int:
        return self._current_index

    def option_text(self, index: int) -> str:
        if 0 <= index < len(self._options):
            return self._options[index][0]
        return ""

    def option_data(self, index: int) -> Any:
        if 0 <= index < len(self._options):
            return self._options[index][1]
        return None

    def set_options(self, items: list[tuple[str, Any]], current_index: int = 0) -> None:
        self._options = list(items)
        if not self._options:
            self._current_index = -1
        else:
            self._current_index = current_index if 0 <= current_index < len(self._options) else 0
        flag = "true" if self.has_dropdown else "false"
        if self.property("hasDropdown") != flag:
            self.setProperty("hasDropdown", flag)
            self.style().unpolish(self)
            self.style().polish(self)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self.has_dropdown else Qt.CursorShape.ArrowCursor)
        self.update()

    def select_option(self, index: int, *, emit: bool = True) -> None:
        if not (0 <= index < len(self._options)):
            return
        self._current_index = index
        self.update()
        if emit:
            self.option_selected.emit(index)

    def build_menu(self) -> QMenu:
        menu = StyledMenu(self)
        menu.setMinimumWidth(max(240, self.width()))
        check_hex = self.palette().text().color().name()
        blank_pm = QPixmap(14, 14)
        blank_pm.fill(Qt.GlobalColor.transparent)
        blank_icon = QIcon(blank_pm)
        check_icon = make_icon("check", check_hex, size=14)
        for idx, (label, _data) in enumerate(self._options):
            icon = check_icon if idx == self._current_index else blank_icon
            act = menu.addAction(icon, label)
            act.triggered.connect(lambda _checked=False, i=idx: self.select_option(i, emit=True))
        return menu

    def _on_clicked(self) -> None:
        if not self.has_dropdown:
            return
        menu = self.build_menu()
        pos = self.mapToGlobal(QPoint(0, self.height() + 4))
        menu.exec(pos)

    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.text = ""
        self.style().drawControl(QStyle.ControlElement.CE_PushButtonBevel, opt, p, self)

        left_pad = 10
        right_pad = 28 if self.has_dropdown else 10
        text_rect = QRect(left_pad, 0, max(0, self.width() - left_pad - right_pad), self.height())
        fg = opt.palette.buttonText().color()
        p.setPen(fg)
        p.setFont(self.font())
        fm = QFontMetrics(self.font())
        elided = fm.elidedText(self.text(), Qt.TextElideMode.ElideRight, text_rect.width())
        p.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)

        if self.has_dropdown:
            pm = make_pixmap("chevron_down", fg.name(), size=12)
            p.drawPixmap(self.width() - 22, (self.height() - 12) // 2, pm)
        p.end()


class LyricOffsetSpinBox(SafeDoubleSpinBox):
    """Compact 28px lyric delay adjuster: defaults to +0s, 0.1s per step, supports manual input."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CompactSpin")
        self.setRange(-60.0, 60.0)
        self.setDecimals(1)
        self.setSingleStep(0.1)
        self.setSuffix("s")
        self.setKeyboardTracking(False)
        self.setFixedWidth(84)
        self.setAccessibleName("歌詞時間延遲（秒）")
        self.setToolTip("歌詞時間延遲（正值延後、負值提前，每步 0.1s，可直接輸入）")
        self.setValue(0.0)

    def textFromValue(self, value: float) -> str:
        if abs(value) < 1e-6:
            return "+0"
        return f"{value:+.1f}"

    def valueFromText(self, text: str) -> float:
        raw = text.strip()
        if raw.endswith(("s", "S")):
            raw = raw[:-1].strip()
        if not raw or raw in ("+", "-", ".", "+.", "-."):
            return 0.0
        try:
            val = float(raw)
        except ValueError:
            return 0.0
        return 0.0 if abs(val) < 1e-6 else round(val, 1)

    def validate(self, text: str, pos: int) -> tuple[QValidator.State, str, int]:
        raw = text.strip()
        if raw.endswith(("s", "S")):
            raw = raw[:-1].strip()
        if raw in ("", "+", "-", ".", "+.", "-."):
            return (QValidator.State.Intermediate, text, pos)
        if not _OFFSET_INPUT_RE.fullmatch(raw):
            return (QValidator.State.Invalid, text, pos)
        if raw.endswith("."):
            return (QValidator.State.Intermediate, text, pos)
        try:
            val = float(raw)
        except ValueError:
            return (QValidator.State.Invalid, text, pos)
        if val < self.minimum() or val > self.maximum():
            return (QValidator.State.Intermediate, text, pos)
        return (QValidator.State.Acceptable, text, pos)

    def stepBy(self, steps: int) -> None:
        cur_tenths = round(self.value() * 10)
        next_val = max(self.minimum(), min(self.maximum(), (cur_tenths + int(steps)) / 10.0))
        if abs(next_val) < 1e-6:
            next_val = 0.0
        self.setValue(next_val)


class SearchHistoryPopup(QFrame):
    """In-window floating dropdown showing recent searches with click-to-search, per-item remove, and scrolling."""

    MAX_VISIBLE_ROWS = 6
    ROW_HEIGHT = 32

    query_selected = Signal(str)
    query_removed = Signal(str)
    clear_all_requested = Signal()

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self.setObjectName("SearchHistoryPopup")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()

        self._anchor: QWidget | None = None
        self._icon_color = "#71717A"
        self._queries: list[str] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._header = QFrame()
        self._header.setObjectName("SearchHistoryHeader")
        self._header.setFixedHeight(28)
        hdr = QHBoxLayout(self._header)
        hdr.setContentsMargins(10, 0, 8, 0)
        hdr.setSpacing(8)
        hdr_title = QLabel("最近搜尋")
        hdr_title.setObjectName("MutedLabel")
        self.clear_all_btn = QPushButton("清除全部")
        self.clear_all_btn.setObjectName("SearchHistoryClearBtn")
        self.clear_all_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clear_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_all_btn.clicked.connect(self.clear_all_requested.emit)
        hdr.addWidget(hdr_title)
        hdr.addStretch(1)
        hdr.addWidget(self.clear_all_btn)
        root.addWidget(self._header)

        self.list_widget = QListWidget()
        self.list_widget.setObjectName("SearchHistoryList")
        self.list_widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_widget.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list_widget.setUniformItemSizes(True)
        self.list_widget.itemClicked.connect(self._on_item_clicked)
        root.addWidget(self.list_widget, 1)

    @property
    def anchor_widget(self) -> QWidget | None:
        return self._anchor

    def set_icon_color(self, color_hex: str) -> None:
        self._icon_color = color_hex
        if self._queries:
            self._rebuild_rows(self._queries)

    def current_query(self) -> str:
        item = self.list_widget.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or "")

    def move_selection(self, delta: int) -> None:
        count = self.list_widget.count()
        if count <= 0:
            return
        cur = self.list_widget.currentRow()
        if cur < 0:
            nxt = 0 if delta > 0 else count - 1
        else:
            nxt = (cur + delta) % count
        self.list_widget.setCurrentRow(nxt)

    def _rebuild_rows(self, queries: list[str], *, popup_width: int | None = None) -> None:
        self._queries = list(queries)
        self.list_widget.clear()
        clock_pm = make_pixmap("clock", self._icon_color, size=14)
        remove_icon = make_icon("x", self._icon_color, size=12)
        eff_w = popup_width if popup_width is not None else max(240, self.width())
        max_text_w = max(80, eff_w - 72)
        fm = QFontMetrics(self.font())

        for query in self._queries:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, query)
            item.setToolTip(query)
            item.setSizeHint(QSize(0, self.ROW_HEIGHT))
            self.list_widget.addItem(item)

            row_w = QWidget()
            row_w.setObjectName("TransparentWrap")
            row_w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row_w.setCursor(Qt.CursorShape.PointingHandCursor)
            row = QHBoxLayout(row_w)
            row.setContentsMargins(8, 0, 4, 0)
            row.setSpacing(8)

            icon_lbl = QLabel()
            icon_lbl.setFixedSize(16, 16)
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_lbl.setPixmap(clock_pm)
            icon_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

            elided = fm.elidedText(query, Qt.TextElideMode.ElideRight, max_text_w)
            text_lbl = QLabel(elided)
            text_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

            rm_btn = QPushButton()
            rm_btn.setObjectName("HistoryRowRemoveBtn")
            rm_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            rm_btn.setFixedSize(22, 22)
            rm_btn.setIcon(remove_icon)
            rm_btn.setIconSize(QSize(12, 12))
            rm_btn.setToolTip("移除此筆紀錄")
            rm_btn.setAccessibleName(f"移除搜尋紀錄 {query}")
            rm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            rm_btn.clicked.connect(lambda _checked=False, q=query: self.query_removed.emit(q))

            row.addWidget(icon_lbl)
            row.addWidget(text_lbl, 1)
            row.addWidget(rm_btn)
            self.list_widget.setItemWidget(item, row_w)

        self.list_widget.setCurrentRow(-1)
        visible_rows = min(len(self._queries), self.MAX_VISIBLE_ROWS)
        list_h = visible_rows * self.ROW_HEIGHT + 8
        self.list_widget.setFixedHeight(list_h)
        self.setFixedHeight(self._header.height() + list_h + 2)

    def show_for(self, anchor: QWidget, queries: list[str]) -> bool:
        if not queries:
            self.hide()
            return False
        self._anchor = anchor
        width = max(240, anchor.width())
        self.setFixedWidth(width)
        self._rebuild_rows(queries, popup_width=width)
        pos = anchor.mapTo(self._host, QPoint(0, anchor.height() + 4))
        max_x = max(8, self._host.width() - width - 8)
        self.move(max(8, min(pos.x(), max_x)), pos.y())
        if not self.isVisible():
            self.show()
        self.raise_()
        return True

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        q = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        if q:
            self.hide()
            self.query_selected.emit(q)
