"""Pure layout and widget builders for MainWindow shell, toolbar, workspace tables, inspector, and status bar."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from ..config import get_resource_path
from ..models import LyricsStyle
from ..updater import APP_VERSION
from .icons import load_rounded_icon_pixmap, make_pixmap
from .widgets import (
    ClipDrawerFrame,
    FilterPillBar,
    FluxSearchBox,
    NavSidebarButton,
    TableWithEmptyState,
    TaskProgressDelegate,
    TwoLineItemDelegate,
)

SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
NAV_EXPANDED_WIDTH = 192
NAV_COLLAPSED_WIDTH = 56


class _WindowBuilderMixin:
    """Widget construction methods shared by MainWindow."""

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

        # Unified theme switching lives in Settings & StatusBar menu;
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
            "搜尋歌曲",
            accessible_name="搜尋歌曲關鍵字",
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
            "篩選任務",
            accessible_name="篩選下載任務",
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
            "選擇或拖放資料夾",
            "支援 FLAC · MP3 · M4A · WAV · OGG · OPUS",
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
            "從「線上搜尋」加入歌曲至佇列",
            "queue",
            cta_text="新增下載",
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
        self.cover_label = QLabel("尚無封面")
        self.cover_label.setFixedSize(128, 128)
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_label.setObjectName("CoverPreview")
        self.cover_label.setProperty("hasCover", "false")
        self.cover_label.setToolTip("點擊放大預覽或拖放圖片至此更換封面")
        self.cover_dim_label = QLabel("—")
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
        self.quality_badge = QLabel("未選取歌曲")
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
        self.track_num_edit.setPlaceholderText("選填")
        self.track_num_edit.setAccessibleName("曲目編號")
        self.year_edit = QLineEdit()
        self.year_edit.setPlaceholderText("選填")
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

        self.lyric_type_badge = QLabel("尚無歌詞")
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
        self.lyrics_edit.setPlaceholderText("尚無歌詞")
        self.lyrics_edit.textChanged.connect(self._on_lyrics_text_changed)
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
