"""Clean collapsible-nav desktop window for Music Tool Box."""

from __future__ import annotations

import os
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QRectF, QStringListModel, QTimer, QUrl, QVariantAnimation, Qt
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QIcon,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..audio_player import AudioPreviewPlayer, format_mmss
from ..audio_probe import parse_filename_query, read_local_audio_info
from ..config import get_app_root, get_resource_path, save_settings
from ..formatting import format_bytes, format_speed
from ..lyrics_service import (
    find_active_lyric_line,
    parse_line_timestamp_sec,
    reformat_lyric_result,
    shift_lddc_lyrics,
    shift_lrc_timestamps,
)
from ..models import (
    AppSettings,
    BatchItem,
    CloseBehavior,
    CoverArt,
    GDQueueItem,
    GDTrack,
    LyricResult,
    LyricsStyle,
    TrackBundle,
)
from ..pipeline import (
    MusicPipeline,
    OutputSkippedError,
    SUPPORTED_AUDIO_EXTS,
    scan_audio_folder,
)
from ..tagger import load_cover_from_file, sanitize_filename
from ..task_store import load_task_queue, save_task_queue
from ..updater import APP_VERSION, ReleaseInfo, check_for_updates, resolve_update_repo
from .dialogs import CloseConfirmDialog, CoverLightboxDialog, UpdateDialog
from .icons import load_rounded_icon_pixmap, make_icon, make_pixmap
from .settings_dialog import SettingsDialog
from .theme import (
    ACCENT_COLOR_OPTIONS,
    UNIFIED_THEME_OPTIONS,
    ThemePalette,
    accent_fg_hex,
    build_app_qss,
    build_qt_palette,
    extract_cover_accent,
    lyric_highlight_colors,
    resolve_effective_accent,
    resolve_is_dark,
    resolve_theme_palette,
    theme_id_from_settings,
    theme_label_for_settings,
)
from .widgets import (
    ClipDrawerFrame,
    CommandPaletteDialog,
    DropOverlay,
    FilterPillBar,
    FluxSearchBox,
    NavSidebarButton,
    PaletteCommand,
    ROLE_DIMMED,
    ROLE_ICON_COLOR,
    ROLE_ICON_NAME,
    ROLE_PRIMARY,
    ROLE_PRIMARY_COLOR,
    ROLE_PROGRESS,
    ROLE_SUBTITLE,
    ROLE_TASK_STATE,
    TableWithEmptyState,
    TaskProgressDelegate,
    ToastManager,
    TwoLineItemDelegate,
    make_color_dot_icon,
)
from .win_chrome import apply_windows_titlebar_theme, bring_window_to_front
from .workers import TaskWorker

SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
NAV_EXPANDED_WIDTH = 192
NAV_COLLAPSED_WIDTH = 56


def _queue_item_state(item: GDQueueItem) -> str:
    if item.status.startswith("已完成"):
        return "done"
    if item.status.startswith("已跳過"):
        return "skipped"
    if item.status in ("處理中...", "下載中..."):
        return "active"
    if item.status.startswith("失敗") or item.status == "已取消" or bool(item.error):
        return "error"
    return "pending"


def _batch_item_state(item: BatchItem) -> str:
    if item.status == "已備妥":
        return "ready"
    if item.status.startswith("已完成") or item.status.startswith("已跳過"):
        return "done"
    if item.status.startswith("失敗") or bool(item.error):
        return "failed"
    return "pending"


class MainWindow(QMainWindow):
    """Unified single-sidebar desktop GUI for GD search, local repair, batch completion, and download queue."""

    def __init__(
        self,
        settings: AppSettings,
        pipeline: MusicPipeline | None = None,
        parent: QWidget | None = None,
        settings_path: Path | None = None,
        tasks_path: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self._persisted_settings = settings
        self.settings = settings
        self._settings_path = settings_path
        self._tasks_path = (
            tasks_path
            if tasks_path is not None
            else (
                settings_path.parent / "tasks.json"
                if settings_path is not None
                else get_app_root() / "tasks.json"
            )
        )
        self.pipeline = pipeline or MusicPipeline(settings=settings)

        self._mode = "gd"  # "gd" | "local" | "batch" | "queue"
        self._candidates: list[GDTrack] = []
        self._current_bundle: TrackBundle | None = None
        self._current_cover: CoverArt | None = None
        self._local_audio_path: Path | None = None

        self._batch_folder: Path | None = None
        self._batch_items: list[BatchItem] = []
        self._active_batch_idx: int | None = None
        self._gd_queue: list[GDQueueItem] = load_task_queue(path=self._tasks_path)
        self._original_meta: dict[str, str] = {}

        self._source_filter = "all"
        self._batch_filter = "all"
        self._queue_filter = "all"
        self._sidebar_expanded = bool(settings.sidebar_visible)
        self._inspector_hidden_by_user = False
        self._saved_inspector_width = max(440, min(900, int(settings.inspector_width or 520)))

        self._active_worker: TaskWorker | None = None
        self._update_check_worker: TaskWorker | None = None
        self._latest_release: ReleaseInfo | None = None
        self._job_seq = 0
        self._suppress_table_select = False
        self._suppress_batch_events = False
        self._suppress_editor_sync = False
        self._force_quit = False
        self._tray_notified_once = False
        self._tray_icon: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._tray_actions: list[tuple[Any, str]] = []
        self._sidebar_anim: QVariantAnimation | None = None
        self._inspector_anim: QVariantAnimation | None = None
        self._more_tags_anim: QVariantAnimation | None = None

        self._is_dark = resolve_is_dark(settings.theme_mode, preset=settings.theme_preset)
        self._current_accent = resolve_effective_accent(
            is_dark=self._is_dark,
            preset=settings.theme_preset,
            accent_color=settings.accent_color,
        )
        self._palette = resolve_theme_palette(
            is_dark=self._is_dark,
            preset=settings.theme_preset,
            accent_hex=self._current_accent,
        )
        self._last_theme_key: tuple[bool, str, str, int] | None = None

        self._preview_source = ""
        self._preview_duration = 0.0
        self._last_nonzero_volume = 80
        self._slider_dragging = False
        self._last_highlighted_line: int | None = None
        self.audio_player = AudioPreviewPlayer(parent=self)

        self.setWindowTitle("Music Tool Box")
        self.setMinimumSize(1080, 720)
        init_w = max(1080, int(settings.window_width or 1280))
        init_h = max(720, int(settings.window_height or 820))
        self.resize(init_w, init_h)
        if settings.window_maximized:
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)
        self.setAcceptDrops(True)

        self._build_ui()
        self.toast = ToastManager(self)
        self.drop_overlay = DropOverlay(self)
        self._setup_search_completer()
        self._init_tray()
        self._setup_shortcuts()
        self.audio_player.state_changed.connect(self._on_preview_state_changed)
        self.audio_player.position_changed.connect(self._on_preview_position_changed)
        self.audio_player.error_occurred.connect(self._on_preview_error)
        self._update_output_label()
        self._refresh_queue_table()
        self._sync_mode_ui()
        self._apply_theme()

        if (
            settings.check_update_on_startup
            and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"
        ):
            repo_guess = resolve_update_repo(settings.github_repo, get_app_root())
            if repo_guess:
                QTimer.singleShot(2500, lambda: self.check_for_updates_async(silent=True))

    # --- UI Construction ---

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        shell_vbox = QVBoxLayout(central)
        shell_vbox.setContentsMargins(0, 0, 0, 0)
        shell_vbox.setSpacing(0)

        shell_vbox.addWidget(self._build_top_toolbar())

        body_hbox = QHBoxLayout()
        body_hbox.setContentsMargins(0, 0, 0, 0)
        body_hbox.setSpacing(0)
        body_hbox.addWidget(self._build_nav_sidebar())

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.addWidget(self._build_workspace_panes())
        self.main_splitter.addWidget(self._build_inspector_pane())
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 0)
        self.main_splitter.setSizes([560, self._saved_inspector_width])
        self.main_splitter.splitterMoved.connect(self._on_splitter_moved)

        body_hbox.addWidget(self.main_splitter, 1)

        shell_vbox.addLayout(body_hbox, 1)
        shell_vbox.addWidget(self._build_status_bar())

        self._sync_style_combo_to_settings()
        self._sync_offset_controls()

    def _build_nav_sidebar(self) -> QFrame:
        self.nav_sidebar = QFrame()
        self.nav_sidebar.setObjectName("NavSidebar")
        side_vbox = QVBoxLayout(self.nav_sidebar)
        side_vbox.setContentsMargins(8, 8, 8, 12)
        side_vbox.setSpacing(4)

        self.gd_mode_btn = NavSidebarButton("線上搜尋", "search", tooltip="線上搜尋下載 (Ctrl+1)")
        self.gd_mode_btn.setChecked(True)
        self.local_mode_btn = NavSidebarButton("本地補全", "music", tooltip="本地音檔補全 (Ctrl+2)")
        self.batch_mode_btn = NavSidebarButton("批次補全", "folder", tooltip="資料夾批次補全 (Ctrl+3)")
        self.queue_mode_btn = NavSidebarButton("下載佇列", "queue", tooltip="下載佇列與紀錄 (Ctrl+4)")

        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        for btn, mode in (
            (self.gd_mode_btn, "gd"),
            (self.local_mode_btn, "local"),
            (self.batch_mode_btn, "batch"),
            (self.queue_mode_btn, "queue"),
        ):
            self.mode_group.addButton(btn)
            btn.clicked.connect(lambda _c=False, m=mode: self.set_mode(m))
            side_vbox.addWidget(btn)

        side_vbox.addStretch(1)

        # Scheme B: unified theme switching lives in Settings & StatusBar menu;
        # keep hidden theme_btn only as a headless API shim for automated smoke tests.
        self.theme_btn = NavSidebarButton("主題", "monitor", checkable=False, tooltip="切換外觀主題", parent=self.nav_sidebar)
        self.theme_btn.setVisible(False)
        self.theme_btn.clicked.connect(self._cycle_theme_mode)

        self.settings_btn = NavSidebarButton("設定", "settings", checkable=False, tooltip="設定 (Ctrl+,)")
        self.settings_btn.clicked.connect(self._open_settings)

        side_vbox.addWidget(self.settings_btn)

        self._nav_buttons = (
            self.gd_mode_btn,
            self.local_mode_btn,
            self.batch_mode_btn,
            self.queue_mode_btn,
            self.settings_btn,
        )
        self._apply_sidebar_state()
        return self.nav_sidebar

    def _build_top_toolbar(self) -> QFrame:
        self.top_toolbar = QFrame()
        self.top_toolbar.setObjectName("TopToolbar")
        self.top_toolbar.setFixedHeight(48)
        tb_row = QHBoxLayout(self.top_toolbar)
        tb_row.setContentsMargins(8, 8, 12, 8)
        tb_row.setSpacing(6)

        self.app_menu_btn = QPushButton()
        self.app_menu_btn.setObjectName("BrandMenuBtn")
        self.app_menu_btn.setFixedSize(48, 32)
        self.app_menu_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.app_menu_btn.setAccessibleName("應用程式選單")
        self.app_menu_btn.setToolTip("Music Tool Box — 應用程式選單")
        self.app_menu_btn.clicked.connect(self._show_app_menu)
        brand_row = QHBoxLayout(self.app_menu_btn)
        brand_row.setContentsMargins(8, 0, 6, 0)
        brand_row.setSpacing(4)

        self.nav_logo_label = QLabel()
        self.nav_logo_label.setObjectName("NavLogoLabel")
        self.nav_logo_label.setFixedSize(20, 20)
        self.nav_logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_path = get_resource_path("packaging/icon.ico")
        if not logo_path.is_file():
            logo_path = get_resource_path("docs/images/icon.png")
        if logo_path.is_file():
            pm = load_rounded_icon_pixmap(logo_path, size=20, radius=5)
            if not pm.isNull():
                self.nav_logo_label.setPixmap(pm)

        self.nav_menu_chevron = QLabel()
        self.nav_menu_chevron.setFixedSize(10, 10)
        self.nav_menu_chevron.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.nav_menu_chevron.setPixmap(make_pixmap("chevron_down", self._palette.muted, size=10))

        brand_row.addWidget(self.nav_logo_label)
        brand_row.addWidget(self.nav_menu_chevron)

        self.sidebar_toggle_btn = QPushButton()
        self.sidebar_toggle_btn.setObjectName("IconToolBtn")
        self.sidebar_toggle_btn.setProperty("iconOnly", "true")
        self.sidebar_toggle_btn.setFixedSize(32, 32)
        self.sidebar_toggle_btn.setCheckable(True)
        self.sidebar_toggle_btn.setChecked(self._sidebar_expanded)
        self.sidebar_toggle_btn.setToolTip("收合 / 展開導覽側欄 (Ctrl+B)")
        self.sidebar_toggle_btn.setAccessibleName("收合或展開導覽側欄")
        self.sidebar_toggle_btn.clicked.connect(self.toggle_sidebar)

        tb_row.addWidget(self.app_menu_btn)
        tb_row.addWidget(self.sidebar_toggle_btn)
        tb_row.addWidget(self._make_toolbar_sep())

        self.mode_stack = QStackedWidget()
        self.mode_stack.setObjectName("ToolbarStack")
        self.mode_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        # Page 0: GD search — ONE unified search bar
        gd_page = self._make_toolbar_page()
        gd_row = gd_page.layout()
        assert isinstance(gd_row, QHBoxLayout)
        self.gd_search_box = FluxSearchBox(
            "搜尋歌曲",
            accessible_name="搜尋歌曲關鍵字",
            min_width=280,
            max_width=460,
        )
        self.search_input = self.gd_search_box.edit
        self.search_input.returnPressed.connect(self.trigger_search)
        self.gd_search_box.icon_btn.clicked.connect(self.trigger_search)

        self.source_combo = QComboBox()
        self.source_combo.setAccessibleName("選擇 GD 搜尋音源")
        self.source_combo.addItem("雙源擇優", "auto")
        self.source_combo.addItem("僅 JOOX", "joox")
        self.source_combo.addItem("僅網易雲", "netease")

        self.search_btn = QPushButton("搜尋")
        self.search_btn.setObjectName("PrimaryButton")
        self.search_btn.clicked.connect(self.trigger_search)

        gd_row.addWidget(self.gd_search_box)
        gd_row.addWidget(self.source_combo)
        gd_row.addWidget(self.search_btn)
        gd_row.addStretch(1)
        self.mode_stack.addWidget(gd_page)

        # Page 1: Local audio repair — file picker + inline GD rematch search
        local_page = self._make_toolbar_page()
        local_row = local_page.layout()
        assert isinstance(local_row, QHBoxLayout)
        self.pick_local_btn = QPushButton("選擇音檔")
        self.pick_local_btn.setObjectName("PrimaryButton")
        self.pick_local_btn.clicked.connect(self._pick_local_file)

        self.local_file_label = QLabel("")
        self.local_file_label.setObjectName("LocalFileBadge")
        self.local_file_label.setMaximumWidth(380)
        self.local_file_label.setVisible(False)

        self.local_search_box = FluxSearchBox(
            "重搜關鍵字",
            accessible_name="本地檔名搜尋關鍵字",
            min_width=240,
            max_width=360,
        )
        self.local_search_input = self.local_search_box.edit
        self.local_search_btn = self.local_search_box.icon_btn
        self.local_search_input.returnPressed.connect(self.trigger_search)
        self.local_search_btn.clicked.connect(self.trigger_search)

        local_row.addWidget(self.pick_local_btn)
        local_row.addWidget(self.local_file_label)
        local_row.addStretch(1)
        local_row.addWidget(self.local_search_box)
        self.mode_stack.addWidget(local_page)

        # Page 2: Batch folder — folder actions + table filter
        batch_page = self._make_toolbar_page()
        batch_row = batch_page.layout()
        assert isinstance(batch_row, QHBoxLayout)
        self.pick_folder_btn = QPushButton("選擇資料夾")
        self.pick_folder_btn.setObjectName("PrimaryButton")
        self.pick_folder_btn.clicked.connect(self._pick_batch_folder)

        self.batch_match_btn = QPushButton("自動匹配")
        self.batch_match_btn.setObjectName("IconToolBtn")
        self.batch_match_btn.setEnabled(False)
        self.batch_match_btn.clicked.connect(self._trigger_batch_match)

        self.batch_retry_failed_btn = QPushButton("重試失敗")
        self.batch_retry_failed_btn.setObjectName("IconToolBtn")
        self.batch_retry_failed_btn.setEnabled(False)
        self.batch_retry_failed_btn.clicked.connect(self._trigger_batch_retry_failed)

        self.batch_select_all_btn = QPushButton("全選")
        self.batch_select_all_btn.setObjectName("IconToolBtn")
        self.batch_select_all_btn.clicked.connect(self._toggle_batch_select_all)

        self.batch_recursive_cb = QCheckBox("含子資料夾")
        self.batch_recursive_cb.toggled.connect(self._rescan_batch_folder)

        self.batch_search_box = FluxSearchBox(
            "篩選音檔",
            accessible_name="篩選批次清單",
            min_width=180,
            max_width=240,
        )
        self.batch_filter_input = self.batch_search_box.edit
        self.batch_filter_input.textChanged.connect(lambda _txt: self.apply_sidebar_filter(self._batch_filter))

        batch_row.addWidget(self.pick_folder_btn)
        batch_row.addWidget(self._make_toolbar_sep())
        batch_row.addWidget(self.batch_match_btn)
        batch_row.addWidget(self.batch_retry_failed_btn)
        batch_row.addWidget(self.batch_select_all_btn)
        batch_row.addWidget(self._make_toolbar_sep())
        batch_row.addWidget(self.batch_recursive_cb)
        batch_row.addStretch(1)
        batch_row.addWidget(self.batch_search_box)
        self.mode_stack.addWidget(batch_page)

        # Page 3: Queue manager — batch actions + task search
        queue_page = self._make_toolbar_page()
        queue_row = queue_page.layout()
        assert isinstance(queue_row, QHBoxLayout)
        self.queue_new_btn = QPushButton("新增下載")
        self.queue_new_btn.setObjectName("PrimaryButton")
        self.queue_new_btn.clicked.connect(self._jump_to_new_search)

        self.queue_view_start_btn = QPushButton("開始下載")
        self.queue_view_start_btn.setObjectName("IconToolBtn")
        self.queue_view_start_btn.clicked.connect(self._trigger_gd_queue_download)

        self.queue_retry_failed_btn = QPushButton("重試失敗")
        self.queue_retry_failed_btn.setObjectName("IconToolBtn")
        self.queue_retry_failed_btn.clicked.connect(self._retry_failed_queue_items)

        self.queue_clear_done_btn = QPushButton("清除已完成")
        self.queue_clear_done_btn.setObjectName("IconToolBtn")
        self.queue_clear_done_btn.clicked.connect(self._clear_completed_gd_queue)

        self.queue_clear_all_btn = QPushButton("清空")
        self.queue_clear_all_btn.setObjectName("IconToolBtn")
        self.queue_clear_all_btn.clicked.connect(self._confirm_clear_gd_queue)

        self.queue_search_box = FluxSearchBox(
            "搜尋任務",
            accessible_name="搜尋下載任務",
            min_width=200,
            max_width=280,
        )
        self.queue_filter_input = self.queue_search_box.edit
        self.queue_filter_input.textChanged.connect(lambda _txt: self.apply_sidebar_filter(self._queue_filter))

        queue_row.addWidget(self.queue_new_btn)
        queue_row.addWidget(self._make_toolbar_sep())
        queue_row.addWidget(self.queue_view_start_btn)
        queue_row.addWidget(self.queue_retry_failed_btn)
        queue_row.addWidget(self.queue_clear_done_btn)
        queue_row.addWidget(self.queue_clear_all_btn)
        queue_row.addStretch(1)
        queue_row.addWidget(self.queue_search_box)
        self.mode_stack.addWidget(queue_page)

        self.cmd_palette_btn = QPushButton()
        self.cmd_palette_btn.setObjectName("IconToolBtn")
        self.cmd_palette_btn.setProperty("iconOnly", "true")
        self.cmd_palette_btn.setFixedSize(32, 32)
        self.cmd_palette_btn.setToolTip("指令面板 (Ctrl+K)")
        self.cmd_palette_btn.setAccessibleName("開啟指令面板")
        self.cmd_palette_btn.clicked.connect(self.open_command_palette)

        self.view_toggle_btn = QPushButton()
        self.view_toggle_btn.setObjectName("IconToolBtn")
        self.view_toggle_btn.setProperty("iconOnly", "true")
        self.view_toggle_btn.setFixedSize(32, 32)
        self.view_toggle_btn.setCheckable(True)
        self.view_toggle_btn.setChecked(True)
        self.view_toggle_btn.setToolTip("收合 / 展開右側詳情欄")
        self.view_toggle_btn.setAccessibleName("收合或展開右側詳情欄")
        self.view_toggle_btn.clicked.connect(self._on_view_button_clicked)

        tb_row.addWidget(self.mode_stack, 1)
        tb_row.addWidget(self.cmd_palette_btn)
        tb_row.addWidget(self.view_toggle_btn)
        return self.top_toolbar

    def _build_workspace_panes(self) -> QStackedWidget:
        self.left_table_stack = QStackedWidget()
        self._two_line_delegate = TwoLineItemDelegate(self)
        self._progress_delegate = TaskProgressDelegate(self)

        # Index 0: Candidate search results / local match results
        self.candidate_table = self._configure_table(
            ["歌曲", "來源", "版本"],
            accessible_name="搜尋結果列表",
            multi_select=True,
        )
        self.candidate_table.setItemDelegateForColumn(0, self._two_line_delegate)
        c_header = self.candidate_table.horizontalHeader()
        c_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        c_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        c_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.candidate_table.itemSelectionChanged.connect(self._on_candidate_selected)
        self.candidate_table.customContextMenuRequested.connect(self._on_candidate_context_menu)

        self.cand_filter_bar = FilterPillBar()
        self.cand_filter_bar.setVisible(False)
        self.cand_table_wrap = TableWithEmptyState(self.candidate_table)

        cand_pane = QWidget()
        cand_vbox = QVBoxLayout(cand_pane)
        cand_vbox.setContentsMargins(0, 0, 0, 0)
        cand_vbox.setSpacing(0)
        cand_vbox.addWidget(self.cand_filter_bar)
        cand_vbox.addWidget(self.cand_table_wrap, 1)
        self.left_table_stack.addWidget(cand_pane)

        # Index 1: Batch folder completion
        self.batch_table = self._configure_table(
            ["選取", "音檔 / 匹配結果", "歌詞", "狀態"],
            accessible_name="資料夾批次處理列表",
        )
        self.batch_table.setItemDelegateForColumn(1, self._two_line_delegate)
        b_header = self.batch_table.horizontalHeader()
        b_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        b_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        b_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        b_header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.batch_table.cellChanged.connect(self._on_batch_cell_changed)
        self.batch_table.itemSelectionChanged.connect(self._on_batch_row_selected)
        self.batch_table.customContextMenuRequested.connect(self._on_batch_context_menu)

        self.batch_filter_bar = FilterPillBar()
        self.batch_filter_bar.setVisible(False)
        batch_meta = QWidget()
        batch_meta.setObjectName("TransparentWrap")
        bm_row = QHBoxLayout(batch_meta)
        bm_row.setContentsMargins(0, 0, 0, 0)
        bm_row.setSpacing(8)
        self.batch_folder_label = QLabel("")
        self.batch_folder_label.setObjectName("MutedLabel")
        self.batch_folder_label.setMaximumWidth(160)
        self.batch_count_label = QLabel("0 / 0 首")
        self.batch_count_label.setObjectName("MutedLabel")
        bm_row.addWidget(self.batch_folder_label)
        bm_row.addWidget(self.batch_count_label)
        self.batch_filter_bar.set_right_widget(batch_meta)

        self.batch_table_wrap = TableWithEmptyState(self.batch_table)
        self.batch_table_wrap.set_content(
            "拖放資料夾至此",
            "批次補齊封面、標籤與歌詞",
            "folder",
            cta_text="選擇資料夾",
            on_cta=self._pick_batch_folder,
        )
        self.batch_table_wrap.set_empty(True)

        batch_pane = QWidget()
        batch_vbox = QVBoxLayout(batch_pane)
        batch_vbox.setContentsMargins(0, 0, 0, 0)
        batch_vbox.setSpacing(0)
        batch_vbox.addWidget(self.batch_filter_bar)
        batch_vbox.addWidget(self.batch_table_wrap, 1)
        self.left_table_stack.addWidget(batch_pane)

        # Index 2: Download queue & history
        self.queue_table = self._configure_table(
            ["檔案名稱", "音質 / 大小", "進度", "狀態", "建立時間"],
            accessible_name="下載佇列列表",
        )
        self.queue_table.setItemDelegateForColumn(0, self._two_line_delegate)
        self.queue_table.setItemDelegateForColumn(2, self._progress_delegate)
        self.queue_table.setItemDelegateForColumn(3, self._two_line_delegate)
        q_header = self.queue_table.horizontalHeader()
        q_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        q_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        q_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.queue_table.setColumnWidth(2, 180)
        q_header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        q_header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.queue_table.customContextMenuRequested.connect(self._on_queue_context_menu)
        self.queue_table.cellDoubleClicked.connect(self._on_queue_row_double_clicked)

        self.queue_filter_bar = FilterPillBar()
        self.queue_filter_bar.setVisible(False)
        self.queue_view_summary_label = QLabel("")
        self.queue_view_summary_label.setObjectName("MutedLabel")
        self.queue_filter_bar.set_right_widget(self.queue_view_summary_label)

        self.queue_table_wrap = TableWithEmptyState(self.queue_table)
        self.queue_table_wrap.set_content(
            "尚無下載任務",
            "",
            "queue",
            cta_text="前往搜尋",
            on_cta=self._jump_to_new_search,
        )
        self.queue_table_wrap.set_empty(True)

        queue_pane = QWidget()
        queue_vbox = QVBoxLayout(queue_pane)
        queue_vbox.setContentsMargins(0, 0, 0, 0)
        queue_vbox.setSpacing(0)
        queue_vbox.addWidget(self.queue_filter_bar)
        queue_vbox.addWidget(self.queue_table_wrap, 1)
        self.left_table_stack.addWidget(queue_pane)

        return self.left_table_stack

    def _build_inspector_pane(self) -> QFrame:
        self.inspector_pane = ClipDrawerFrame()
        self.inspector_pane.setObjectName("InspectorPane")
        self.inspector_pane.setMinimumWidth(440)
        self._inspector_inner = QWidget()
        self._inspector_inner.setObjectName("TransparentWrap")
        insp_outer = QVBoxLayout(self._inspector_inner)
        insp_outer.setContentsMargins(0, 0, 0, 0)
        insp_outer.setSpacing(0)
        self.inspector_pane.set_inner(self._inspector_inner)

        insp_body = QWidget()
        insp_body.setObjectName("TransparentWrap")
        right_layout = QVBoxLayout(insp_body)
        right_layout.setContentsMargins(16, 12, 16, 12)
        right_layout.setSpacing(12)

        meta_top = QHBoxLayout()
        meta_top.setSpacing(16)

        cover_col = QVBoxLayout()
        cover_col.setSpacing(8)
        self.cover_label = QLabel("無封面")
        self.cover_label.setFixedSize(128, 128)
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_label.setObjectName("CoverPreview")
        self.cover_label.setProperty("hasCover", "false")
        self.cover_label.setToolTip("點擊放大預覽或拖放圖片至此更換封面")
        self.cover_dim_label = QLabel("-")
        self.cover_dim_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_dim_label.setObjectName("MutedLabel")

        cover_btn_wrap = QWidget()
        cover_btn_wrap.setObjectName("TransparentWrap")
        cover_btn_wrap.setFixedWidth(128)
        cover_btn_row = QHBoxLayout(cover_btn_wrap)
        cover_btn_row.setContentsMargins(0, 0, 0, 0)
        cover_btn_row.setSpacing(4)
        self.replace_cover_btn = QPushButton("更換")
        self.replace_cover_btn.setObjectName("InlineBtn")
        self.replace_cover_btn.setToolTip("從電腦選擇更換封面")
        self.replace_cover_btn.setAccessibleName("更換封面圖片")
        self.replace_cover_btn.clicked.connect(self._pick_local_cover)

        self.save_cover_btn = QPushButton("下載")
        self.save_cover_btn.setObjectName("InlineBtn")
        self.save_cover_btn.setToolTip("下載封面原圖")
        self.save_cover_btn.setAccessibleName("下載封面圖片")
        self.save_cover_btn.setEnabled(False)
        self.save_cover_btn.clicked.connect(self._save_cover_to_file)

        cover_btn_row.addWidget(self.replace_cover_btn, 1)
        cover_btn_row.addWidget(self.save_cover_btn, 1)

        cover_col.addWidget(self.cover_label)
        cover_col.addWidget(self.cover_dim_label)
        cover_col.addWidget(cover_btn_wrap)
        cover_col.addStretch(1)

        fields_col = QVBoxLayout()
        fields_col.setSpacing(8)
        self.quality_badge = QLabel("未選取")
        self.quality_badge.setObjectName("QualityBadge")
        self.quality_badge.setProperty("qualityState", "neutral")
        self.quality_badge.setWordWrap(False)
        self.quality_badge.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self.selection_note_label = QLabel("")
        self.selection_note_label.setObjectName("MutedLabel")
        self.selection_note_label.setWordWrap(True)
        self.selection_note_label.setVisible(False)

        form = QFormLayout()
        form.setSpacing(8)
        self.title_edit = QLineEdit()
        self.title_edit.setAccessibleName("歌名")
        self.artist_edit = QLineEdit()
        self.artist_edit.setAccessibleName("歌手")
        self.album_edit = QLineEdit()
        self.album_edit.setAccessibleName("專輯")
        for ed in (self.title_edit, self.artist_edit, self.album_edit):
            ed.textEdited.connect(self._on_editor_field_changed)
        form.addRow("歌名", self.title_edit)
        form.addRow("歌手", self.artist_edit)
        form.addRow("專輯", self.album_edit)

        self.more_tags_btn = QPushButton("進階標籤 ▸")
        self.more_tags_btn.setObjectName("MoreTagsToggle")
        self.more_tags_btn.setCheckable(True)
        self.more_tags_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_tags_btn.setAccessibleName("展開或收合進階標籤欄位")
        self.more_tags_btn.clicked.connect(self._toggle_more_tags)

        self.more_tags_widget = QWidget()
        self.more_tags_widget.setObjectName("TransparentWrap")
        self.more_tags_widget.setVisible(False)
        adv_form = QFormLayout(self.more_tags_widget)
        adv_form.setContentsMargins(0, 0, 0, 0)
        adv_form.setSpacing(8)
        self.track_num_edit = QLineEdit()
        self.track_num_edit.setPlaceholderText("例如：1")
        self.track_num_edit.setAccessibleName("曲目編號")
        self.year_edit = QLineEdit()
        self.year_edit.setPlaceholderText("例如：2024")
        self.year_edit.setAccessibleName("發行年份")
        self.album_artist_edit = QLineEdit()
        self.album_artist_edit.setPlaceholderText("選填")
        self.album_artist_edit.setAccessibleName("專輯歌手")
        for ed in (self.track_num_edit, self.year_edit, self.album_artist_edit):
            ed.textEdited.connect(self._on_editor_field_changed)
        adv_form.addRow("曲目", self.track_num_edit)
        adv_form.addRow("年份", self.year_edit)
        adv_form.addRow("專歌", self.album_artist_edit)

        self.tag_diff_label = QLabel("")
        self.tag_diff_label.setObjectName("TagDiffBanner")
        self.tag_diff_label.setWordWrap(True)
        self.tag_diff_label.setVisible(False)

        fields_col.addWidget(self.quality_badge)
        fields_col.addWidget(self.selection_note_label)
        fields_col.addLayout(form)
        fields_col.addWidget(self.more_tags_btn)
        fields_col.addWidget(self.more_tags_widget)
        fields_col.addWidget(self.tag_diff_label)
        fields_col.addStretch(1)

        meta_top.addLayout(cover_col)
        meta_top.addLayout(fields_col, 1)
        right_layout.addLayout(meta_top)

        self.preview_bar = QFrame()
        self.preview_bar.setObjectName("PreviewBar")
        self.preview_bar.setFixedHeight(40)
        preview_row = QHBoxLayout(self.preview_bar)
        preview_row.setContentsMargins(8, 4, 8, 4)
        preview_row.setSpacing(8)

        self.preview_play_btn = QPushButton("試聽")
        self.preview_play_btn.setObjectName("InlineBtn")
        self.preview_play_btn.setFixedWidth(68)
        self.preview_play_btn.setAccessibleName("試聽或暫停")
        self.preview_play_btn.setEnabled(False)
        self.preview_play_btn.clicked.connect(self._toggle_preview_play)

        self.preview_stop_btn = QPushButton()
        self.preview_stop_btn.setObjectName("IconToolBtn")
        self.preview_stop_btn.setProperty("iconOnly", "true")
        self.preview_stop_btn.setProperty("compact", "true")
        self.preview_stop_btn.setFixedSize(28, 28)
        self.preview_stop_btn.setAccessibleName("停止試聽")
        self.preview_stop_btn.setToolTip("停止試聽")
        self.preview_stop_btn.setEnabled(False)
        self.preview_stop_btn.clicked.connect(self.audio_player.stop)

        self.preview_slider = QSlider(Qt.Orientation.Horizontal)
        self.preview_slider.setAccessibleName("試聽進度")
        self.preview_slider.setRange(0, 1000)
        self.preview_slider.setEnabled(False)
        self.preview_slider.sliderPressed.connect(self._on_preview_slider_pressed)
        self.preview_slider.sliderMoved.connect(self._on_preview_slider_moved)
        self.preview_slider.sliderReleased.connect(self._on_preview_slider_released)

        self.preview_time_label = QLabel("00:00 / 00:00")
        self.preview_time_label.setObjectName("MutedLabel")
        self.preview_time_label.setFixedWidth(84)
        self.preview_time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.preview_mute_btn = QPushButton()
        self.preview_mute_btn.setObjectName("IconToolBtn")
        self.preview_mute_btn.setProperty("iconOnly", "true")
        self.preview_mute_btn.setProperty("compact", "true")
        self.preview_mute_btn.setFixedSize(28, 28)
        self.preview_mute_btn.setAccessibleName("靜音或取消靜音")
        self.preview_mute_btn.setToolTip("靜音 / 取消靜音")
        self.preview_mute_btn.clicked.connect(self._toggle_preview_mute)

        self.preview_volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.preview_volume_slider.setAccessibleName("試聽音量")
        self.preview_volume_slider.setRange(0, 100)
        self.preview_volume_slider.setValue(80)
        self.preview_volume_slider.setFixedWidth(56)
        self.preview_volume_slider.valueChanged.connect(self._on_volume_slider_changed)

        self.copy_url_btn = QPushButton("複製連結")
        self.copy_url_btn.setObjectName("InlineBtn")
        self.copy_url_btn.setAccessibleName("複製試聽連結")
        self.copy_url_btn.setVisible(False)
        self.copy_url_btn.setEnabled(False)
        self.copy_url_btn.clicked.connect(self._copy_preview_url)

        preview_row.addWidget(self.preview_play_btn)
        preview_row.addWidget(self.preview_stop_btn)
        preview_row.addWidget(self.preview_slider, 1)
        preview_row.addWidget(self.preview_time_label)
        preview_row.addWidget(self.preview_mute_btn)
        preview_row.addWidget(self.preview_volume_slider)
        preview_row.addWidget(self.copy_url_btn)
        right_layout.addWidget(self.preview_bar)

        lyric_row1 = QHBoxLayout()
        lyric_row1.setSpacing(8)
        lyric_title = QLabel("歌詞")
        lyric_title.setStyleSheet("font-weight: 600;")

        self.lyric_type_badge = QLabel("未取得")
        self.lyric_type_badge.setObjectName("LyricBadge")
        self.lyric_type_badge.setProperty("lyricState", "neutral")

        self.lyric_style_combo = QComboBox()
        self.lyric_style_combo.setObjectName("CompactCombo")
        self.lyric_style_combo.setAccessibleName("切換歌詞輸出格式")
        self.lyric_style_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.lyric_style_combo.view().setTextElideMode(Qt.TextElideMode.ElideNone)
        for style in LyricsStyle:
            self.lyric_style_combo.addItem(style.short_label, style)
        self.lyric_style_combo.currentIndexChanged.connect(self._on_lyric_style_changed)

        self.refetch_lyrics_btn = QPushButton("重抓")
        self.refetch_lyrics_btn.setObjectName("InlineBtn")
        self.refetch_lyrics_btn.setToolTip("重新抓取逐字原文歌詞")
        self.refetch_lyrics_btn.setAccessibleName("重新抓取歌詞")
        self.refetch_lyrics_btn.clicked.connect(self._refetch_lyrics)

        self.save_lyrics_btn = QPushButton("下載")
        self.save_lyrics_btn.setObjectName("InlineBtn")
        self.save_lyrics_btn.setToolTip("將目前歌詞另存為 .lrc / .txt 檔案")
        self.save_lyrics_btn.setAccessibleName("下載歌詞檔案")
        self.save_lyrics_btn.setEnabled(False)
        self.save_lyrics_btn.clicked.connect(self._save_lyrics_to_file)

        lyric_row1.addWidget(lyric_title)
        lyric_row1.addWidget(self.lyric_type_badge)
        lyric_row1.addStretch(1)
        lyric_row1.addWidget(self.lyric_style_combo)
        lyric_row1.addWidget(self.refetch_lyrics_btn)
        lyric_row1.addWidget(self.save_lyrics_btn)
        right_layout.addLayout(lyric_row1)

        lyric_row2 = QHBoxLayout()
        lyric_row2.setSpacing(8)
        self.lyric_combo = QComboBox()
        self.lyric_combo.setObjectName("CompactCombo")
        self.lyric_combo.setAccessibleName("切換歌詞候選來源")
        self.lyric_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.lyric_combo.setMinimumContentsLength(16)
        self.lyric_combo.view().setTextElideMode(Qt.TextElideMode.ElideNone)
        self.lyric_combo.currentIndexChanged.connect(self._on_lyric_candidate_changed)

        self.offset_m500_btn = QPushButton("-0.5s")
        self.offset_m100_btn = QPushButton("-0.1s")
        self.offset_reset_btn = QPushButton("0.0s")
        self.offset_p100_btn = QPushButton("+0.1s")
        self.offset_p500_btn = QPushButton("+0.5s")

        offset_specs = (
            (self.offset_m500_btn, -500, False, "歌詞整體提前 0.5 秒"),
            (self.offset_m100_btn, -100, False, "歌詞整體提前 0.1 秒"),
            (self.offset_reset_btn, 0, True, "重設歌詞時間偏移為 0"),
            (self.offset_p100_btn, 100, False, "歌詞整體延後 0.1 秒"),
            (self.offset_p500_btn, 500, False, "歌詞整體延後 0.5 秒"),
        )
        self._offset_widgets = tuple(btn for btn, _, _, _ in offset_specs)
        self.offset_segment_group = QFrame()
        self.offset_segment_group.setObjectName("SegmentedGroup")
        self.offset_segment_group.setFixedHeight(28)
        seg_row = QHBoxLayout(self.offset_segment_group)
        seg_row.setContentsMargins(2, 2, 2, 2)
        seg_row.setSpacing(0)

        lyric_row2.addWidget(self.lyric_combo, 1)
        for btn, delta, is_reset, tip in offset_specs:
            btn.setObjectName("SegmentBtn")
            btn.setFixedHeight(22)
            if is_reset:
                btn.setFixedWidth(48)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c=False, d=delta, r=is_reset: self._shift_active_lyrics(d, reset=r))
            seg_row.addWidget(btn)
        lyric_row2.addWidget(self.offset_segment_group)
        right_layout.addLayout(lyric_row2)

        self.lyrics_edit = QPlainTextEdit()
        self.lyrics_edit.setAccessibleName("逐字歌詞編輯區")
        mono = QFont("Cascadia Mono")
        if not mono.exactMatch():
            mono = QFont("Consolas")
        mono.setPixelSize(12)
        self.lyrics_edit.setFont(mono)
        self.lyrics_edit.setPlaceholderText("原文歌詞")
        self.lyrics_edit.textChanged.connect(self._on_editor_field_changed)
        right_layout.addWidget(self.lyrics_edit, 1)
        insp_outer.addWidget(insp_body, 1)

        self.inspector_footer = QFrame()
        self.inspector_footer.setObjectName("InspectorFooter")
        foot_row = QHBoxLayout(self.inspector_footer)
        foot_row.setContentsMargins(16, 12, 16, 12)
        foot_row.setSpacing(8)

        self.gd_queue_bar = QFrame()
        self.gd_queue_bar.setObjectName("QueueBar")
        q_row = QHBoxLayout(self.gd_queue_bar)
        q_row.setContentsMargins(0, 0, 0, 0)
        q_row.setSpacing(8)
        self.queue_add_btn = QPushButton("＋加入佇列")
        self.queue_add_btn.setObjectName("FooterBtn")
        self.queue_add_btn.setEnabled(False)
        self.queue_add_btn.clicked.connect(lambda: self._add_selected_to_gd_queue())
        self.queue_status_label = QLabel("佇列：0 首")
        self.queue_status_label.setObjectName("MutedLabel")
        self.queue_start_btn = QPushButton("開始佇列")
        self.queue_start_btn.setObjectName("FooterBtn")
        self.queue_start_btn.setEnabled(False)
        self.queue_start_btn.clicked.connect(self._trigger_gd_queue_download)
        self.queue_clear_btn = QPushButton("清空")
        self.queue_clear_btn.setObjectName("FooterBtn")
        self.queue_clear_btn.setEnabled(False)
        self.queue_clear_btn.clicked.connect(self._clear_gd_queue)
        q_row.addWidget(self.queue_add_btn)
        q_row.addWidget(self.queue_status_label)
        q_row.addWidget(self.queue_start_btn)
        q_row.addWidget(self.queue_clear_btn)

        self.export_btn = QPushButton("下載並內嵌輸出")
        self.export_btn.setObjectName("PrimaryButton")
        self.export_btn.setEnabled(False)
        self.export_btn.clicked.connect(self._trigger_export)

        foot_row.addWidget(self.gd_queue_bar)
        foot_row.addStretch(1)
        foot_row.addWidget(self.export_btn)
        insp_outer.addWidget(self.inspector_footer)
        return self.inspector_pane

    def _build_status_bar(self) -> QFrame:
        self.status_bar = QFrame()
        self.status_bar.setObjectName("StatusBar")
        self.status_bar.setFixedHeight(32)
        sb_row = QHBoxLayout(self.status_bar)
        sb_row.setContentsMargins(12, 0, 12, 0)
        sb_row.setSpacing(8)

        self.speed_label = QLabel("↓ 0 B/s")
        self.speed_label.setObjectName("SpeedLabel")
        self.speed_label.setProperty("idle", "true")

        self.status_label = QLabel("已就緒")
        self.status_label.setObjectName("MutedLabel")
        self.status_label.setMinimumWidth(0)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("SlimProgress")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedWidth(120)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setObjectName("StatusCancelBtn")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel_active_task)

        self.open_output_btn = QPushButton("輸出")
        self.open_output_btn.setObjectName("StatusPillBtn")
        self.open_output_btn.clicked.connect(self._open_output_dir)

        self.status_24bit_pill = QPushButton("24-bit 鎖定")
        self.status_24bit_pill.setObjectName("StatusPillBtn")
        self.status_24bit_pill.clicked.connect(self._toggle_24bit_guard)

        self.status_preset_pill = QPushButton()
        self.status_preset_pill.setObjectName("StatusPillBtn")
        self.status_preset_pill.setFixedWidth(88)
        self.status_preset_pill.clicked.connect(self._show_preset_preview_menu)

        self.status_update_pill = QPushButton("")
        self.status_update_pill.setObjectName("StatusUpdateBtn")
        self.status_update_pill.setVisible(False)
        self.status_update_pill.setToolTip("有可用更新，點擊查看並安裝")
        self.status_update_pill.clicked.connect(self._open_latest_update_dialog)

        self.version_label = QLabel(f"v{APP_VERSION}")
        self.version_label.setObjectName("MutedLabel")

        sb_row.addWidget(self.speed_label)
        sb_row.addWidget(self.status_label, 1)
        sb_row.addWidget(self.progress_bar)
        sb_row.addWidget(self.cancel_btn)
        sb_row.addWidget(self.open_output_btn)
        sb_row.addWidget(self.status_24bit_pill)
        sb_row.addWidget(self.status_preset_pill)
        sb_row.addWidget(self.status_update_pill)
        sb_row.addWidget(self.version_label)
        return self.status_bar

    @staticmethod
    def _make_toolbar_page() -> QWidget:
        page = QWidget()
        page.setObjectName("ToolbarPage")
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        return page

    @staticmethod
    def _make_toolbar_sep() -> QFrame:
        sep = QFrame()
        sep.setObjectName("ToolbarSep")
        return sep

    @staticmethod
    def _configure_table(headers: list[str], *, accessible_name: str, multi_select: bool = False) -> QTableWidget:
        tbl = QTableWidget(0, len(headers))
        tbl.setAccessibleName(accessible_name)
        tbl.setHorizontalHeaderLabels(headers)
        tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tbl.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
            if multi_select
            else QAbstractItemView.SelectionMode.SingleSelection
        )
        tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tbl.setAlternatingRowColors(False)
        tbl.setShowGrid(False)
        tbl.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tbl.verticalHeader().setVisible(False)
        tbl.verticalHeader().setDefaultSectionSize(50)
        return tbl

    def _jump_to_new_search(self) -> None:
        self.set_mode("gd")
        self._focus_search_box()

    def _on_splitter_moved(self, _pos: int, _index: int) -> None:
        if self.inspector_pane.isVisible() and self.inspector_pane.width() > 0:
            self._saved_inspector_width = self.inspector_pane.width()

    def _lock_inspector_width(self, target_w: int) -> None:
        if self._mode == "queue" or not self.inspector_pane.isVisible() or target_w <= 0:
            return
        total = self.main_splitter.width() - self.main_splitter.handleWidth()
        if total > target_w + 220:
            self.main_splitter.setSizes([total - target_w, target_w])

    def _should_animate(self, animate: bool | None) -> bool:
        if animate is not None:
            return bool(animate)
        return self.isVisible() and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"

    def _set_sidebar_labels_visible(self, show_labels: bool) -> None:
        for btn in self._nav_buttons:
            btn.set_collapsed(not show_labels)

    def _apply_sidebar_state(self) -> None:
        self.nav_sidebar.setFixedWidth(NAV_EXPANDED_WIDTH if self._sidebar_expanded else NAV_COLLAPSED_WIDTH)
        self._set_sidebar_labels_visible(self._sidebar_expanded)

    def _save_persisted_settings(self, **updates: Any) -> None:
        self._persisted_settings = replace(self._persisted_settings, **updates)
        self.settings = replace(self.settings, **updates)
        save_settings(self._persisted_settings, path=self._settings_path)

    def toggle_sidebar(self, _checked: bool = False, *, animate: bool | None = None) -> None:
        """Toggle unified left navigation between 192px and 56px with smooth transition and zero Inspector jump."""
        if self._sidebar_anim is not None:
            self._sidebar_anim.stop()
            self._sidebar_anim = None

        kept_w = (
            self.inspector_pane.width()
            if (self.inspector_pane.isVisible() and self.inspector_pane.width() > 0)
            else self._saved_inspector_width
        )
        cur_w = self.nav_sidebar.width()
        self._sidebar_expanded = not self._sidebar_expanded
        target_w = NAV_EXPANDED_WIDTH if self._sidebar_expanded else NAV_COLLAPSED_WIDTH
        self.sidebar_toggle_btn.setChecked(self._sidebar_expanded)
        self.sidebar_toggle_btn.setIcon(
            make_icon("sidebar", self._palette.text if self._sidebar_expanded else self._palette.muted, size=16)
        )

        if self._persisted_settings.sidebar_visible != self._sidebar_expanded:
            self._save_persisted_settings(sidebar_visible=self._sidebar_expanded)

        if not self._should_animate(animate) or cur_w == target_w:
            self._apply_sidebar_state()
            cw = self.centralWidget()
            if cw is not None and cw.layout() is not None:
                cw.layout().activate()
            self._lock_inspector_width(kept_w)
            QTimer.singleShot(0, lambda w=kept_w: self._lock_inspector_width(w))
            return

        expanding = target_w > cur_w
        if not expanding:
            self._set_sidebar_labels_visible(False)
        revealed = [not expanding]

        anim = QVariantAnimation(self)
        anim.setDuration(180)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.setStartValue(cur_w)
        anim.setEndValue(target_w)

        def _on_step(val: Any) -> None:
            w = int(val)
            self.nav_sidebar.setFixedWidth(w)
            if expanding and not revealed[0] and w >= 132:
                revealed[0] = True
                self._set_sidebar_labels_visible(True)
            self._lock_inspector_width(kept_w)

        def _on_done() -> None:
            if self._sidebar_anim is anim:
                self._sidebar_anim = None
            self._apply_sidebar_state()
            self._lock_inspector_width(kept_w)
            QTimer.singleShot(0, lambda w=kept_w: self._lock_inspector_width(w))

        anim.valueChanged.connect(_on_step)
        anim.finished.connect(_on_done)
        self._sidebar_anim = anim
        anim.start()

    def _animate_inspector_visibility(self, show: bool, *, animate: bool | None = None) -> None:
        was_running = self._inspector_anim is not None
        cur_w = max(0, self.inspector_pane.width()) if self.inspector_pane.isVisible() else 0
        if self._inspector_anim is not None:
            self._inspector_anim.stop()
            self._inspector_anim = None

        self.view_toggle_btn.setChecked(show)
        self.view_toggle_btn.setIcon(
            make_icon("panel_right", self._palette.text if show else self._palette.muted, size=16)
        )
        if not was_running and show == self.inspector_pane.isVisible():
            return

        total = max(0, self.main_splitter.width() - self.main_splitter.handleWidth())
        if not self._should_animate(animate) or total <= 440:
            self.inspector_pane.end_slide(visible=show)
            if show:
                self._lock_inspector_width(self._saved_inspector_width)
                QTimer.singleShot(0, lambda w=self._saved_inspector_width: self._lock_inspector_width(w))
            return

        anim = QVariantAnimation(self)
        anim.setDuration(180)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        if not show:
            if not was_running and cur_w >= 440:
                self._saved_inspector_width = cur_w
            self.inspector_pane.begin_slide(max(cur_w, self._saved_inspector_width))
            anim.setStartValue(cur_w)
            anim.setEndValue(0)

            def _on_close_step(val: Any) -> None:
                w = max(0, int(val))
                self.inspector_pane.setMaximumWidth(w)
                self.main_splitter.setSizes([max(220, total - w), w])

            def _on_close_done() -> None:
                if self._inspector_anim is anim:
                    self._inspector_anim = None
                self.inspector_pane.end_slide(visible=False)

            anim.valueChanged.connect(_on_close_step)
            anim.finished.connect(_on_close_done)
        else:
            target_w = min(self._saved_inspector_width, max(440, total - 240))
            self.inspector_pane.begin_slide(target_w)
            self.inspector_pane.setMaximumWidth(cur_w)
            self.inspector_pane.show()
            self.main_splitter.setSizes([max(220, total - cur_w), cur_w])
            anim.setStartValue(cur_w)
            anim.setEndValue(target_w)

            def _on_open_step(val: Any) -> None:
                w = max(0, int(val))
                self.inspector_pane.setMaximumWidth(w)
                self.main_splitter.setSizes([max(220, total - w), w])

            def _on_open_done() -> None:
                if self._inspector_anim is anim:
                    self._inspector_anim = None
                self.inspector_pane.end_slide(visible=True)
                self._lock_inspector_width(target_w)
                QTimer.singleShot(0, lambda w=target_w: self._lock_inspector_width(w))

            anim.valueChanged.connect(_on_open_step)
            anim.finished.connect(_on_open_done)

        self._inspector_anim = anim
        anim.start()

    def _on_view_button_clicked(self, _checked: bool = False, *, animate: bool | None = None) -> None:
        if self._mode == "queue":
            return
        show = not self.inspector_pane.isVisible()
        self._inspector_hidden_by_user = not show
        self._animate_inspector_visibility(show, animate=animate)

    # --- Brand App Menu, System Tray & Shortcuts ---

    def _build_app_menu(self) -> QMenu:
        """Build top-left Antigravity-inspired compact app menu tailored for Music Tool Box."""
        menu = QMenu(self)
        menu.setMinimumWidth(196)
        text_col = self._palette.text
        self._app_menu_icon_names = [
            "file_audio",
            "folder_plus",
            "folder_open",
            "terminal",
            "settings",
            "arrow_up_circle",
            "log_out",
        ]
        act_local = menu.addAction(make_icon("file_audio", text_col, size=14), "開啟本地音檔...")
        act_batch = menu.addAction(make_icon("folder_plus", text_col, size=14), "開啟批次資料夾...")
        act_output = menu.addAction(make_icon("folder_open", text_col, size=14), "開啟輸出資料夾")
        menu.addSeparator()
        act_cmd = menu.addAction(make_icon("terminal", text_col, size=14), "指令面板")
        act_settings = menu.addAction(make_icon("settings", text_col, size=14), "設定")
        menu.addSeparator()
        act_ver = menu.addAction(f"Version {APP_VERSION}")
        act_ver.setEnabled(False)
        act_update = menu.addAction(make_icon("arrow_up_circle", text_col, size=14), "檢查更新")
        menu.addSeparator()
        act_quit = menu.addAction(make_icon("log_out", text_col, size=14), "退出")

        act_local.triggered.connect(self._pick_local_file)
        act_batch.triggered.connect(self._pick_batch_folder)
        act_output.triggered.connect(self._open_output_dir)
        act_cmd.triggered.connect(self.open_command_palette)
        act_settings.triggered.connect(self._open_settings)
        act_update.triggered.connect(lambda: self.check_for_updates_async(silent=False))
        act_quit.triggered.connect(self._quit_completely)
        return menu

    def _show_app_menu(self) -> None:
        self._set_widget_prop(self.app_menu_btn, "menuOpen", "true")
        menu = self._build_app_menu()
        try:
            pos = self.app_menu_btn.mapToGlobal(QPoint(0, self.app_menu_btn.height() + 4))
            menu.exec(pos)
        finally:
            self._set_widget_prop(self.app_menu_btn, "menuOpen", "false")

    def _build_tray_menu(self) -> QMenu:
        """Build concise tray menu ordered consistently with in-app navigation."""
        menu = QMenu(self)
        act_main = menu.addAction("主視窗")
        menu.addSeparator()
        act_search = menu.addAction("線上搜尋")
        act_local = menu.addAction("本地補全")
        act_batch = menu.addAction("批次補全")
        act_queue = menu.addAction("下載佇列")
        menu.addSeparator()
        act_output = menu.addAction("開啟輸出資料夾")
        act_settings = menu.addAction("設定")
        act_update = menu.addAction("檢查更新")
        menu.addSeparator()
        act_quit = menu.addAction("退出")

        act_main.triggered.connect(self._restore_from_tray)
        act_search.triggered.connect(self._tray_open_search)
        act_local.triggered.connect(self._tray_open_local)
        act_batch.triggered.connect(self._tray_open_batch)
        act_queue.triggered.connect(self._tray_open_queue)
        act_output.triggered.connect(self._open_output_dir)
        act_settings.triggered.connect(self._tray_open_settings)
        act_update.triggered.connect(self._tray_check_updates)
        act_quit.triggered.connect(self._quit_completely)

        self._tray_actions = [
            (act_main, "app_window"),
            (act_search, "search"),
            (act_local, "music"),
            (act_batch, "folder"),
            (act_queue, "queue"),
            (act_output, "folder_open"),
            (act_settings, "settings"),
            (act_update, "arrow_up_circle"),
            (act_quit, "log_out"),
        ]
        self._tray_menu = menu
        for act, icon_name in self._tray_actions:
            act.setIcon(make_icon(icon_name, self._palette.text, size=14))
        return menu

    def _tray_open_local(self) -> None:
        self._restore_from_tray()
        self.set_mode("local")

    def _tray_open_batch(self) -> None:
        self._restore_from_tray()
        self.set_mode("batch")

    def _tray_open_search(self) -> None:
        self._restore_from_tray()
        self.set_mode("gd")
        self._focus_search_box()

    def _tray_open_queue(self) -> None:
        self._restore_from_tray()
        self.set_mode("queue")

    def _tray_open_settings(self) -> None:
        self._restore_from_tray()
        self._open_settings()

    def _tray_check_updates(self) -> None:
        self._restore_from_tray()
        self.check_for_updates_async(silent=False)

    def _init_tray(self) -> None:
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon_path = get_resource_path("packaging/icon.ico")
        icon = QIcon(str(icon_path)) if icon_path.is_file() else self.windowIcon()
        tray = QSystemTrayIcon(icon, self)
        tray.setToolTip("Music Tool Box")
        tray.setContextMenu(self._build_tray_menu())
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray_icon = tray

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        bring_window_to_front(self)

    def _quit_completely(self) -> None:
        self._force_quit = True
        self.close()

    def _notify_tray(self, title: str, message: str) -> None:
        if (
            self.settings.notify_on_complete
            and self._tray_icon is not None
            and self._tray_icon.isVisible()
            and not self.isActiveWindow()
        ):
            self._tray_icon.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 3500)

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+F"), self).activated.connect(self._focus_search_box)
        QShortcut(QKeySequence("Ctrl+K"), self).activated.connect(self.open_command_palette)
        QShortcut(QKeySequence("Ctrl+B"), self).activated.connect(self.toggle_sidebar)
        QShortcut(QKeySequence("Ctrl+,"), self).activated.connect(self._open_settings)
        QShortcut(QKeySequence("Ctrl+1"), self).activated.connect(lambda: self.set_mode("gd"))
        QShortcut(QKeySequence("Ctrl+2"), self).activated.connect(lambda: self.set_mode("local"))
        QShortcut(QKeySequence("Ctrl+3"), self).activated.connect(lambda: self.set_mode("batch"))
        QShortcut(QKeySequence("Ctrl+4"), self).activated.connect(lambda: self.set_mode("queue"))

        for seq in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(seq), self).activated.connect(
                lambda: self.export_btn.isEnabled() and self._trigger_export()
            )

        for w in (
            self,
            self.candidate_table,
            self.queue_table,
            self.preview_slider,
            self.preview_volume_slider,
            self.cover_label,
            self.lyrics_edit.viewport(),
        ):
            w.installEventFilter(self)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        apply_windows_titlebar_theme(
            self,
            is_dark=self._is_dark,
            caption_hex=self._palette.chrome,
            text_hex=self._palette.text,
            border_hex=self._palette.hairline,
        )

    def _setup_search_completer(self) -> None:
        self._search_history_model = QStringListModel(list(self.settings.search_history), self)
        completer = QCompleter(self._search_history_model, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.search_input.setCompleter(completer)
        self._search_completer = completer

    def _record_search_history(self, query: str) -> None:
        cleaned = (query or "").strip()
        if not cleaned:
            return
        hist = [cleaned] + [item for item in self.settings.search_history if item != cleaned]
        hist = hist[:10]
        if hist != self.settings.search_history:
            self._save_persisted_settings(search_history=hist)
            self._search_history_model.setStringList(hist)

    def eventFilter(self, obj: Any, event: Any) -> bool:
        etype = event.type()
        if obj is self.cover_label and etype == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton and self._current_cover is not None:
                self._open_cover_lightbox()
                return True

        if obj is self.preview_volume_slider and etype == QEvent.Type.Wheel:
            delta_steps = 1 if event.angleDelta().y() > 0 else -1
            new_val = max(0, min(100, self.preview_volume_slider.value() + delta_steps * 5))
            self.preview_volume_slider.setValue(new_val)
            return True

        if obj is self.lyrics_edit.viewport() and etype == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton and not self.lyrics_edit.textCursor().hasSelection():
                if self._preview_source and self.audio_player.state in ("playing", "paused"):
                    cursor = self.lyrics_edit.cursorForPosition(event.pos())
                    ts = parse_line_timestamp_sec(cursor.block().text())
                    if ts is not None:
                        self.audio_player.seek(ts)
                        return True

        if etype == QEvent.Type.KeyPress:
            key = event.key()
            if obj is self.queue_table and key == Qt.Key.Key_Delete:
                row = self.queue_table.currentRow()
                if 0 <= row < len(self._gd_queue):
                    self._remove_queue_row(row)
                    return True

            focus = QApplication.focusWidget()
            blocked_types = (
                QLineEdit,
                QPlainTextEdit,
                QTextEdit,
                QAbstractSpinBox,
                QPushButton,
                QCheckBox,
                QComboBox,
            )
            if focus is None or (not isinstance(focus, blocked_types) and focus is not self.batch_table):
                if key == Qt.Key.Key_Space and self.preview_play_btn.isEnabled():
                    self._toggle_preview_play()
                    return True
                if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.audio_player.state in ("playing", "paused"):
                    if self._preview_duration > 0:
                        cur = (self.preview_slider.value() / 1000.0) * self._preview_duration
                        step = -5.0 if key == Qt.Key.Key_Left else 5.0
                        self.audio_player.seek(max(0.0, min(self._preview_duration, cur + step)))
                        return True
        return super().eventFilter(obj, event)

    def _focus_search_box(self) -> None:
        target = {
            "gd": self.search_input,
            "local": self.local_search_input,
            "batch": self.batch_filter_input,
            "queue": self.queue_filter_input,
        }.get(self._mode)
        if target is not None:
            target.setFocus()
            target.selectAll()

    def open_command_palette(self) -> None:
        """Open `Ctrl+K` quick command launcher."""
        commands = [
            PaletteCommand("切換至：線上搜尋下載", "搜尋雙音源並下載最高無損音質", "Ctrl+1", lambda: self.set_mode("gd")),
            PaletteCommand("切換至：本地音檔補全", "為現有音檔補齊封面、標籤與歌詞", "Ctrl+2", lambda: self.set_mode("local")),
            PaletteCommand("切換至：資料夾批次補全", "批次掃描整個資料夾並輸出", "Ctrl+3", lambda: self.set_mode("batch")),
            PaletteCommand("切換至：下載佇列與紀錄", "檢視任務進度、速率與重試失敗項目", "Ctrl+4", lambda: self.set_mode("queue")),
            PaletteCommand("展開 / 收合導覽側欄", "切換左側導覽列展開或精簡圖示條", "Ctrl+B", self.toggle_sidebar),
            PaletteCommand("切換明暗外觀模式", "在系統 / 淺色 / 深色模式間切換", "", self._cycle_theme_mode),
            PaletteCommand("切換 24-bit 無損嚴格模式", "開啟或關閉僅限下載 24-bit FLAC 保護", "", self._toggle_24bit_guard),
            PaletteCommand("開啟輸出資料夾", self.settings.output_dir, "", self._open_output_dir),
            PaletteCommand("變更輸出資料夾...", "選擇新的預設儲存位置", "", self._choose_output_dir),
            PaletteCommand("開啟設定", "分類調整輸出、歌詞、封面與外觀主題", "Ctrl+,", self._open_settings),
            PaletteCommand("檢查軟體更新", "檢查 GitHub Release 最新版本並自動安裝", "", lambda: self.check_for_updates_async(silent=False)),
        ]
        if self._candidates and self._mode == "gd":
            commands.append(
                PaletteCommand("將選取結果加入下載佇列", "把目前選取的搜尋曲目送入佇列", "", lambda: self._add_selected_to_gd_queue())
            )
        if self._gd_queue:
            commands.append(
                PaletteCommand("開始執行佇列下載", f"共 {len(self._gd_queue)} 筆任務紀錄", "", self._trigger_gd_queue_download)
            )
        CommandPaletteDialog(commands, parent=self).exec()

    # --- Theme, Icons, Adaptive Accent ---

    def _theme_btn_label(self) -> str:
        return {
            "system": "System",
            "light": "Light",
            "dark": "Dark",
        }.get(self.settings.theme_mode, "System")

    def apply_theme_settings(
        self,
        *,
        theme_mode: str | None = None,
        theme_preset: str | None = None,
        adaptive_accent: bool | None = None,
        accent_color: str | None = None,
        ui_font_size: int | None = None,
    ) -> None:
        """Apply visual/theme changes immediately and persist them to settings."""
        updates: dict[str, Any] = {}
        if theme_mode is not None:
            updates["theme_mode"] = theme_mode
        if theme_preset is not None:
            updates["theme_preset"] = theme_preset
        if adaptive_accent is not None:
            updates["adaptive_accent"] = adaptive_accent
        if accent_color is not None:
            updates["accent_color"] = accent_color
        if ui_font_size is not None:
            updates["ui_font_size"] = 14 if ui_font_size == 14 else 12
        if not updates:
            return
        self._save_persisted_settings(**updates)
        self._apply_theme()

    def _cycle_theme_mode(self) -> None:
        order = ("system", "light", "dark")
        try:
            nxt = order[(order.index(self.settings.theme_mode) + 1) % len(order)]
        except ValueError:
            nxt = "light"
        self.apply_theme_settings(theme_mode=nxt, theme_preset="default")

    def _show_preset_preview_menu(self) -> None:
        menu = QMenu(self)
        active_tid = theme_id_from_settings(self.settings.theme_mode, self.settings.theme_preset)
        theme_actions: dict[Any, tuple[str, str]] = {}
        for tid, label, mode, preset in UNIFIED_THEME_OPTIONS:
            prefix = "✓ " if tid == active_tid else "   "
            act = menu.addAction(f"{prefix}{label}")
            theme_actions[act] = (mode, preset)

        menu.addSeparator()
        accent_menu = menu.addMenu("Accent Color")
        accent_actions: dict[Any, str] = {}
        preset_def = resolve_theme_palette(is_dark=self._is_dark, preset=self.settings.theme_preset).accent
        for hex_val, lbl in ACCENT_COLOR_OPTIONS:
            mark = "✓ " if self.settings.accent_color == hex_val else "   "
            a_act = accent_menu.addAction(make_color_dot_icon(hex_val or preset_def, size=12), f"{mark}{lbl}")
            accent_actions[a_act] = hex_val
        accent_menu.addSeparator()
        act_custom_accent = accent_menu.addAction("Custom...")

        menu.addSeparator()
        act_more = menu.addAction("Appearance Settings...")

        menu.adjustSize()
        hint = menu.sizeHint()
        pill_rect = self.status_preset_pill.rect()
        pos = self.status_preset_pill.mapToGlobal(QPoint(pill_rect.width() - hint.width(), -hint.height() - 4))
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = max(avail.left() + 4, min(pos.x(), avail.right() - hint.width() - 4))
            y = max(avail.top() + 4, min(pos.y(), avail.bottom() - hint.height() - 4))
            pos = QPoint(x, y)

        chosen = menu.exec(pos)
        if chosen is None:
            return
        if chosen in theme_actions:
            m_val, p_val = theme_actions[chosen]
            self.apply_theme_settings(theme_mode=m_val, theme_preset=p_val)
        elif chosen in accent_actions:
            hx = accent_actions[chosen]
            if hx:
                self.apply_theme_settings(accent_color=hx, adaptive_accent=False)
            else:
                self.apply_theme_settings(accent_color="")
        elif chosen == act_custom_accent:
            picked = QColorDialog.getColor(QColor(self._palette.accent), self, "Pick Custom Accent Color")
            if picked.isValid():
                self.apply_theme_settings(accent_color=picked.name().upper(), adaptive_accent=False)
        elif chosen == act_more:
            self._open_settings(category_index=3)

    def _toggle_24bit_guard(self) -> None:
        new_val = not self.settings.strict_24bit_only
        self._save_persisted_settings(strict_24bit_only=new_val)
        self.pipeline.update_settings(self.settings)
        if self._current_bundle is not None:
            self._refresh_quality_badge(self._current_bundle)
        self._refresh_status_pills()
        self._refresh_icons(self._palette)
        self.toast.show_toast("已開啟「24-bit 無損鎖定」" if new_val else "已關閉「24-bit 無損鎖定」")

    def _refresh_status_pills(self) -> None:
        self.status_24bit_pill.setText("24-bit 鎖定")
        self._set_widget_prop(self.status_24bit_pill, "active", "true" if self.settings.strict_24bit_only else "false")
        self.status_preset_pill.setText(theme_label_for_settings(self.settings.theme_mode, self.settings.theme_preset))
        self.status_preset_pill.setIcon(make_color_dot_icon(self._palette.accent, size=10))

    def _apply_theme(self) -> None:
        app = QApplication.instance()
        qapp = app if isinstance(app, QApplication) else None
        self._is_dark = resolve_is_dark(self.settings.theme_mode, qapp, preset=self.settings.theme_preset)
        cover_bytes = self._current_cover.data if self._current_cover is not None else None
        self._current_accent = resolve_effective_accent(
            is_dark=self._is_dark,
            preset=self.settings.theme_preset,
            accent_color=self.settings.accent_color,
            adaptive_accent=self.settings.adaptive_accent,
            cover_bytes=cover_bytes,
        )

        pal = resolve_theme_palette(
            is_dark=self._is_dark,
            preset=self.settings.theme_preset,
            accent_hex=self._current_accent,
        )
        self._palette = pal
        font_px = 14 if self.settings.ui_font_size == 14 else 12
        theme_key = (self._is_dark, self.settings.theme_preset, self._current_accent, font_px)
        if qapp is not None and theme_key != self._last_theme_key:
            self._last_theme_key = theme_key
            qapp.setPalette(build_qt_palette(pal))
            qapp.setStyleSheet(
                build_app_qss(
                    is_dark=self._is_dark,
                    accent_hex=self._current_accent,
                    preset=self.settings.theme_preset,
                    base_font_px=font_px,
                )
            )
            apply_windows_titlebar_theme(
                self,
                is_dark=self._is_dark,
                caption_hex=pal.chrome,
                text_hex=pal.text,
                border_hex=pal.hairline,
            )

        self._two_line_delegate.set_palette_colors(is_dark=self._is_dark, muted_hex=pal.muted)
        self._progress_delegate.set_theme_colors(
            accent_hex=pal.accent,
            is_dark=self._is_dark,
            success_hex=pal.success,
            warning_hex=pal.warning,
            error_hex=pal.error,
        )
        self._refresh_icons(pal)
        self._refresh_status_pills()
        self.viewport_repaint_tables()
        if self._last_highlighted_line is not None:
            line = self._last_highlighted_line
            self._last_highlighted_line = None
            self._highlight_lyric_line(line)

    def viewport_repaint_tables(self) -> None:
        for tbl in (self.candidate_table, self.batch_table, self.queue_table):
            tbl.viewport().update()

    def _refresh_icons(self, pal: ThemePalette) -> None:
        def _nav_color(active: bool) -> str:
            return pal.accent if active else pal.muted

        self.gd_mode_btn.set_icon("search", _nav_color(self._mode == "gd"))
        self.local_mode_btn.set_icon("music", _nav_color(self._mode == "local"))
        self.batch_mode_btn.set_icon("folder", _nav_color(self._mode == "batch"))
        self.queue_mode_btn.set_icon("queue", _nav_color(self._mode == "queue"))

        theme_icon = {"light": "sun", "dark": "moon"}.get(self.settings.theme_mode, "monitor")
        theme_lbl = self._theme_btn_label()
        self.theme_btn.set_icon(theme_icon, pal.muted)
        self.theme_btn.set_title(theme_lbl)
        self.theme_btn.setToolTip(f"外觀主題：{theme_lbl}（點擊切換）")
        self.settings_btn.set_icon("settings", pal.muted)

        primary_fg = accent_fg_hex(pal.accent)
        insp_active = (self._mode != "queue") and (not self._inspector_hidden_by_user)
        self.sidebar_toggle_btn.setIcon(make_icon("sidebar", pal.text if self._sidebar_expanded else pal.muted, size=16))
        self.cmd_palette_btn.setIcon(make_icon("terminal", pal.muted, size=16))
        self.view_toggle_btn.setIcon(make_icon("panel_right", pal.text if insp_active else pal.muted, size=16))
        self.nav_menu_chevron.setPixmap(make_pixmap("chevron_down", pal.muted, size=10))
        self.pick_local_btn.setIcon(make_icon("file_audio", primary_fg, size=16))
        self.pick_folder_btn.setIcon(make_icon("folder_plus", primary_fg, size=16))
        self.queue_new_btn.setIcon(make_icon("plus", primary_fg, size=16))
        self.batch_select_all_btn.setIcon(make_icon("check_all", pal.muted, size=16))
        self.batch_match_btn.setIcon(make_icon("sparkles", pal.muted, size=16))
        self.batch_retry_failed_btn.setIcon(make_icon("refresh", pal.muted, size=16))

        self.queue_view_start_btn.setIcon(make_icon("play", pal.muted, size=16))
        self.queue_retry_failed_btn.setIcon(make_icon("refresh", pal.muted, size=16))
        self.queue_clear_done_btn.setIcon(make_icon("check", pal.muted, size=16))
        self.queue_clear_all_btn.setIcon(make_icon("trash", pal.muted, size=16))

        for box in (self.gd_search_box, self.local_search_box, self.batch_search_box, self.queue_search_box):
            box.set_icon_color(pal.muted)
        for wrap in (self.cand_table_wrap, self.batch_table_wrap, self.queue_table_wrap):
            wrap.set_icon_color(pal.muted)

        state = self.audio_player.state
        self.preview_play_btn.setIcon(make_icon("pause" if state == "playing" else "play", pal.text, size=12))
        self.preview_stop_btn.setIcon(make_icon("stop", pal.muted, size=12))
        self._update_volume_icon()
        self.copy_url_btn.setIcon(make_icon("copy", pal.muted, size=12))
        self.status_update_pill.setIcon(make_icon("arrow_up_circle", pal.accent, size=14))

        self.open_output_btn.setIcon(make_icon("folder_open", pal.muted, size=16))
        self.status_24bit_pill.setIcon(make_icon("shield", pal.accent if self.settings.strict_24bit_only else pal.muted, size=16))
        for act, icon_name in self._tray_actions:
            act.setIcon(make_icon(icon_name, pal.text, size=14))

    @staticmethod
    def _set_widget_prop(widget: QWidget, prop: str, val: str) -> None:
        if widget.property(prop) == val:
            return
        widget.setProperty(prop, val)
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    # --- Mode Switching & Inline Filtering ---

    def set_mode(self, mode: str) -> None:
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
            self.cand_table_wrap.set_content("搜尋無損曲目", "輸入歌名或「歌手 - 歌名」", "search")
        elif self._mode == "local":
            self.mode_stack.setCurrentIndex(1)
            self.left_table_stack.setCurrentIndex(0)
            self.local_file_label.setVisible(self._local_audio_path is not None)
            self.export_btn.setText(
                "內嵌並覆寫原檔" if self.settings.local_overwrite_in_place else "內嵌並輸出檔案"
            )
            if self._local_audio_path is not None:
                self.cand_table_wrap.set_content("查無相符結果", "調整上方關鍵字重搜", "music")
            else:
                self.cand_table_wrap.set_content(
                    "拖放音檔至此",
                    "FLAC · MP3 · M4A · WAV",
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

    @staticmethod
    def _is_hires_queue_item(item: GDQueueItem) -> bool:
        return "24-bit" in item.quality_text or (
            item.track.quality is not None and item.track.quality.is_24bit_lossless
        )

    @staticmethod
    def _is_flac_queue_item(item: GDQueueItem) -> bool:
        return ("FLAC" in item.quality_text) or (
            item.track.quality is not None and item.track.quality.is_flac
        )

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
                flac = sum(1 for it in self._gd_queue if self._is_flac_queue_item(it) and not self._is_hires_queue_item(it))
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

    # --- Drag & Drop / Local File & Folder Selection ---

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    p = Path(url.toLocalFile())
                    if p.is_dir():
                        event.acceptProposedAction()
                        self.drop_overlay.show_hint(
                            "放開以掃描資料夾",
                            f"批次載入 {p.name}",
                            icon_name="folder",
                            icon_color=self._palette.accent,
                        )
                        return
                    ext = p.suffix.lower()
                    if ext in SUPPORTED_IMAGE_EXTS:
                        event.acceptProposedAction()
                        self.drop_overlay.show_hint(
                            "放開以更換專輯封面",
                            p.name,
                            icon_name="sparkles",
                            icon_color=self._palette.accent,
                        )
                        return
                    if ext in SUPPORTED_AUDIO_EXTS:
                        event.acceptProposedAction()
                        self.drop_overlay.show_hint(
                            "放開以載入本地音檔",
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

    # --- Batch Folder Logic ---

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
        self.batch_table_wrap.set_empty(len(self._batch_items) == 0)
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
        main_cell = QTableWidgetItem(item.audio_path.name)
        main_cell.setData(ROLE_PRIMARY, item.audio_path.name)
        main_cell.setData(ROLE_SUBTITLE, self._batch_match_summary(item))
        main_cell.setData(ROLE_ICON_NAME, "disc" if is_hires else "music")
        main_cell.setData(ROLE_ICON_COLOR, pal.success if _batch_item_state(item) == "done" else pal.muted)
        self.batch_table.setItem(row, 1, main_cell)
        self.batch_table.setItem(row, 2, QTableWidgetItem(self._batch_lyric_summary(item)))

        status_item = QTableWidgetItem(item.status)
        st = _batch_item_state(item)
        status_color = {"failed": pal.error, "done": pal.success, "ready": pal.info}.get(st)
        if item.status.startswith("已跳過"):
            status_color = pal.warning
        if status_color:
            status_item.setForeground(QColor(status_color))
        self.batch_table.setItem(row, 3, status_item)
        self._suppress_batch_events = False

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
        busy = self._active_worker is not None and self._active_worker.isRunning()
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

    def _on_batch_row_selected(self) -> None:
        if self._suppress_batch_events:
            return
        self._sync_right_pane_to_active_batch_item()
        row = self.batch_table.currentRow()
        if not (0 <= row < len(self._batch_items)):
            return
        self._active_batch_idx = row
        item = self._batch_items[row]
        if item.bundle is not None:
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
        else:
            self._show_unmatched_batch_preview(item)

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
        if self._mode == "batch" and row == self._active_batch_idx and item.bundle is not None:
            self.apply_bundle_to_ui(item.bundle)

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
        menu = QMenu(self)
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

        def _work() -> TrackBundle:
            try:
                return self.pipeline.prepare_local_file_with_query(item.audio_path, custom_query)
            except Exception as exc:
                item.error = str(exc) or exc.__class__.__name__
                item.status = f"失敗：{item.error}"
                raise

        def _done(bundle: TrackBundle) -> None:
            self.pipeline._populate_batch_item_from_bundle(item, bundle)
            self._refresh_batch_row(row, item)
            self._update_batch_counts()
            if self._mode == "batch" and row == self._active_batch_idx:
                self.apply_bundle_to_ui(bundle)
            self.status_label.setText(f"已重新匹配：{bundle.selected_track.artist_str} - {bundle.selected_track.name}")

        self._launch_worker(_work, on_success=_done, status_text=f"正在手動搜尋「{custom_query}」...")

    def _on_batch_match_finished(self, summary: tuple[int, int]) -> None:
        ok, failed = summary
        self._populate_batch_table()
        self._update_batch_counts()
        if self._active_batch_idx is not None and 0 <= self._active_batch_idx < len(self._batch_items):
            active = self._batch_items[self._active_batch_idx]
            if active.bundle is not None:
                self.apply_bundle_to_ui(active.bundle)
        elif self._batch_items and self._batch_items[0].bundle is not None:
            self._active_batch_idx = 0
            self.batch_table.selectRow(0)
            self.apply_bundle_to_ui(self._batch_items[0].bundle)
        msg = f"批次匹配完成：成功 {ok} 首，失敗 {failed} 首"
        self.status_label.setText(msg)
        self.toast.show_toast(msg, level="success" if failed == 0 else "warning")

    # --- Background Job Orchestration ---

    def _set_busy(self, busy: bool, status_text: str | None = None) -> None:
        self.search_btn.setEnabled(not busy)
        self.gd_search_box.icon_btn.setEnabled(not busy)
        self.local_search_btn.setEnabled(not busy)
        self.batch_match_btn.setEnabled(not busy and bool(self._batch_items))
        has_failed = any(_batch_item_state(it) == "failed" for it in self._batch_items)
        self.batch_retry_failed_btn.setEnabled(not busy and has_failed)
        self.pick_folder_btn.setEnabled(not busy)
        self.refetch_lyrics_btn.setEnabled(not busy and bool(self.title_edit.text().strip()))
        self.queue_add_btn.setEnabled(not busy and bool(self._candidates))
        self.queue_start_btn.setEnabled(not busy and self._has_pending_queue_items())
        self.queue_clear_btn.setEnabled(not busy and bool(self._gd_queue))
        self.queue_view_start_btn.setEnabled(not busy and self._has_pending_queue_items())
        self.queue_retry_failed_btn.setEnabled(not busy and self._has_failed_queue_items())
        self.queue_clear_done_btn.setEnabled(not busy and self._has_done_queue_items())
        self.queue_clear_all_btn.setEnabled(not busy and bool(self._gd_queue))
        self.cancel_btn.setVisible(busy)
        self.cancel_btn.setEnabled(busy)
        self.progress_bar.setVisible(busy)
        if busy:
            self.export_btn.setEnabled(False)
        else:
            self._update_export_enabled()
            self._on_speed_changed(0.0)
        if status_text is not None:
            self.status_label.setText(status_text)

    def _on_speed_changed(self, bps: float) -> None:
        if bps <= 0.0:
            self.speed_label.setText("↓ 0 B/s")
            self._set_widget_prop(self.speed_label, "idle", "true")
        else:
            self.speed_label.setText(f"↓ {format_speed(bps)}")
            self._set_widget_prop(self.speed_label, "idle", "false")

    def _cancel_active_task(self) -> None:
        if self._active_worker is not None and self._active_worker.isRunning():
            self._active_worker.cancel()
            self._job_seq += 1
            self.status_label.setText("正在取消...")
            self.cancel_btn.setEnabled(False)
            self._on_speed_changed(0.0)

    def _launch_worker(
        self,
        fn: Callable[..., Any],
        *args: Any,
        on_success: Callable[[Any], None],
        status_text: str,
        use_worker_callbacks: bool = False,
        use_item_callback: bool = False,
        use_speed_callback: bool = False,
        **extra_kwargs: Any,
    ) -> None:
        if self._active_worker is not None and self._active_worker.isRunning():
            self._active_worker.cancel()
            self._active_worker.wait(500)

        self._job_seq += 1
        seq = self._job_seq
        self.progress_bar.setRange(0, 100 if use_worker_callbacks else 0)
        self.progress_bar.setValue(0)
        self._set_busy(True, status_text)

        worker = TaskWorker(fn, *args, parent=self, **extra_kwargs)
        if use_worker_callbacks:
            worker.set_kwarg("status_cb", worker.emit_status)
            worker.set_kwarg("progress_cb", worker.emit_progress)
            worker.set_kwarg("cancel_event", worker.cancel_event)
        if use_speed_callback:
            worker.set_kwarg("speed_cb", worker.emit_speed)
            worker.speed_changed.connect(lambda bps: seq == self._job_seq and self._on_speed_changed(bps))
        if use_item_callback:
            worker.set_kwarg("item_cb", worker.emit_item)
            worker.item_updated.connect(lambda idx, item: seq == self._job_seq and self._on_batch_item_updated(idx, item))

        worker.status_changed.connect(lambda msg: seq == self._job_seq and self.status_label.setText(msg))
        worker.progress_changed.connect(
            lambda cur, tot: seq == self._job_seq and (self.progress_bar.setRange(0, tot), self.progress_bar.setValue(cur))
        )

        def _done(res: Any) -> None:
            if seq != self._job_seq:
                return
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100)
            self._set_busy(False)
            on_success(res)

        def _err(msg: str) -> None:
            if seq != self._job_seq:
                return
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self._set_busy(False, f"失敗：{msg}")
            if "已取消" not in msg:
                QMessageBox.warning(self, "操作失敗", msg)

        worker.result_ready.connect(_done)
        worker.error_occurred.connect(_err)
        self._active_worker = worker
        worker.start()

    # --- Search & Candidate Loading ---

    def trigger_search(self) -> None:
        if self._mode == "local":
            kw = self.local_search_input.text().strip()
            if not kw:
                return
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
        )

    def _on_search_finished(self, tracks: list[GDTrack]) -> None:
        self.populate_candidates(tracks)
        if not tracks:
            self.status_label.setText("查無搜尋結果，請調整關鍵字或切換音源")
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
                pal.muted if t.is_variant_penalized else (pal.info if t.source == "joox" else pal.accent),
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

    def _on_candidate_selected(self) -> None:
        if self._suppress_table_select:
            return
        sel_model = self.candidate_table.selectionModel()
        if sel_model is not None and len(sel_model.selectedRows()) > 1:
            return
        row = self.candidate_table.currentRow()
        if 0 <= row < len(self._candidates):
            self._load_candidate_bundle(self._candidates[row])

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

        menu = QMenu(self)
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

    # --- Persistent Download Queue & Task Table ---

    def _has_pending_queue_items(self) -> bool:
        return any(_queue_item_state(it) in ("pending", "error", "active") for it in self._gd_queue)

    def _has_failed_queue_items(self) -> bool:
        return any(_queue_item_state(it) == "error" for it in self._gd_queue)

    def _has_done_queue_items(self) -> bool:
        return any(_queue_item_state(it) in ("done", "skipped") for it in self._gd_queue)

    def _persist_queue(self) -> None:
        try:
            save_task_queue(self._gd_queue, path=self._tasks_path)
        except Exception:
            pass

    def _refresh_gd_queue_bar(self) -> None:
        busy = self._active_worker is not None and self._active_worker.isRunning()
        count = len(self._gd_queue)
        pending = sum(1 for it in self._gd_queue if _queue_item_state(it) not in ("done", "skipped"))
        self.queue_mode_btn.set_badge_count(count)
        self.queue_status_label.setText(f"佇列：{count} 首" if pending == count else f"佇列：{pending} 待載 / {count} 筆")
        self.queue_add_btn.setEnabled(not busy and bool(self._candidates))
        self.queue_start_btn.setEnabled(not busy and pending > 0)
        self.queue_clear_btn.setEnabled(not busy and count > 0)
        self.queue_view_start_btn.setEnabled(not busy and pending > 0)
        self.queue_retry_failed_btn.setEnabled(not busy and self._has_failed_queue_items())
        self.queue_clear_done_btn.setEnabled(not busy and self._has_done_queue_items())
        self.queue_clear_all_btn.setEnabled(not busy and count > 0)
        self.queue_view_summary_label.setText(f"{pending} 待載 / {count}")

    def _refresh_queue_table(self) -> None:
        self.queue_table.setRowCount(len(self._gd_queue))
        for row, item in enumerate(self._gd_queue):
            self._update_queue_row(row, item)
        self.queue_table_wrap.set_empty(len(self._gd_queue) == 0)
        self._refresh_gd_queue_bar()
        if self._mode == "queue":
            self._refresh_filter_bars()
            self.apply_sidebar_filter(self._queue_filter)

    def _update_queue_row(self, row: int, item: GDQueueItem) -> None:
        if not (0 <= row < self.queue_table.rowCount()):
            return
        pal = self._palette
        t = item.track
        is_hires = self._is_hires_queue_item(item)
        main_item = QTableWidgetItem(t.name)
        main_item.setData(ROLE_PRIMARY, t.name)
        main_item.setData(ROLE_SUBTITLE, f"{t.artist_str or '未知歌手'} · {t.source_label}")
        main_item.setData(ROLE_ICON_NAME, "disc" if is_hires else "music")
        main_item.setData(ROLE_ICON_COLOR, pal.info if is_hires else pal.muted)
        self.queue_table.setItem(row, 0, main_item)

        qual_txt = item.quality_text or (format_bytes(item.total_bytes) if item.total_bytes > 0 else "—")
        self.queue_table.setItem(row, 1, QTableWidgetItem(qual_txt))

        prog_state = _queue_item_state(item)
        prog_item = QTableWidgetItem(f"{item.progress}%")
        prog_item.setData(ROLE_PROGRESS, item.progress)
        prog_item.setData(ROLE_TASK_STATE, prog_state)
        self.queue_table.setItem(row, 2, prog_item)

        if prog_state == "active":
            stat_primary = f"{format_speed(item.speed_bps)} · 下載中" if item.speed_bps > 0 else item.status
            stat_sub = (
                f"{format_bytes(item.downloaded_bytes)} / {format_bytes(item.total_bytes)}"
                if (item.downloaded_bytes > 0 and item.total_bytes > 0)
                else "正在解析音訊串流"
            )
            stat_color = pal.info
        elif prog_state == "done":
            stat_primary = "已完成"
            stat_sub = item.output_path.name if item.output_path is not None else ""
            stat_color = pal.success
        elif prog_state == "error":
            stat_primary = "已取消" if item.status == "已取消" else "失敗"
            stat_sub = item.error or item.status.replace("失敗：", "")
            stat_color = pal.error
        elif prog_state == "skipped":
            stat_primary = "已跳過"
            stat_sub = item.output_path.name if item.output_path is not None else "檔案已存在"
            stat_color = pal.warning
        else:
            stat_primary = "等待中"
            stat_sub = ""
            stat_color = pal.muted

        stat_item = QTableWidgetItem(stat_primary)
        stat_item.setData(ROLE_PRIMARY, stat_primary)
        stat_item.setData(ROLE_PRIMARY_COLOR, stat_color)
        stat_item.setData(ROLE_SUBTITLE, stat_sub)
        self.queue_table.setItem(row, 3, stat_item)
        self.queue_table.setItem(row, 4, QTableWidgetItem(item.created_at))

    def _add_selected_to_gd_queue(self, explicit_rows: list[int] | None = None) -> None:
        rows = explicit_rows if explicit_rows is not None else self._selected_candidate_rows()
        if not rows:
            return
        existing_keys = {(it.track.source, it.track.id) for it in self._gd_queue}
        added = 0
        for r in rows:
            t = self._candidates[r]
            key = (t.source, t.id)
            if key in existing_keys:
                continue
            existing_keys.add(key)
            self._gd_queue.append(GDQueueItem(track=t, candidates=list(self._candidates)))
            added += 1
        if added == 0:
            self.toast.show_toast("所選曲目已在下載佇列中", level="info")
            return
        self._persist_queue()
        self._refresh_queue_table()
        msg = f"已加入 {added} 首至下載佇列（共 {len(self._gd_queue)} 首）"
        self.status_label.setText(msg)
        self.toast.show_toast(msg, level="success")

    def _confirm_clear_gd_queue(self) -> None:
        if not self._gd_queue:
            return
        ans = QMessageBox.question(
            self,
            "確認清空佇列",
            f"確定清空全部 {len(self._gd_queue)} 筆下載佇列與紀錄？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._clear_gd_queue()

    def _clear_gd_queue(self) -> None:
        self._gd_queue.clear()
        self._persist_queue()
        self._refresh_queue_table()
        self.status_label.setText("已清空下載佇列")
        self.toast.show_toast("已清空下載佇列", level="info")

    def _clear_completed_gd_queue(self) -> None:
        before = len(self._gd_queue)
        self._gd_queue = [it for it in self._gd_queue if _queue_item_state(it) not in ("done", "skipped")]
        removed = before - len(self._gd_queue)
        self._persist_queue()
        self._refresh_queue_table()
        if removed:
            self.toast.show_toast(f"已移除 {removed} 筆已完成任務", level="info")

    def _start_queue_worker(self, status_text: str, *, only_indices: set[int] | None = None) -> None:
        self.audio_player.stop_sync()
        kwargs: dict[str, Any] = {}
        if only_indices is not None:
            kwargs["only_indices"] = only_indices
        self._launch_worker(
            self.pipeline.run_gd_queue_export,
            self._gd_queue,
            on_success=self._on_gd_queue_finished,
            status_text=status_text,
            use_worker_callbacks=True,
            use_item_callback=True,
            use_speed_callback=True,
            **kwargs,
        )

    def _retry_failed_queue_items(self) -> None:
        indices = {idx for idx, it in enumerate(self._gd_queue) if _queue_item_state(it) == "error"}
        if not indices:
            return
        for idx in indices:
            self._gd_queue[idx].status = "待下載"
            self._gd_queue[idx].error = ""
            self._gd_queue[idx].progress = 0
        self._refresh_queue_table()
        self._start_queue_worker(f"正在重試 {len(indices)} 筆失敗佇列任務...", only_indices=indices)

    def _trigger_gd_queue_download(self) -> None:
        if not self._has_pending_queue_items():
            return
        pending_count = sum(1 for it in self._gd_queue if _queue_item_state(it) not in ("done", "skipped"))
        self._start_queue_worker(f"正在執行 GD 佇列下載 ({pending_count} 首)...")

    def _on_queue_row_double_clicked(self, row: int, _col: int) -> None:
        if not (0 <= row < len(self._gd_queue)):
            return
        item = self._gd_queue[row]
        if item.output_path is not None and item.output_path.exists():
            self._reveal_in_explorer(item.output_path)
        elif _queue_item_state(item) in ("pending", "error"):
            item.status = "待下載"
            item.error = ""
            item.progress = 0
            self._update_queue_row(row, item)
            self._start_queue_worker(f"正在下載：{item.track.name}...", only_indices={row})

    def _remove_queue_row(self, row: int) -> None:
        if 0 <= row < len(self._gd_queue):
            del self._gd_queue[row]
            self._persist_queue()
            self._refresh_queue_table()

    def _move_queue_row(self, row: int, delta: int) -> None:
        target = row + delta
        if not (0 <= row < len(self._gd_queue) and 0 <= target < len(self._gd_queue)):
            return
        self._gd_queue[row], self._gd_queue[target] = self._gd_queue[target], self._gd_queue[row]
        self._persist_queue()
        self._refresh_queue_table()
        self.queue_table.selectRow(target)

    def _on_queue_context_menu(self, pos: Any) -> None:
        row = self.queue_table.rowAt(pos.y())
        if not (0 <= row < len(self._gd_queue)):
            return
        item = self._gd_queue[row]
        menu = QMenu(self)
        act_retry = menu.addAction("立即下載 / 重試此任務")
        act_reveal = menu.addAction("在檔案總管中顯示") if (item.output_path and item.output_path.exists()) else None
        act_copy = menu.addAction("複製「歌手 - 歌名」")
        menu.addSeparator()
        act_up = menu.addAction("上移一項") if row > 0 else None
        act_down = menu.addAction("下移一項") if row < len(self._gd_queue) - 1 else None
        act_remove = menu.addAction("從佇列移除")

        chosen = menu.exec(self.queue_table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen == act_retry:
            item.status = "待下載"
            item.error = ""
            item.progress = 0
            self._update_queue_row(row, item)
            self._start_queue_worker(f"正在下載：{item.track.name}...", only_indices={row})
        elif act_reveal is not None and chosen == act_reveal and item.output_path is not None:
            self._reveal_in_explorer(item.output_path)
        elif chosen == act_copy:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(f"{item.track.artist_str} - {item.track.name}".strip(" -"))
            self.toast.show_toast(f"已複製：{item.track.artist_str} - {item.track.name}")
        elif act_up is not None and chosen == act_up:
            self._move_queue_row(row, -1)
        elif act_down is not None and chosen == act_down:
            self._move_queue_row(row, 1)
        elif chosen == act_remove:
            self._remove_queue_row(row)

    def _on_gd_queue_item_updated(self, idx: int, item: GDQueueItem) -> None:
        self._update_queue_row(idx, item)
        self._refresh_gd_queue_bar()
        self.queue_status_label.setText(f"佇列：{idx + 1}/{len(self._gd_queue)} 首")
        self.status_label.setText(f"佇列 ({idx + 1}/{len(self._gd_queue)})：{item.track.name} — {item.status}")
        if _queue_item_state(item) in ("done", "error", "skipped"):
            self._persist_queue()
            if self._mode == "queue":
                self._refresh_filter_bars()

    def _on_gd_queue_finished(self, summary: tuple[int, int]) -> None:
        ok, failed = summary
        self._persist_queue()
        self._refresh_queue_table()
        msg = f"佇列下載完成：成功 {ok} 首，失敗 {failed} 首"
        self.status_label.setText(msg)
        self.toast.show_toast(msg, level="success" if failed == 0 else "warning")
        self._notify_tray("佇列下載完成", msg)
        if ok > 0 and self.settings.auto_open_output_on_complete:
            self._open_output_dir()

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
            )
        else:
            self._launch_worker(
                self.pipeline.prepare_gd_bundle,
                track,
                self._candidates,
                on_success=self.apply_bundle_to_ui,
                status_text="正在驗證最高音質與抓取逐字歌詞...",
            )

    def apply_bundle_to_ui(self, bundle: TrackBundle, *, apply_cover: bool = True) -> None:
        """Populate right-side preview, metadata inputs, cover, quality badge, and lyrics."""
        self._suppress_editor_sync = True
        self._current_bundle = bundle
        self._original_meta = dict(bundle.original_meta) if bundle.local_audio_path is not None else {}
        t = bundle.selected_track
        self.title_edit.setText(t.name)
        self.artist_edit.setText(t.artist_str)
        self.album_edit.setText(t.album)
        self.track_num_edit.setText(self._original_meta.get("track_number", ""))
        self.year_edit.setText(self._original_meta.get("year", ""))
        self.album_artist_edit.setText(self._original_meta.get("album_artist", ""))

        if apply_cover:
            self._set_cover(bundle.cover)
        self._refresh_quality_badge(bundle)
        note = bundle.selection_note.strip()
        show_note = bool(note) and (
            (bundle.local_quality is None and bundle.selected_track.quality is None)
            or any(k in note for k in ("失敗", "警告", "錯誤", "未能", "找不到"))
        )
        self.selection_note_label.setText(note if show_note else "")
        self.selection_note_label.setVisible(show_note)

        self._populate_lyric_candidates(bundle.lyric_candidates, bundle.lyrics)
        self._highlight_lyric_line(None)
        if bundle.local_audio_path is not None:
            dur = bundle.local_quality.duration_sec if bundle.local_quality else None
            self._update_preview_source(str(bundle.local_audio_path), dur)
        else:
            dur = bundle.selected_track.quality.duration_sec if bundle.selected_track.quality else None
            self._update_preview_source(bundle.selected_track.audio_url or "", dur)
        self._suppress_editor_sync = False
        self.refetch_lyrics_btn.setEnabled(bool(self.title_edit.text().strip()))
        self._refresh_tag_diff()
        self._update_export_enabled()
        self.status_label.setText("已備妥")

    def _refresh_tag_diff(self) -> None:
        if self._mode in ("gd", "queue") or not self._original_meta:
            for ed in (
                self.title_edit,
                self.artist_edit,
                self.album_edit,
                self.track_num_edit,
                self.year_edit,
                self.album_artist_edit,
            ):
                self._set_widget_prop(ed, "fieldChanged", "false")
            self.tag_diff_label.setVisible(False)
            self.tag_diff_label.setText("")
            return

        pairs = (
            ("歌名", self.title_edit, self._original_meta.get("title", "")),
            ("歌手", self.artist_edit, self._original_meta.get("artist", "")),
            ("專輯", self.album_edit, self._original_meta.get("album", "")),
            ("曲目", self.track_num_edit, self._original_meta.get("track_number", "")),
            ("年份", self.year_edit, self._original_meta.get("year", "")),
            ("專歌", self.album_artist_edit, self._original_meta.get("album_artist", "")),
        )
        diffs: list[str] = []
        for label, widget, old_val in pairs:
            new_val = widget.text().strip()
            changed = bool(new_val and new_val != old_val)
            self._set_widget_prop(widget, "fieldChanged", "true" if changed else "false")
            if changed:
                diffs.append(f"{label} {old_val or '(空)'}→{new_val}")

        if self._current_cover is not None:
            diffs.append("取代封面" if self._original_meta.get("has_cover") else "+封面")
        if self.lyrics_edit.toPlainText().strip():
            diffs.append("更新歌詞" if self._original_meta.get("has_lyrics") else "+歌詞")

        self.tag_diff_label.setText("標籤變更：" + " · ".join(diffs) if diffs else "")
        self.tag_diff_label.setVisible(bool(diffs))

    def _refresh_quality_badge(self, bundle: TrackBundle) -> None:
        if bundle.local_quality is not None:
            q = bundle.local_quality
            state = "hi_res" if q.is_24bit_lossless else "standard"
            self.quality_badge.setText(f"本地音質：{q.quality_label()}")
        else:
            q = bundle.selected_track.quality
            if q is None:
                state = "neutral"
                self.quality_badge.setText("無法取得音訊串流")
            elif q.is_24bit_lossless:
                state = "hi_res"
                detail = q.quality_label().replace("24-bit FLAC · ", "")
                self.quality_badge.setText(f"24-bit 無損 · {detail} ({bundle.selected_track.source_label})")
            else:
                state = "standard"
                suffix = " · 需 24-bit" if self.settings.strict_24bit_only else ""
                self.quality_badge.setText(f"{q.quality_label()} ({bundle.selected_track.source_label}){suffix}")

        self.quality_badge.setToolTip(self.quality_badge.text())
        self._set_widget_prop(self.quality_badge, "qualityState", state)
        self._update_export_enabled()

    def _update_export_enabled(self) -> None:
        if self._mode == "queue":
            enabled = False
        elif self._mode == "batch":
            enabled = any(it.checked for it in self._batch_items)
        elif self._current_bundle is None:
            enabled = False
        elif self._current_bundle.local_audio_path is not None:
            enabled = self._current_bundle.local_audio_path.is_file()
        else:
            q = self._current_bundle.selected_track.quality
            enabled = bool(
                self._current_bundle.selected_track.audio_url
                and q is not None
                and (not self.settings.strict_24bit_only or q.is_24bit_lossless)
            )
        self.export_btn.setEnabled(enabled)

    # --- Audio Preview Bar ---

    def _sync_copy_url_visibility(self) -> None:
        is_http = self._mode == "gd" and self._preview_source.startswith(("http://", "https://"))
        self.copy_url_btn.setVisible(is_http)
        self.copy_url_btn.setEnabled(is_http)

    def _update_preview_source(self, source: str, duration_sec: float | None = None) -> None:
        clean_src = source.strip()
        if clean_src == self._preview_source and self.audio_player.state != "stopped":
            if duration_sec and duration_sec > 0:
                self._preview_duration = float(duration_sec)
            self._sync_copy_url_visibility()
            return
        if clean_src != self._preview_source and self.audio_player.state != "stopped":
            self.audio_player.stop()
        self._preview_source = clean_src
        self._preview_duration = float(duration_sec) if duration_sec and duration_sec > 0 else 0.0
        self._reset_preview_controls(has_src=bool(self._preview_source))
        self._sync_copy_url_visibility()

    def _reset_preview_controls(self, *, has_src: bool) -> None:
        self.preview_play_btn.setText("試聽")
        self.preview_play_btn.setIcon(make_icon("play", self._palette.text, size=12))
        self.preview_play_btn.setEnabled(has_src)
        self.preview_stop_btn.setEnabled(False)
        self.preview_slider.setEnabled(False)
        self.preview_slider.blockSignals(True)
        self.preview_slider.setValue(0)
        self.preview_slider.blockSignals(False)
        self.preview_time_label.setText(f"00:00 / {format_mmss(self._preview_duration)}")

    def _toggle_preview_play(self) -> None:
        if not self._preview_source:
            return
        state = self.audio_player.state
        if state == "playing":
            self.audio_player.pause()
        elif state == "paused":
            self.audio_player.resume()
        else:
            self.audio_player.set_volume(self.preview_volume_slider.value() / 100.0)
            self.audio_player.play(self._preview_source)

    def _on_preview_state_changed(self, state: str) -> None:
        if state == "playing":
            self.preview_play_btn.setText("暫停")
            self.preview_play_btn.setIcon(make_icon("pause", self._palette.text, size=12))
            self.preview_stop_btn.setEnabled(True)
            self.preview_slider.setEnabled(True)
        elif state == "paused":
            self.preview_play_btn.setText("繼續")
            self.preview_play_btn.setIcon(make_icon("play", self._palette.text, size=12))
            self.preview_stop_btn.setEnabled(True)
            self.preview_slider.setEnabled(True)
        else:
            self._reset_preview_controls(has_src=bool(self._preview_source))
            self._highlight_lyric_line(None)

    def _on_preview_position_changed(self, pos_sec: float, dur_sec: float) -> None:
        if dur_sec > 0:
            self._preview_duration = dur_sec
        dur = self._preview_duration
        if not self._slider_dragging and dur > 0:
            ratio = max(0, min(1000, int((pos_sec / dur) * 1000)))
            self.preview_slider.blockSignals(True)
            self.preview_slider.setValue(ratio)
            self.preview_slider.blockSignals(False)
            self.preview_time_label.setText(f"{format_mmss(pos_sec)} / {format_mmss(dur)}")
        if self.audio_player.state == "playing" and self.settings.lyrics_style != LyricsStyle.PLAIN_TEXT:
            self._highlight_lyric_line(find_active_lyric_line(self.lyrics_edit.toPlainText(), pos_sec))

    def _highlight_lyric_line(self, line_idx: int | None) -> None:
        if line_idx == self._last_highlighted_line:
            return
        self._last_highlighted_line = line_idx
        if line_idx is None:
            self.lyrics_edit.setExtraSelections([])
            return

        block = self.lyrics_edit.document().findBlockByLineNumber(line_idx)
        if not block.isValid():
            self.lyrics_edit.setExtraSelections([])
            return

        bg, fg = lyric_highlight_colors(is_dark=self._is_dark, accent_hex=self._current_accent)
        sel = QTextEdit.ExtraSelection()
        fmt = QTextCharFormat()
        fmt.setBackground(bg)
        fmt.setForeground(fg)
        fmt.setProperty(QTextCharFormat.Property.FullWidthSelection, True)
        sel.format = fmt
        cursor = QTextCursor(block)
        sel.cursor = cursor
        self.lyrics_edit.setExtraSelections([sel])

        if not self.lyrics_edit.hasFocus():
            rect = self.lyrics_edit.cursorRect(cursor)
            vp_h = self.lyrics_edit.viewport().height()
            sb = self.lyrics_edit.verticalScrollBar()
            if vp_h > 0 and (rect.top() < int(vp_h * 0.22) or rect.bottom() > int(vp_h * 0.72)):
                target = sb.value() + (rect.center().y() - int(vp_h * 0.38))
                sb.setValue(max(sb.minimum(), min(sb.maximum(), target)))

    def _on_preview_slider_pressed(self) -> None:
        self._slider_dragging = True

    def _on_preview_slider_moved(self, value: int) -> None:
        if self._preview_duration > 0:
            target = (value / 1000.0) * self._preview_duration
            self.preview_time_label.setText(f"{format_mmss(target)} / {format_mmss(self._preview_duration)}")

    def _on_preview_slider_released(self) -> None:
        self._slider_dragging = False
        if self._preview_duration > 0:
            self.audio_player.seek((self.preview_slider.value() / 1000.0) * self._preview_duration)

    def _on_preview_error(self, msg: str) -> None:
        self.status_label.setText(msg)
        self.toast.show_toast(msg, level="error")

    def _copy_preview_url(self) -> None:
        if self._preview_source.startswith(("http://", "https://")):
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(self._preview_source)
            self.status_label.setText("已複製試聽連結（含時效性，可貼到瀏覽器或 VLC）")
            self.toast.show_toast("已複製試聽連結（可貼到瀏覽器或 VLC）", level="info")

    # --- Cover & Lyrics ---

    @staticmethod
    def _rounded_cover_pixmap(pix: QPixmap, size: int = 128, radius: int = 12) -> QPixmap:
        dpr = 2
        scaled = pix.scaled(
            size * dpr,
            size * dpr,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        out = QPixmap(scaled.size())
        out.fill(Qt.GlobalColor.transparent)
        out.setDevicePixelRatio(float(dpr))
        w_pt = scaled.width() / dpr
        h_pt = scaled.height() / dpr
        painter = QPainter(out)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(0.0, 0.0, w_pt, h_pt, float(radius), float(radius))
        painter.setClipPath(path)
        painter.drawPixmap(QRectF(0.0, 0.0, w_pt, h_pt), scaled, QRectF(0.0, 0.0, float(scaled.width()), float(scaled.height())))
        painter.setClipping(False)
        painter.setPen(QPen(QColor(128, 128, 128, 42), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(0.5, 0.5, w_pt - 1.0, h_pt - 1.0), float(radius), float(radius))
        painter.end()
        return out

    def _on_volume_slider_changed(self, value: int) -> None:
        if value > 0:
            self._last_nonzero_volume = value
        self.audio_player.set_volume(value / 100.0)
        self._update_volume_icon()

    def _toggle_preview_mute(self) -> None:
        cur = self.preview_volume_slider.value()
        if cur > 0:
            self._last_nonzero_volume = cur
            self.preview_volume_slider.setValue(0)
        else:
            self.preview_volume_slider.setValue(max(20, self._last_nonzero_volume))

    def _update_volume_icon(self) -> None:
        val = self.preview_volume_slider.value()
        icon_name = "volume_mute" if val <= 0 else ("volume_low" if val < 50 else "volume_high")
        self.preview_mute_btn.setIcon(make_icon(icon_name, self._palette.muted, size=14))

    def _toggle_more_tags(self, _checked: bool = False, *, animate: bool | None = None) -> None:
        if self._more_tags_anim is not None:
            self._more_tags_anim.stop()
            self._more_tags_anim = None

        show = not self.more_tags_widget.isVisible()
        self.more_tags_btn.setChecked(show)
        self.more_tags_btn.setText("進階標籤 ▾" if show else "進階標籤 ▸")

        if not self._should_animate(animate):
            self.more_tags_widget.setMaximumHeight(16777215)
            self.more_tags_widget.setVisible(show)
            return

        anim = QVariantAnimation(self)
        anim.setDuration(160)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        if show:
            self.more_tags_widget.setMaximumHeight(0)
            self.more_tags_widget.setVisible(True)
            target_h = max(1, self.more_tags_widget.sizeHint().height())
            anim.setStartValue(0)
            anim.setEndValue(target_h)

            def _on_expand_done() -> None:
                if self._more_tags_anim is anim:
                    self._more_tags_anim = None
                self.more_tags_widget.setMaximumHeight(16777215)

            anim.finished.connect(_on_expand_done)
        else:
            start_h = max(0, self.more_tags_widget.height())
            anim.setStartValue(start_h)
            anim.setEndValue(0)

            def _on_collapse_done() -> None:
                if self._more_tags_anim is anim:
                    self._more_tags_anim = None
                self.more_tags_widget.setVisible(False)
                self.more_tags_widget.setMaximumHeight(16777215)

            anim.finished.connect(_on_collapse_done)

        anim.valueChanged.connect(lambda val: self.more_tags_widget.setMaximumHeight(max(0, int(val))))
        self._more_tags_anim = anim
        anim.start()

    def _set_cover(self, cover: CoverArt | None) -> None:
        self._current_cover = cover
        has_valid = False
        if cover is None:
            self.cover_label.setPixmap(QPixmap())
            self.cover_label.setText("無封面")
            self.cover_dim_label.setText("-")
            self.cover_label.setCursor(Qt.CursorShape.ArrowCursor)
        else:
            pix = QPixmap()
            if pix.loadFromData(cover.data):
                self.cover_label.setPixmap(self._rounded_cover_pixmap(pix, size=self.cover_label.width(), radius=12))
                self.cover_label.setText("")
                fmt = cover.mime.split("/")[-1].upper()
                self.cover_dim_label.setText(f"{cover.width}×{cover.height} {fmt}")
                self.cover_label.setCursor(Qt.CursorShape.PointingHandCursor)
                has_valid = True
            else:
                self.cover_label.setText("封面載入失敗")
                self.cover_dim_label.setText("-")
                self.cover_label.setCursor(Qt.CursorShape.ArrowCursor)

        self.save_cover_btn.setEnabled(has_valid)
        self._set_widget_prop(self.cover_label, "hasCover", "true" if has_valid else "false")
        if self.settings.adaptive_accent:
            self._apply_theme()
        self._refresh_tag_diff()

    def _open_cover_lightbox(self) -> None:
        if self._current_cover is None:
            return
        CoverLightboxDialog(
            self._current_cover,
            self._palette,
            on_download=self._save_cover_to_file,
            on_replace=self._pick_local_cover,
            parent=self,
        ).exec()

    def _save_cover_to_file(self) -> None:
        if self._current_cover is None:
            return
        mime = self._current_cover.mime.lower()
        ext = ".png" if "png" in mime else (".webp" if "webp" in mime else ".jpg")
        stem = sanitize_filename(
            f"{self.artist_edit.text().strip()} - {self.title_edit.text().strip()}".strip(" -") or "cover"
        )
        out_dir = Path(self.settings.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "下載專輯封面",
            str(out_dir / f"{stem}{ext}"),
            "圖片檔案 (*.jpg *.jpeg *.png *.webp);;所有檔案 (*.*)",
        )
        if not chosen:
            return
        dest = Path(chosen)
        dest.write_bytes(self._current_cover.data)
        self.status_label.setText(f"已下載封面：{dest.name}")
        self.toast.show_toast(f"已下載封面：{dest.name}", level="success")

    def _save_lyrics_to_file(self) -> None:
        text = self.lyrics_edit.toPlainText().strip()
        if not text:
            return
        ext = ".txt" if self.settings.lyrics_style == LyricsStyle.PLAIN_TEXT else ".lrc"
        stem = sanitize_filename(
            f"{self.artist_edit.text().strip()} - {self.title_edit.text().strip()}".strip(" -") or "lyrics"
        )
        out_dir = Path(self.settings.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "下載歌詞檔案",
            str(out_dir / f"{stem}{ext}"),
            "LRC 歌詞 (*.lrc);;純文字 (*.txt);;所有檔案 (*.*)",
        )
        if not chosen:
            return
        dest = Path(chosen)
        dest.write_text(text + "\n", encoding="utf-8")
        self.status_label.setText(f"已下載歌詞：{dest.name}")
        self.toast.show_toast(f"已下載歌詞：{dest.name}", level="success")

    def _pick_local_cover(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "選擇封面圖片",
            "",
            "圖片檔案 (*.jpg *.jpeg *.png *.webp *.bmp)",
        )
        if not chosen:
            return
        try:
            cover = load_cover_from_file(Path(chosen))
            self._set_cover(cover)
            self._on_editor_field_changed()
            self.status_label.setText(f"已更換本地封面 ({cover.width}×{cover.height})")
            self.toast.show_toast("已套用新封面", level="success")
        except Exception as exc:
            QMessageBox.warning(self, "讀取封面失敗", str(exc))

    def _update_lyric_type_badge(self, cand: LyricResult | None) -> None:
        if cand is None:
            text, state = "無歌詞", "neutral"
        elif cand.is_verbatim:
            if cand.censor_count == 0 and cand.uncensored_from:
                text, state = "逐字 · 已還原*", "restored"
            elif cand.censor_count == 0:
                text, state = "逐字原文", "verbatim"
            else:
                text, state = f"逐字 · 含*遮蔽({cand.censor_count})", "censored"
        elif cand.censor_count > 0:
            text, state = f"逐行 · 含*遮蔽({cand.censor_count})", "censored"
        else:
            text, state = "逐行原文", "line"

        self.lyric_type_badge.setText(text)
        self._set_widget_prop(self.lyric_type_badge, "lyricState", state)

    def _populate_lyric_candidates(self, candidates: list[LyricResult], selected: LyricResult | None) -> None:
        self.lyric_combo.blockSignals(True)
        self.lyric_combo.clear()
        for cand in candidates:
            self.lyric_combo.addItem(cand.display_label(), cand)
        if selected is not None:
            for idx in range(self.lyric_combo.count()):
                if self.lyric_combo.itemData(idx) is selected:
                    self.lyric_combo.setCurrentIndex(idx)
                    break
        self.lyric_combo.blockSignals(False)

        self._update_lyric_type_badge(selected)
        self._highlight_lyric_line(None)
        lyr_text = selected.text if selected is not None else ""
        self.lyrics_edit.setPlainText(lyr_text)
        self.save_lyrics_btn.setEnabled(bool(lyr_text.strip()))
        self._sync_offset_controls()

    def _on_lyric_candidate_changed(self, index: int) -> None:
        cand = self.lyric_combo.itemData(index)
        if isinstance(cand, LyricResult):
            self._suppress_editor_sync = True
            self._update_lyric_type_badge(cand)
            self._highlight_lyric_line(None)
            self.lyrics_edit.setPlainText(cand.text)
            if self._current_bundle is not None:
                self._current_bundle.lyrics = cand
            self._suppress_editor_sync = False
            self._sync_offset_controls()
            self._refresh_tag_diff()
            if self._mode == "batch":
                self._sync_right_pane_to_active_batch_item()

    def _sync_offset_controls(self) -> None:
        show_offset = self.settings.lyrics_style != LyricsStyle.PLAIN_TEXT
        has_text = bool(self.lyrics_edit.toPlainText().strip())
        active = self.lyric_combo.currentData()
        offset_ms = active.offset_ms if isinstance(active, LyricResult) else 0
        self.offset_reset_btn.setText("0.0s" if offset_ms == 0 else f"{offset_ms / 1000:+.1f}s")
        self.offset_segment_group.setVisible(show_offset)
        for btn in self._offset_widgets:
            btn.setVisible(show_offset)
            btn.setEnabled(show_offset and has_text)

    def _shift_active_lyrics(self, delta_ms: int, *, reset: bool = False) -> None:
        if self.settings.lyrics_style == LyricsStyle.PLAIN_TEXT:
            return
        active = self.lyric_combo.currentData()
        if isinstance(active, LyricResult):
            actual_delta = (-active.offset_ms) if reset else delta_ms
            if actual_delta == 0:
                return
            active.offset_ms += actual_delta
            if active.raw_lyrics is not None:
                active.raw_lyrics = shift_lddc_lyrics(active.raw_lyrics, actual_delta)
            if active.raw_text:
                active.raw_text = shift_lrc_timestamps(active.raw_text, actual_delta)
            title = self.title_edit.text().strip()
            artist = self.artist_edit.text().strip()
            album = self.album_edit.text().strip()
            if active.raw_lyrics is not None or active.raw_text:
                active.text = reformat_lyric_result(
                    active,
                    style=self.settings.lyrics_style,
                    ms_digits=self.settings.lrc_ms_digits,
                    title=title,
                    artist=artist,
                    album=album,
                )
            else:
                active.text = shift_lrc_timestamps(active.text, actual_delta)

            self._suppress_editor_sync = True
            self._highlight_lyric_line(None)
            self.lyrics_edit.setPlainText(active.text)
            self._suppress_editor_sync = False
        else:
            if reset:
                return
            cur_text = self.lyrics_edit.toPlainText()
            if not cur_text.strip():
                return
            self._suppress_editor_sync = True
            self._highlight_lyric_line(None)
            self.lyrics_edit.setPlainText(shift_lrc_timestamps(cur_text, delta_ms))
            self._suppress_editor_sync = False

        self._sync_offset_controls()
        if self._mode == "batch":
            self._sync_right_pane_to_active_batch_item()

    def _reformat_bundle_candidates(self, bundle: TrackBundle, title: str, artist: str, album: str) -> None:
        for cand in bundle.lyric_candidates:
            if cand.raw_lyrics is None and not cand.raw_text:
                cand.raw_text = cand.text
            cand.text = reformat_lyric_result(
                cand,
                style=self.settings.lyrics_style,
                ms_digits=self.settings.lrc_ms_digits,
                title=title,
                artist=artist,
                album=album,
            )

    def _reformat_current_candidates(self) -> None:
        title = self.title_edit.text().strip()
        artist = self.artist_edit.text().strip()
        album = self.album_edit.text().strip()

        if self._current_bundle is not None and self._current_bundle.lyric_candidates:
            self._reformat_bundle_candidates(self._current_bundle, title, artist, album)
            active = self.lyric_combo.currentData()
            if isinstance(active, LyricResult):
                self._suppress_editor_sync = True
                self.lyrics_edit.setPlainText(active.text)
                self._suppress_editor_sync = False
                if self._mode == "batch":
                    self._sync_right_pane_to_active_batch_item()

        for item in self._batch_items:
            if item.bundle is None or item.bundle is self._current_bundle:
                continue
            old_text = item.bundle.lyrics.text if item.bundle.lyrics is not None else ""
            self._reformat_bundle_candidates(
                item.bundle,
                item.edited_title or item.bundle.selected_track.name,
                item.edited_artist or item.bundle.selected_track.artist_str,
                item.edited_album or item.bundle.selected_track.album,
            )
            if item.bundle.lyrics is not None and (not item.edited_lyrics or item.edited_lyrics == old_text):
                item.edited_lyrics = item.bundle.lyrics.text

    def _on_lyric_style_changed(self, index: int) -> None:
        style = self.lyric_style_combo.itemData(index)
        if isinstance(style, LyricsStyle) and style != self.settings.lyrics_style:
            self._save_persisted_settings(lyrics_style=style)
            self.pipeline.update_settings(self.settings)
            self._reformat_current_candidates()
            self._sync_offset_controls()
            if style == LyricsStyle.PLAIN_TEXT:
                self._highlight_lyric_line(None)

    def _refetch_lyrics(self) -> None:
        title = self.title_edit.text().strip()
        if not title:
            return
        artists = [a.strip() for a in self.artist_edit.text().split("/") if a.strip()]
        album = self.album_edit.text().strip()
        duration = None
        gd_track = None
        if self._current_bundle is not None:
            gd_track = self._current_bundle.selected_track
            if self._current_bundle.local_quality and self._current_bundle.local_quality.duration_sec:
                duration = self._current_bundle.local_quality.duration_sec
            elif gd_track.quality and gd_track.quality.duration_sec:
                duration = gd_track.quality.duration_sec

        self._launch_worker(
            self.pipeline.refetch_lyrics,
            title,
            artists,
            album,
            duration,
            gd_track,
            on_success=self._on_lyrics_refetched,
            status_text="正在重新抓取逐字原文歌詞...",
        )

    def _on_lyrics_refetched(self, result: tuple[LyricResult | None, list[LyricResult]]) -> None:
        best, all_cands = result
        if self._current_bundle is not None:
            self._current_bundle.lyrics = best
            self._current_bundle.lyric_candidates = all_cands
        self._suppress_editor_sync = True
        self._populate_lyric_candidates(all_cands, best)
        self._suppress_editor_sync = False
        if self._mode == "batch":
            self._sync_right_pane_to_active_batch_item()
        self.status_label.setText(f"已更新歌詞：{best.display_label()}" if best is not None else "找不到可用歌詞")

    # --- Export ---

    def _trigger_export(self) -> None:
        if self._mode == "batch":
            checked_count = sum(1 for it in self._batch_items if it.checked)
            if checked_count == 0:
                return
            self._sync_right_pane_to_active_batch_item()
            if self.settings.local_overwrite_in_place:
                ans = QMessageBox.question(
                    self,
                    "確認批次覆寫原檔",
                    f"即將直接覆寫 {checked_count} 個原始音檔的標籤、封面與歌詞。\n確定繼續？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if ans != QMessageBox.StandardButton.Yes:
                    return
            folder_name = self._batch_folder.name if self._batch_folder else ""
            self.audio_player.stop_sync()
            self._launch_worker(
                self.pipeline.run_batch_export,
                self._batch_items,
                folder_name,
                on_success=self._on_batch_export_finished,
                status_text=f"正在批次處理 {checked_count} 首音檔...",
                use_worker_callbacks=True,
                use_item_callback=True,
            )
            return

        if self._current_bundle is None:
            return

        if self._current_bundle.local_audio_path is not None and self.settings.local_overwrite_in_place:
            ans = QMessageBox.question(
                self,
                "確認覆寫原檔",
                f"即將直接覆寫原始音檔的標籤與封面：\n{self._current_bundle.local_audio_path}\n確定繼續？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return

        title = self.title_edit.text().strip()
        artist = self.artist_edit.text().strip()
        album = self.album_edit.text().strip()
        track_number = self.track_num_edit.text().strip()
        year = self.year_edit.text().strip()
        album_artist = self.album_artist_edit.text().strip()
        lyrics = self.lyrics_edit.toPlainText()

        def _run_export(
            status_cb: Any = None,
            progress_cb: Any = None,
            speed_cb: Any = None,
            cancel_event: Any = None,
        ) -> Path | None:
            assert self._current_bundle is not None
            try:
                return self.pipeline.export_bundle(
                    self._current_bundle,
                    title=title,
                    artist=artist,
                    album=album,
                    lyrics=lyrics,
                    cover=self._current_cover,
                    track_number=track_number,
                    year=year,
                    album_artist=album_artist,
                    progress_cb=progress_cb,
                    status_cb=status_cb,
                    speed_cb=speed_cb,
                    cancel_event=cancel_event,
                )
            except OutputSkippedError:
                return None

        self.audio_player.stop_sync()
        self._launch_worker(
            _run_export,
            on_success=self._on_export_finished,
            status_text="準備下載並內嵌輸出...",
            use_worker_callbacks=True,
            use_speed_callback=True,
        )

    def _on_export_finished(self, out_path: Path | None) -> None:
        if out_path is None:
            self.status_label.setText("已跳過：輸出位置已有同名檔案")
            self.toast.show_toast("同名檔案已存在，依設定跳過輸出", level="warning")
            return
        self.status_label.setText(f"完成：{out_path}")
        self.toast.show_toast(f"輸出完成：{out_path.name}", level="success")
        self._notify_tray("輸出完成", out_path.name)
        if self.settings.auto_open_output_on_complete:
            self._open_output_dir()

    def _on_batch_export_finished(self, result: tuple[int, int, Path]) -> None:
        ok, failed, _ = result
        self._populate_batch_table()
        self._update_batch_counts()
        msg = f"批次完成：成功 {ok} 首，失敗 {failed} 首"
        self.status_label.setText(msg)
        self.toast.show_toast(msg, level="success" if failed == 0 else "warning")
        self._notify_tray("批次輸出完成", msg)
        if ok > 0 and self.settings.auto_open_output_on_complete:
            self._open_output_dir()

    # --- Software Updates ---

    def check_for_updates_async(
        self,
        *,
        silent: bool = False,
        repo_override: str | None = None,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        """Check GitHub Releases in a dedicated background thread without cancelling audio jobs."""
        raw_repo = repo_override if repo_override is not None else self.settings.github_repo
        repo = resolve_update_repo(raw_repo, get_app_root())
        if not repo:
            msg = "請先填寫 GitHub 儲存庫（owner/repo）"
            if on_status is not None:
                on_status(msg)
            if not silent:
                self.toast.show_toast("請先至「設定 → 關於」填寫 GitHub 儲存庫（owner/repo）", level="info")
            return

        if self._update_check_worker is not None and self._update_check_worker.isRunning():
            return

        worker = TaskWorker(check_for_updates, repo, APP_VERSION, parent=self)

        def _on_checked(res: Any) -> None:
            has_upd, rel, msg = res
            if on_status is not None:
                on_status(msg)
            if has_upd and isinstance(rel, ReleaseInfo):
                self._latest_release = rel
                self.status_update_pill.setText(f"v{rel.version}")
                self.status_update_pill.setIcon(make_icon("arrow_up_circle", self._palette.accent, size=14))
                self.status_update_pill.setVisible(True)
                if not silent:
                    self._open_latest_update_dialog()
                elif rel.version != self.settings.skipped_update_version:
                    self.toast.show_toast(f"發現新版本 v{rel.version}，可於右下角點擊更新", level="info")
            elif not silent:
                self.toast.show_toast(msg, level="info")

        def _on_check_err(err: str) -> None:
            if on_status is not None:
                on_status(f"檢查失敗：{err}")
            if not silent:
                self.toast.show_toast(f"檢查更新失敗：{err}", level="warning")

        worker.result_ready.connect(_on_checked)
        worker.error_occurred.connect(_on_check_err)
        worker.finished.connect(lambda: setattr(self, "_update_check_worker", None))
        self._update_check_worker = worker
        worker.start()

    def _open_latest_update_dialog(self) -> None:
        if self._latest_release is None:
            return
        dlg = UpdateDialog(
            self._latest_release,
            self._palette,
            current_version=APP_VERSION,
            app_root=get_app_root(),
            on_skip_version=lambda ver: self._save_persisted_settings(skipped_update_version=ver),
            on_restart_requested=self._quit_completely,
            parent=self,
        )
        dlg.exec()

    def _prompt_close_behavior(
        self,
        *,
        has_active_task: bool,
        show_remember: bool = True,
    ) -> tuple[CloseBehavior | None, bool]:
        dlg = CloseConfirmDialog(
            self._palette,
            has_active_task=has_active_task,
            show_remember=show_remember,
            default_behavior=CloseBehavior.MINIMIZE_TO_TRAY,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None, False
        return dlg.selected_behavior, dlg.remember_choice

    def closeEvent(self, event: Any) -> None:
        tray_ready = self._tray_icon is not None and self._tray_icon.isVisible()
        if not self._force_quit and tray_ready:
            has_active = bool(self._active_worker is not None and self._active_worker.isRunning())
            behavior = self.settings.close_behavior
            if behavior == CloseBehavior.ASK and self.settings.minimize_to_tray:
                behavior = CloseBehavior.MINIMIZE_TO_TRAY

            if behavior == CloseBehavior.ASK or (behavior == CloseBehavior.EXIT and has_active):
                chosen, remember = self._prompt_close_behavior(
                    has_active_task=has_active,
                    show_remember=(behavior == CloseBehavior.ASK),
                )
                if chosen is None:
                    event.ignore()
                    return
                if remember and behavior == CloseBehavior.ASK:
                    self._save_persisted_settings(
                        close_behavior=chosen,
                        minimize_to_tray=(chosen == CloseBehavior.MINIMIZE_TO_TRAY),
                    )
                behavior = chosen

            if behavior == CloseBehavior.MINIMIZE_TO_TRAY:
                event.ignore()
                self.hide()
                if not self._tray_notified_once:
                    self._tray_notified_once = True
                    self._tray_icon.showMessage(
                        "Music Tool Box",
                        "已縮小至系統匣，點擊圖標還原",
                        QSystemTrayIcon.MessageIcon.Information,
                        2500,
                    )
                return

        is_max = bool(self.isMaximized())
        geo = self.normalGeometry() if is_max else self.geometry()
        insp_w = (
            self.inspector_pane.width()
            if (self.inspector_pane.isVisible() and self.inspector_pane.width() >= 420)
            else self._saved_inspector_width
        )
        self._save_persisted_settings(
            window_width=max(1080, geo.width()),
            window_height=max(720, geo.height()),
            window_maximized=is_max,
            inspector_width=max(420, min(900, int(insp_w))),
        )
        self._persist_queue()
        for anim_attr in ("_sidebar_anim", "_inspector_anim", "_more_tags_anim"):
            anim = getattr(self, anim_attr, None)
            if anim is not None:
                anim.stop()
                setattr(self, anim_attr, None)
        self.audio_player.close()
        if self._active_worker is not None and self._active_worker.isRunning():
            self._active_worker.cancel()
            self._active_worker.wait(1500)
        if self._update_check_worker is not None and self._update_check_worker.isRunning():
            self._update_check_worker.cancel()
            self._update_check_worker.wait(1000)
        if self._tray_icon is not None:
            self._tray_icon.hide()
        self.pipeline.close()
        super().closeEvent(event)
