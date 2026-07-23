from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import os
from pathlib import Path
import sys
import time

from PySide6.QtCore import QProcess, QSettings, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QCloseEvent,
    QDesktopServices,
    QKeySequence,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .app_paths import (
    asset_path,
    history_database_path,
    queue_state_path,
)
from . import __version__
from .app_updater import (
    AppUpdater,
    AppUpdateResult,
    launch_portable_update,
)
from .dialogs import BatchAddDialog, HistoryDialog, QueueDialog, SettingsDialog
from .douyin_auth import DouyinSession, WEBENGINE_AVAILABLE, is_douyin_url
from .error_messages import (
    browser_cookie_read_failed,
    browser_cookie_read_guidance,
    fresh_cookie_guidance,
    needs_fresh_browser_cookies,
    is_transient_download_error,
)
from .history import HistoryStore
from .models import AnalysisRequest, DownloadOptions, MediaInfo, OptionValidationError
from .parsers import ProgressUpdate
from .runner import YtDlpRunner
from .toolchain import Toolchain, discover_toolchain
from .task_queue import DownloadQueue
from .updater import UpdateResult, YtDlpUpdater


_USE_SELECTED_COOKIE = object()


class MainWindow(QMainWindow):
    def __init__(
        self,
        settings: QSettings | None = None,
        *,
        queue_path: Path | None = None,
        history_path: Path | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("视频下载器")
        self.resize(1200, 820)
        self.setMinimumSize(1020, 700)

        external_settings = settings is not None
        self.settings = settings or QSettings("LocalVideoTools", "视频下载器")
        if external_settings and self.settings.fileName():
            test_data_root = Path(self.settings.fileName()).resolve().parent
            queue_path = queue_path or test_data_root / "queue.json"
            history_path = history_path or test_data_root / "history.sqlite3"
        self.download_queue = DownloadQueue(queue_path or queue_state_path(), self)
        self.history_store = HistoryStore(history_path or history_database_path())
        self.toolchain: Toolchain = discover_toolchain()
        self.runner = YtDlpRunner(self.toolchain, self)
        self.ytdlp_updater = YtDlpUpdater(self)
        self.app_updater = AppUpdater(__version__, self)
        self._operation: str | None = None
        self._last_output_files: list[Path] = []
        self._active_output_dir: Path | None = None
        self._active_cookie_file: Path | None = None
        self._douyin_session: DouyinSession | None = None
        self._douyin_auth_state = "unverified"
        self._download_warning: str | None = None
        self._update_was_manual = False
        self._app_update_was_manual = False
        self._app_update_download_active = False
        self._pending_toolchain_refresh = False
        self._analyzed_url = ""
        self._analyzed_playlist_count: int | None = None
        self._active_queue_task_id: str | None = None
        self._active_download_options: DownloadOptions | None = None
        self._active_download_title = ""
        self._automatic_retries = 2

        self._build_ui()
        self._connect_signals()
        self._install_shortcuts()
        self._restore_settings()
        self._refresh_dependency_text()
        self._media_kind_changed()
        self._cookie_source_changed()
        self._playlist_mode_changed()
        QTimer.singleShot(2000, self._auto_check_ytdlp_update)
        QTimer.singleShot(3500, self._auto_check_app_update)

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("centralRoot")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(18, 16, 18, 12)
        root.setSpacing(12)

        header = QFrame()
        header.setObjectName("topBar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 15, 20, 15)
        header_layout.setSpacing(15)

        logo = QLabel()
        logo.setObjectName("appLogo")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setFixedSize(46, 46)
        logo_pixmap = QPixmap(str(asset_path("app-icon.png")))
        if not logo_pixmap.isNull():
            logo.setPixmap(
                logo_pixmap.scaled(
                    46,
                    46,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        header_layout.addWidget(logo)

        brand_layout = QVBoxLayout()
        brand_layout.setContentsMargins(0, 0, 0, 0)
        brand_layout.setSpacing(2)
        title = QLabel("视频下载器")
        title.setObjectName("appTitle")
        subtitle = QLabel("快速解析网页视频，选择你需要的画质与格式")
        subtitle.setObjectName("subtitle")
        brand_layout.addWidget(title)
        brand_layout.addWidget(subtitle)
        header_layout.addLayout(brand_layout)
        header_layout.addStretch(1)

        environment_layout = QVBoxLayout()
        environment_layout.setContentsMargins(0, 0, 0, 0)
        environment_layout.setSpacing(6)
        self.dependency_label = QLabel()
        self.dependency_label.setObjectName("environmentSummary")
        self.dependency_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        environment_layout.addWidget(self.dependency_label)
        badge_layout = QHBoxLayout()
        badge_layout.setContentsMargins(0, 0, 0, 0)
        badge_layout.setSpacing(6)
        self.ytdlp_badge = QLabel("yt-dlp")
        self.ffmpeg_badge = QLabel("FFmpeg")
        self.deno_badge = QLabel("Deno")
        for badge in (self.ytdlp_badge, self.ffmpeg_badge, self.deno_badge):
            badge.setObjectName("toolBadge")
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge_layout.addWidget(badge)
        self.update_menu_button = QToolButton()
        self.update_menu_button.setObjectName("updateButton")
        self.update_menu_button.setText("更新")
        self.update_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.update_menu = QMenu(self.update_menu_button)
        self.auto_update_action = self.update_menu.addAction("自动安装 yt-dlp 更新")
        self.auto_update_action.setCheckable(True)
        self.check_update_action = self.update_menu.addAction("立即检查更新")
        self.update_menu.addSeparator()
        self.auto_update_app_action = self.update_menu.addAction("自动检查软件更新")
        self.auto_update_app_action.setCheckable(True)
        self.check_app_update_action = self.update_menu.addAction("检查软件新版本")
        self.update_menu_button.setMenu(self.update_menu)
        self.update_menu_button.setToolTip("管理 yt-dlp 自动更新")
        badge_layout.addWidget(self.update_menu_button)
        self.queue_button = QToolButton()
        self.queue_button.setObjectName("headerActionButton")
        self.queue_button.setText("队列")
        self.queue_button.setToolTip("查看批量下载任务")
        badge_layout.addWidget(self.queue_button)
        self.history_button = QToolButton()
        self.history_button.setObjectName("headerActionButton")
        self.history_button.setText("历史")
        self.history_button.setToolTip("查看下载历史")
        badge_layout.addWidget(self.history_button)
        self.settings_button = QToolButton()
        self.settings_button.setObjectName("headerActionButton")
        self.settings_button.setText("设置")
        self.settings_button.setToolTip("管理默认参数与更新策略")
        badge_layout.addWidget(self.settings_button)
        environment_layout.addLayout(badge_layout)
        header_layout.addLayout(environment_layout)
        root.addWidget(header)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("mainSplitter")
        splitter.setChildrenCollapsible(False)

        left_scroll = QScrollArea()
        left_scroll.setObjectName("contentScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_content = QWidget()
        left_content.setObjectName("scrollContent")
        left_content.setMinimumWidth(500)
        left_layout = QVBoxLayout(left_content)
        left_layout.setContentsMargins(0, 0, 7, 0)
        left_layout.setSpacing(12)
        left_scroll.setWidget(left_content)

        url_card, url_layout = self._create_card(
            "视频地址",
            "粘贴 YouTube 或其他 yt-dlp 支持的网站链接",
        )
        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://www.youtube.com/watch?v=...")
        self.url_edit.setClearButtonEnabled(True)
        self.paste_button = QPushButton("粘贴")
        self.paste_button.setObjectName("secondaryButton")
        self.analyze_button = QPushButton("分析视频")
        self.analyze_button.setObjectName("primaryButton")
        url_row.addWidget(self.url_edit, 1)
        url_row.addWidget(self.paste_button)
        url_row.addWidget(self.analyze_button)
        url_layout.addLayout(url_row)
        left_layout.addWidget(url_card)

        info_card = QFrame()
        info_card.setObjectName("card")
        info_layout = QVBoxLayout(info_card)
        info_layout.setContentsMargins(18, 16, 18, 16)
        info_layout.setSpacing(7)
        info_header = QHBoxLayout()
        info_heading = QLabel("视频信息")
        info_heading.setObjectName("sectionTitle")
        self.media_state_badge = QLabel("等待分析")
        self.media_state_badge.setObjectName("statusPill")
        info_header.addWidget(info_heading)
        info_header.addStretch(1)
        info_header.addWidget(self.media_state_badge)
        info_layout.addLayout(info_header)
        self.media_title = QLabel("还没有读取视频信息")
        self.media_title.setObjectName("mediaTitle")
        self.media_title.setTextFormat(Qt.TextFormat.PlainText)
        self.media_title.setWordWrap(True)
        self.media_meta = QLabel("粘贴链接并点击“分析视频”，这里会显示标题、作者和清晰度")
        self.media_meta.setObjectName("muted")
        self.media_meta.setTextFormat(Qt.TextFormat.PlainText)
        self.media_meta.setWordWrap(True)
        self.media_meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info_layout.addWidget(self.media_title)
        info_layout.addWidget(self.media_meta)
        left_layout.addWidget(info_card)

        task_card = QFrame()
        task_card.setObjectName("card")
        task_layout = QVBoxLayout(task_card)
        task_layout.setContentsMargins(18, 16, 18, 18)
        task_layout.setSpacing(10)
        task_header = QHBoxLayout()
        task_heading = QLabel("下载状态")
        task_heading.setObjectName("sectionTitle")
        self.cancel_button = QPushButton("取消任务")
        self.cancel_button.setObjectName("dangerButton")
        self.cancel_button.setEnabled(False)
        self.open_folder_button = QPushButton("打开文件夹")
        self.open_folder_button.setObjectName("secondaryButton")
        task_header.addWidget(task_heading)
        task_header.addStretch(1)
        task_header.addWidget(self.cancel_button)
        task_header.addWidget(self.open_folder_button)
        task_layout.addLayout(task_header)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("等待下载")
        self.task_status = QLabel("准备就绪，完成设置后点击右侧的“开始下载”")
        self.task_status.setObjectName("muted")
        self.task_status.setWordWrap(True)
        task_layout.addWidget(self.progress_bar)
        task_layout.addWidget(self.task_status)

        log_heading = QLabel("运行日志")
        log_heading.setObjectName("fieldLabel")
        self.log_output = QPlainTextEdit()
        self.log_output.setObjectName("logOutput")
        self.log_output.setReadOnly(True)
        self.log_output.setPlaceholderText("分析与下载日志会显示在这里")
        self.log_output.setMaximumBlockCount(1000)
        self.log_output.setMinimumHeight(150)
        task_layout.addWidget(log_heading)
        task_layout.addWidget(self.log_output, 1)
        left_layout.addWidget(task_card, 1)

        right_panel = QWidget()
        right_panel.setObjectName("rightPane")
        right_panel_layout = QVBoxLayout(right_panel)
        right_panel_layout.setContentsMargins(7, 0, 0, 0)
        right_panel_layout.setSpacing(12)

        right_scroll = QScrollArea()
        right_scroll.setObjectName("settingsScroll")
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right_scroll.setMinimumWidth(390)
        right_content = QWidget()
        right_content.setObjectName("scrollContent")
        right_content.setMinimumWidth(370)
        right_layout = QVBoxLayout(right_content)
        right_layout.setContentsMargins(0, 0, 5, 0)
        right_layout.setSpacing(12)
        right_scroll.setWidget(right_content)
        right_panel_layout.addWidget(right_scroll, 1)

        self.settings_card = QFrame()
        self.settings_card.setObjectName("settingsCard")
        settings_layout = QVBoxLayout(self.settings_card)
        settings_layout.setContentsMargins(18, 16, 18, 18)
        settings_layout.setSpacing(11)
        settings_title = QLabel("下载设置")
        settings_title.setObjectName("sectionTitle")
        settings_hint = QLabel("按需要选择，默认设置适合大多数视频")
        settings_hint.setObjectName("muted")
        settings_layout.addWidget(settings_title)
        settings_layout.addWidget(settings_hint)

        self.media_kind_combo = QComboBox()
        self.media_kind_combo.addItem("视频", "video")
        self.media_kind_combo.addItem("仅音频", "audio")

        self.quality_combo = QComboBox()
        for label, height in (
            ("最佳画质", None),
            ("最高 4K / 2160P", 2160),
            ("最高 1440P", 1440),
            ("最高 1080P", 1080),
            ("最高 720P", 720),
            ("最高 480P", 480),
            ("最高 360P", 360),
        ):
            self.quality_combo.addItem(label, height)

        self.output_format_combo = QComboBox()

        self.subtitle_combo = QComboBox()
        self.subtitle_combo.addItem("不下载字幕", "none")
        self.subtitle_combo.addItem("人工字幕", "manual")
        self.subtitle_combo.addItem("人工 + 自动（可能受限）", "manual_auto")
        self.subtitle_combo.setToolTip(
            "自动字幕由网站单独提供，短时间请求过多时可能被限流；"
            "字幕失败不会中断视频下载。"
        )

        self.language_combo = QComboBox()
        self.language_combo.addItem("中文 + 英文", "zh-Hans,zh-Hant,en")
        self.language_combo.addItem("仅简体中文", "zh-Hans")
        self.language_combo.addItem("仅繁体中文", "zh-Hant")
        self.language_combo.addItem("仅英文", "en")
        self.language_combo.addItem("全部语言（请求较多）", "all,-live_chat")
        self.language_combo.setToolTip(
            "建议只选择需要的语言；“全部语言”会产生更多字幕请求，"
            "更容易触发网站限流。"
        )

        self.cookie_combo = QComboBox()
        if WEBENGINE_AVAILABLE:
            self.cookie_combo.addItem("内置抖音验证（推荐）", "builtin")
        self.cookie_combo.addItem("不使用 Cookie", None)
        self.cookie_combo.addItem("Chrome", "chrome")
        self.cookie_combo.addItem("Edge", "edge")
        self.cookie_combo.addItem("Firefox", "firefox")
        self.cookie_combo.setToolTip(
            "内置验证不要求安装 Firefox，并且只向 yt-dlp 提供抖音域名 Cookie。"
            "Chrome、Edge、Firefox 仅作为兼容性备用选项。"
        )
        self.verify_douyin_button = QPushButton("打开验证")
        self.verify_douyin_button.setObjectName("secondaryButton")
        self.verify_douyin_button.setToolTip("在软件内打开抖音网页，刷新登录或验证状态")
        self.clear_douyin_button = QPushButton("清除数据")
        self.clear_douyin_button.setObjectName("dangerButton")
        self.clear_douyin_button.setToolTip(
            "清除 Cookie，并在下次启动时彻底删除内置网页缓存和本地存储"
        )

        self.fragment_spin = QSpinBox()
        self.fragment_spin.setRange(1, 8)
        self.fragment_spin.setValue(4)
        self.fragment_spin.setSuffix(" 个分片")

        self.filename_combo = QComboBox()
        self.filename_combo.addItem("标题 + 视频 ID（推荐）", "title_id")
        self.filename_combo.addItem("仅标题", "title")
        self.filename_combo.addItem("作者 + 标题 + 视频 ID", "uploader_title")
        self.filename_combo.setToolTip("包含视频 ID 可减少同名文件冲突")

        self.rate_limit_combo = QComboBox()
        self.rate_limit_combo.addItem("不限速", None)
        for rate in (1, 2, 5, 10, 20):
            self.rate_limit_combo.addItem(f"{rate} MB/s", rate)

        self.playlist_checkbox = QCheckBox("下载整个播放列表")
        self.playlist_start_spin = QSpinBox()
        self.playlist_start_spin.setRange(1, 9999)
        self.playlist_start_spin.setValue(1)
        self.playlist_start_spin.setPrefix("从 ")
        self.playlist_start_spin.setSuffix(" 开始")
        self.playlist_start_spin.setMinimumHeight(36)
        self.playlist_end_spin = QSpinBox()
        self.playlist_end_spin.setRange(0, 9999)
        self.playlist_end_spin.setSpecialValueText("至末尾")
        self.playlist_end_spin.setPrefix("到 ")
        self.playlist_end_spin.setMinimumHeight(36)
        self.playlist_range_widget = QWidget()
        playlist_range_layout = QHBoxLayout(self.playlist_range_widget)
        playlist_range_layout.setContentsMargins(0, 0, 0, 0)
        playlist_range_layout.setSpacing(7)
        playlist_range_layout.addWidget(self.playlist_start_spin, 1)
        playlist_range_layout.addWidget(self.playlist_end_spin, 1)

        self.embed_media_info_checkbox = QCheckBox("嵌入封面与媒体信息")
        self.embed_media_info_checkbox.setToolTip(
            "将封面、标题、作者等信息写入下载文件；处理时间会略微增加"
        )
        self.prevent_duplicates_checkbox = QCheckBox("跳过已下载内容")
        self.prevent_duplicates_checkbox.setChecked(True)
        self.prevent_duplicates_checkbox.setToolTip(
            "在保存目录记录已成功下载的视频 ID，避免以后重复下载"
        )

        option_grid = QGridLayout()
        option_grid.setContentsMargins(0, 4, 0, 0)
        option_grid.setHorizontalSpacing(12)
        option_grid.setVerticalSpacing(10)
        option_grid.addWidget(self._create_field("下载类型", self.media_kind_combo), 0, 0)
        option_grid.addWidget(self._create_field("输出格式", self.output_format_combo), 0, 1)
        option_grid.addWidget(self._create_field("最高画质", self.quality_combo), 1, 0)
        option_grid.addWidget(self._create_field("字幕", self.subtitle_combo), 1, 1)
        option_grid.addWidget(self._create_field("字幕语言", self.language_combo), 2, 0, 1, 2)
        option_grid.setColumnStretch(0, 1)
        option_grid.setColumnStretch(1, 1)
        settings_layout.addLayout(option_grid)
        right_layout.addWidget(self.settings_card)

        self.access_card = QFrame()
        self.access_card.setObjectName("accessCard")
        access_layout = QVBoxLayout(self.access_card)
        access_layout.setContentsMargins(18, 16, 18, 16)
        access_layout.setSpacing(9)
        access_header = QHBoxLayout()
        access_title = QLabel("网站访问")
        access_title.setObjectName("sectionTitle")
        access_badge = QLabel("隐私保护")
        access_badge.setObjectName("privacyBadge")
        access_header.addWidget(access_title)
        access_header.addStretch(1)
        access_header.addWidget(access_badge)
        access_layout.addLayout(access_header)
        access_hint = QLabel("遇到抖音验证或登录内容时使用；普通视频可选择“不使用 Cookie”")
        access_hint.setObjectName("muted")
        access_hint.setWordWrap(True)
        access_layout.addWidget(access_hint)
        cookie_label = QLabel("Cookie 来源")
        cookie_label.setObjectName("fieldLabel")
        access_layout.addWidget(cookie_label)
        self.cookie_combo.setMinimumHeight(38)
        access_layout.addWidget(self.cookie_combo)
        access_actions = QHBoxLayout()
        access_actions.setSpacing(7)
        self.auth_status_label = QLabel("首次使用抖音时会打开内置验证页")
        self.auth_status_label.setObjectName("authStatus")
        self.auth_status_label.setWordWrap(True)
        access_actions.addWidget(self.auth_status_label, 1)
        access_actions.addWidget(self.verify_douyin_button)
        access_actions.addWidget(self.clear_douyin_button)
        access_layout.addLayout(access_actions)
        right_layout.addWidget(self.access_card)

        self.advanced_card = QFrame()
        self.advanced_card.setObjectName("advancedCard")
        advanced_layout = QVBoxLayout(self.advanced_card)
        advanced_layout.setContentsMargins(18, 15, 18, 16)
        advanced_layout.setSpacing(10)
        advanced_title = QLabel("任务选项")
        advanced_title.setObjectName("sectionTitle")
        advanced_layout.addWidget(advanced_title)
        advanced_hint = QLabel("常用高级参数已转换为安全选项，不需要手写命令")
        advanced_hint.setObjectName("muted")
        advanced_hint.setWordWrap(True)
        advanced_layout.addWidget(advanced_hint)
        advanced_grid = QGridLayout()
        advanced_grid.setContentsMargins(0, 0, 0, 0)
        advanced_grid.setHorizontalSpacing(12)
        advanced_grid.setVerticalSpacing(10)
        advanced_grid.addWidget(self._create_field("文件名规则", self.filename_combo), 0, 0, 1, 2)
        advanced_grid.addWidget(self._create_field("分片并发", self.fragment_spin), 1, 0)
        advanced_grid.addWidget(self._create_field("下载限速", self.rate_limit_combo), 1, 1)
        advanced_grid.addWidget(
            self._create_field("播放列表", self.playlist_checkbox), 2, 0, 1, 2
        )
        self.playlist_range_field = self._create_field(
            "列表范围", self.playlist_range_widget
        )
        self.playlist_range_label = self.playlist_range_field.findChild(
            QLabel, "fieldLabel"
        )
        advanced_grid.addWidget(self.playlist_range_field, 3, 0, 1, 2)
        advanced_grid.addWidget(
            self._create_field("文件信息", self.embed_media_info_checkbox), 4, 0
        )
        advanced_grid.addWidget(
            self._create_field("重复任务", self.prevent_duplicates_checkbox), 4, 1
        )
        advanced_grid.setColumnStretch(0, 1)
        advanced_grid.setColumnStretch(1, 1)
        advanced_layout.addLayout(advanced_grid)
        right_layout.addWidget(self.advanced_card)
        right_layout.addStretch(1)

        action_card = QFrame()
        action_card.setObjectName("actionCard")
        self.action_card = action_card
        action_layout = QVBoxLayout()
        action_layout.setContentsMargins(15, 13, 15, 13)
        action_layout.setSpacing(9)
        action_card.setLayout(action_layout)
        destination_header = QHBoxLayout()
        destination_label = QLabel("保存到")
        destination_label.setObjectName("fieldLabel")
        destination_hint = QLabel("下载完成后可直接打开文件夹")
        destination_hint.setObjectName("mutedSmall")
        destination_header.addWidget(destination_label)
        destination_header.addStretch(1)
        destination_header.addWidget(destination_hint)
        action_layout.addLayout(destination_header)
        save_row = QHBoxLayout()
        save_row.setSpacing(8)
        self.output_edit = QLineEdit()
        self.output_edit.setClearButtonEnabled(True)
        self.browse_button = QPushButton("浏览")
        self.browse_button.setObjectName("secondaryButton")
        save_row.addWidget(self.output_edit, 1)
        save_row.addWidget(self.browse_button)
        action_layout.addLayout(save_row)
        queue_action_row = QHBoxLayout()
        queue_action_row.setSpacing(8)
        self.enqueue_button = QPushButton("加入队列")
        self.enqueue_button.setObjectName("secondaryButton")
        self.batch_add_button = QPushButton("批量添加")
        self.batch_add_button.setObjectName("secondaryButton")
        queue_action_row.addWidget(self.enqueue_button, 1)
        queue_action_row.addWidget(self.batch_add_button, 1)
        action_layout.addLayout(queue_action_row)
        self.download_button = QPushButton("立即下载")
        self.download_button.setObjectName("primaryButton")
        self.download_button.setMinimumHeight(46)
        action_layout.addWidget(self.download_button)

        safety_note = QLabel("请仅下载你有权保存的内容；DRM 加密视频不受支持。")
        safety_note.setObjectName("footnote")
        safety_note.setWordWrap(True)
        action_layout.addWidget(safety_note)
        right_panel_layout.addWidget(action_card)

        self.option_cards = (self.settings_card, self.access_card, self.advanced_card)

        splitter.addWidget(left_scroll)
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([700, 440])
        root.addWidget(splitter, 1)

        self.statusBar().showMessage("就绪")

    @staticmethod
    def _create_card(title: str, hint: str = "") -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(9)
        heading = QLabel(title)
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)
        if hint:
            description = QLabel(hint)
            description.setObjectName("muted")
            description.setWordWrap(True)
            layout.addWidget(description)
        return card, layout

    @staticmethod
    def _create_field(title: str, widget: QWidget) -> QFrame:
        field = QFrame()
        field.setObjectName("fieldBox")
        field.setMinimumHeight(66)
        layout = QVBoxLayout(field)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        label = QLabel(title)
        label.setObjectName("fieldLabel")
        widget.setMinimumHeight(36)
        layout.addWidget(label)
        layout.addWidget(widget)
        return field

    def _connect_signals(self) -> None:
        self.paste_button.clicked.connect(self._paste_url)
        self.analyze_button.clicked.connect(self._analyze)
        self.download_button.clicked.connect(self._download)
        self.enqueue_button.clicked.connect(self._enqueue_current)
        self.batch_add_button.clicked.connect(self._show_batch_add_dialog)
        self.queue_button.clicked.connect(self._show_queue_dialog)
        self.history_button.clicked.connect(self._show_history_dialog)
        self.settings_button.clicked.connect(self._show_settings_dialog)
        self.cancel_button.clicked.connect(self.runner.cancel)
        self.browse_button.clicked.connect(self._choose_output_dir)
        self.open_folder_button.clicked.connect(self._open_output_dir)
        self.media_kind_combo.currentIndexChanged.connect(self._media_kind_changed)
        self.cookie_combo.currentIndexChanged.connect(self._cookie_source_changed)
        self.playlist_checkbox.toggled.connect(self._playlist_mode_changed)
        self.playlist_start_spin.valueChanged.connect(self._playlist_start_changed)
        self.verify_douyin_button.clicked.connect(self._open_douyin_auth)
        self.clear_douyin_button.clicked.connect(self._clear_douyin_login)
        self.url_edit.returnPressed.connect(self._analyze)
        self.auto_update_action.toggled.connect(self._auto_update_toggled)
        self.check_update_action.triggered.connect(
            lambda: self._check_ytdlp_update(manual=True)
        )
        self.auto_update_app_action.toggled.connect(self._auto_app_update_toggled)
        self.check_app_update_action.triggered.connect(
            lambda: self._check_app_update(manual=True)
        )

        self.runner.busy_changed.connect(self._set_busy)
        self.runner.log_line.connect(self._append_log)
        self.runner.analysis_succeeded.connect(self._analysis_succeeded)
        self.runner.analysis_failed.connect(self._analysis_failed)
        self.runner.progress_changed.connect(self._progress_changed)
        self.runner.postprocessing.connect(self._postprocessing)
        self.runner.output_file.connect(self._output_file)
        self.runner.download_warning.connect(self._handle_download_warning)
        self.runner.download_skipped.connect(self._download_skipped)
        self.runner.download_succeeded.connect(self._download_succeeded)
        self.runner.download_failed.connect(self._download_failed)
        self.runner.cancelled.connect(self._cancelled)
        self.ytdlp_updater.started.connect(self._update_started)
        self.ytdlp_updater.finished.connect(self._update_finished)
        self.app_updater.check_started.connect(self._app_update_started)
        self.app_updater.check_finished.connect(self._app_update_finished)
        self.app_updater.download_started.connect(self._app_download_started)
        self.app_updater.download_progress.connect(self._app_download_progress)
        self.app_updater.download_finished.connect(self._app_download_finished)
        self.download_queue.changed.connect(self._update_queue_badge)
        self._update_queue_badge()

    def _install_shortcuts(self) -> None:
        shortcuts = (
            ("Ctrl+L", self.url_edit.setFocus),
            ("Ctrl+Shift+B", self._focus_cookie_combo),
            ("Ctrl+Return", self._analyze),
            ("Ctrl+Shift+Return", self._download),
        )
        self._shortcuts: list[QShortcut] = []
        for key, callback in shortcuts:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(callback)
            self._shortcuts.append(shortcut)

    def _restore_settings(self) -> None:
        downloads = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        default_output = str(Path(downloads or str(Path.home() / "Downloads")) / "视频下载")
        if not self.settings.contains("output_dir"):
            legacy_settings = QSettings("LocalVideoTools", "简易视频下载器")
            if legacy_settings.contains("output_dir"):
                self.settings.setValue("output_dir", legacy_settings.value("output_dir"))
            if legacy_settings.contains("fragments"):
                self.settings.setValue("fragments", legacy_settings.value("fragments"))
        output_dir = self.settings.value("output_dir", default_output, type=str)
        self.output_edit.setText(output_dir)
        self.output_edit.setCursorPosition(0)
        self.output_edit.setToolTip(output_dir)
        self.fragment_spin.setValue(self.settings.value("fragments", 4, type=int))
        self._restore_combo_value(
            self.filename_combo,
            self.settings.value("filename_rule", "title_id", type=str),
        )
        rate_limit = self.settings.value("rate_limit_mbps", 0, type=int) or None
        self._restore_combo_value(self.rate_limit_combo, rate_limit)
        self.embed_media_info_checkbox.setChecked(
            self.settings.value("embed_media_info", False, type=bool)
        )
        self.prevent_duplicates_checkbox.setChecked(
            self.settings.value("prevent_duplicates", True, type=bool)
        )
        self._automatic_retries = max(
            0,
            min(3, self.settings.value("automatic_retries", 2, type=int)),
        )
        self._configure_playlist_range(None)
        self.auto_update_action.blockSignals(True)
        self.auto_update_action.setChecked(
            self.settings.value("auto_update_ytdlp", True, type=bool)
        )
        self.auto_update_action.blockSignals(False)
        self.auto_update_app_action.blockSignals(True)
        self.auto_update_app_action.setChecked(
            self.settings.value("auto_update_app", True, type=bool)
        )
        self.auto_update_app_action.blockSignals(False)

    def _save_settings(self) -> None:
        self.settings.setValue("output_dir", self.output_edit.text().strip())
        self.settings.setValue("fragments", self.fragment_spin.value())
        self.settings.setValue("filename_rule", self.filename_combo.currentData())
        self.settings.setValue(
            "rate_limit_mbps", self.rate_limit_combo.currentData() or 0
        )
        self.settings.setValue(
            "embed_media_info", self.embed_media_info_checkbox.isChecked()
        )
        self.settings.setValue(
            "prevent_duplicates", self.prevent_duplicates_checkbox.isChecked()
        )
        self.settings.setValue("auto_update_ytdlp", self.auto_update_action.isChecked())
        self.settings.setValue(
            "auto_update_app", self.auto_update_app_action.isChecked()
        )
        self.settings.setValue("automatic_retries", self._automatic_retries)

    @staticmethod
    def _restore_combo_value(combo: QComboBox, value: object) -> None:
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _refresh_dependency_text(self) -> None:
        yt_detail = self.toolchain.yt_dlp.source if self.toolchain.yt_dlp else "未找到"
        self._set_badge_state(
            self.ytdlp_badge,
            "yt-dlp",
            "ready" if self.toolchain.yt_dlp else "error",
            f"来源：{yt_detail}",
        )
        self._set_badge_state(
            self.ffmpeg_badge,
            "FFmpeg",
            "ready" if self.toolchain.media_tools_ready else "error",
            "FFmpeg 与 ffprobe 已就绪"
            if self.toolchain.media_tools_ready
            else "需要 FFmpeg 与 ffprobe 位于同一目录",
        )
        self._set_badge_state(
            self.deno_badge,
            "Deno",
            "ready" if self.toolchain.deno else "warning",
            "YouTube JavaScript 运行时已就绪"
            if self.toolchain.deno
            else "普通网站可用；YouTube 完整支持需要 Deno",
        )

        if self.toolchain.ready and self.toolchain.media_tools_ready and self.toolchain.deno:
            summary = "下载环境已就绪"
        elif self.toolchain.ready and self.toolchain.media_tools_ready:
            summary = "基础环境已就绪"
        else:
            summary = "部分依赖需要处理"
        self.dependency_label.setText(summary)
        enabled = self.toolchain.ready
        self.analyze_button.setEnabled(enabled)
        self.download_button.setEnabled(enabled)
        if not enabled:
            self.statusBar().showMessage("未找到 yt-dlp，请先安装 requirements.txt")

    @staticmethod
    def _set_badge_state(
        badge: QLabel,
        text: str,
        state: str,
        tooltip: str = "",
    ) -> None:
        badge.setText(text)
        badge.setProperty("state", state)
        badge.setToolTip(tooltip)
        badge.style().unpolish(badge)
        badge.style().polish(badge)
        badge.update()

    def _set_media_state(self, text: str, state: str = "") -> None:
        self.media_state_badge.setText(text)
        self.media_state_badge.setProperty("state", state)
        self.media_state_badge.style().unpolish(self.media_state_badge)
        self.media_state_badge.style().polish(self.media_state_badge)
        self.media_state_badge.update()

    def _paste_url(self) -> None:
        text = QApplication.clipboard().text().strip()
        if text:
            self.url_edit.setText(text)

    def _choose_output_dir(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "选择保存目录",
            self.output_edit.text().strip() or str(Path.home()),
        )
        if selected:
            output_dir = str(Path(selected).resolve())
            self.output_edit.setText(output_dir)
            self.output_edit.setCursorPosition(0)
            self.output_edit.setToolTip(output_dir)
            self._save_settings()

    def _selected_cookie(self) -> str | None:
        value = self.cookie_combo.currentData()
        return str(value) if value in {"chrome", "edge", "firefox"} else None

    def _selected_cookie_source(self) -> str | None:
        value = self.cookie_combo.currentData()
        return str(value) if value else None

    def _prepare_cookie_source(
        self,
        url: str,
        source_override: object = _USE_SELECTED_COOKIE,
    ) -> tuple[str | None, Path | None]:
        self._cleanup_active_cookie_file()
        source = (
            self._selected_cookie_source()
            if source_override is _USE_SELECTED_COOKIE
            else source_override
        )
        if source not in {None, "builtin", "chrome", "edge", "firefox"}:
            raise OptionValidationError("队列任务的 Cookie 来源无效。")
        if source != "builtin":
            return str(source) if source else None, None
        if not is_douyin_url(url):
            return None, None

        session = self._ensure_douyin_session()
        cookie_file = session.create_cookie_file()
        if cookie_file is None:
            if not self._open_douyin_auth():
                raise OptionValidationError(
                    "尚未完成抖音网页验证，已取消本次任务。"
                )
            cookie_file = session.create_cookie_file()
        if cookie_file is None:
            raise OptionValidationError(
                "没有读取到可用的抖音 Cookie。请在内置页面完成登录或安全验证后"
                "返回下载器；视频无需在验证页中成功播放。"
            )
        self._active_cookie_file = cookie_file
        return None, cookie_file

    def _analyze(self) -> None:
        try:
            clean_url = AnalysisRequest(url=self.url_edit.text()).validated().url
            cookie_browser, cookie_file = self._prepare_cookie_source(clean_url)
            request = AnalysisRequest(
                url=clean_url,
                cookie_browser=cookie_browser,
                cookie_file=cookie_file,
                playlist=self.playlist_checkbox.isChecked(),
            ).validated()
            self._operation = "analysis"
            self.log_output.clear()
            self.media_title.setText("正在分析视频……")
            self.media_meta.setText("yt-dlp 正在读取页面信息")
            self._set_media_state("分析中", "ready")
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setFormat("正在分析……")
            self.task_status.setText("正在分析")
            self.runner.analyze(request)
        except (OptionValidationError, RuntimeError) as exc:
            self._cleanup_active_cookie_file()
            self._show_warning(str(exc))

    def _download(self) -> None:
        try:
            clean_url = AnalysisRequest(url=self.url_edit.text()).validated().url
            base_options = self._collect_download_options(clean_url)
            cookie_browser, cookie_file = self._prepare_cookie_source(clean_url)
            options = replace(
                base_options,
                cookie_browser=cookie_browser,
                cookie_file=cookie_file,
            ).validated()
            self._start_download(
                options,
                title=self._title_for_url(clean_url),
                queue_task_id=None,
            )
        except (OSError, OptionValidationError, RuntimeError) as exc:
            self._cleanup_active_cookie_file()
            self._show_warning(str(exc))

    def _collect_download_options(self, url: str) -> DownloadOptions:
        return DownloadOptions(
            url=url,
            output_dir=self._current_output_dir(create=True),
            media_kind=str(self.media_kind_combo.currentData()),
            quality_height=self.quality_combo.currentData(),
            output_format=str(self.output_format_combo.currentData()),
            subtitle_mode=str(self.subtitle_combo.currentData()),
            subtitle_languages=str(self.language_combo.currentData()),
            playlist=self.playlist_checkbox.isChecked(),
            concurrent_fragments=self.fragment_spin.value(),
            filename_rule=str(self.filename_combo.currentData()),
            embed_thumbnail=self.embed_media_info_checkbox.isChecked(),
            embed_metadata=self.embed_media_info_checkbox.isChecked(),
            rate_limit_mbps=self.rate_limit_combo.currentData(),
            prevent_duplicates=self.prevent_duplicates_checkbox.isChecked(),
            playlist_start=self.playlist_start_spin.value(),
            playlist_end=(
                self.playlist_end_spin.value()
                if self.playlist_end_spin.value() > 0
                else None
            ),
        ).validated()

    def _start_download(
        self,
        options: DownloadOptions,
        *,
        title: str,
        queue_task_id: str | None,
    ) -> None:
        if not self.toolchain.media_tools_ready:
            raise OptionValidationError(
                "未找到位于同一目录的 FFmpeg 和 ffprobe，暂时无法可靠地合并或转换音视频。"
            )
        self._save_settings()
        self._operation = "download"
        self._active_output_dir = options.output_dir
        self._active_download_options = options
        self._active_download_title = title.strip() or options.url
        self._active_queue_task_id = queue_task_id
        self._download_warning = None
        self._last_output_files.clear()
        self.log_output.clear()
        self._append_log(f"保存目录：{options.output_dir}")
        if queue_task_id:
            self._append_log(f"队列任务：{self._active_download_title}")
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFormat("正在启动……")
        self.task_status.setText(f"正在启动下载　|　保存到：{options.output_dir}")
        self.runner.download(options)

    def _enqueue_current(self) -> None:
        try:
            clean_url = AnalysisRequest(url=self.url_edit.text()).validated().url
            options = self._collect_download_options(clean_url)
            self.download_queue.add(
                options,
                cookie_source=self._selected_cookie_source(),
                title=self._title_for_url(clean_url),
            )
        except (OSError, OptionValidationError) as exc:
            self._show_warning(str(exc))
            return
        self.task_status.setText("任务已加入队列")
        self._start_next_queue()

    def _show_batch_add_dialog(self) -> None:
        dialog = BatchAddDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        added = 0
        errors: list[str] = []
        for raw_url in dialog.urls():
            try:
                clean_url = AnalysisRequest(url=raw_url).validated().url
                options = self._collect_download_options(clean_url)
                self.download_queue.add(
                    options,
                    cookie_source=self._selected_cookie_source(),
                    title=clean_url,
                )
                added += 1
            except (OSError, OptionValidationError) as exc:
                errors.append(f"{raw_url}：{exc}")
        if errors:
            preview = "\n".join(errors[:5])
            if len(errors) > 5:
                preview += f"\n另有 {len(errors) - 5} 个无效链接"
            self._show_warning(f"部分链接未加入队列：\n{preview}")
        if added:
            self.task_status.setText(f"已加入 {added} 个队列任务")
            self._start_next_queue()

    def _show_queue_dialog(self) -> None:
        dialog = QueueDialog(self.download_queue, self)
        dialog.batch_requested.connect(self._show_batch_add_dialog)
        dialog.start_requested.connect(self._start_next_queue)
        dialog.cancel_requested.connect(self._cancel_queue_task)
        dialog.exec()

    def _show_history_dialog(self) -> None:
        dialog = HistoryDialog(self.history_store, self)
        dialog.redownload_requested.connect(self._load_history_url)
        dialog.exec()

    def _show_settings_dialog(self) -> None:
        dialog = SettingsDialog(
            output_dir=self.output_edit.text().strip(),
            fragments=self.fragment_spin.value(),
            automatic_retries=self._automatic_retries,
            filename_rule=str(self.filename_combo.currentData()),
            rate_limit_mbps=self.rate_limit_combo.currentData(),
            embed_media_info=self.embed_media_info_checkbox.isChecked(),
            prevent_duplicates=self.prevent_duplicates_checkbox.isChecked(),
            auto_update_ytdlp=self.auto_update_action.isChecked(),
            auto_update_app=self.auto_update_app_action.isChecked(),
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        output_dir = str(values["output_dir"] or "").strip()
        if not output_dir:
            self._show_warning("默认保存目录不能为空。")
            return
        self.output_edit.setText(output_dir)
        self.output_edit.setToolTip(output_dir)
        self.fragment_spin.setValue(int(values["fragments"]))
        self._automatic_retries = int(values["automatic_retries"])
        self._restore_combo_value(self.filename_combo, values["filename_rule"])
        self._restore_combo_value(self.rate_limit_combo, values["rate_limit_mbps"])
        self.embed_media_info_checkbox.setChecked(bool(values["embed_media_info"]))
        self.prevent_duplicates_checkbox.setChecked(bool(values["prevent_duplicates"]))
        self.auto_update_action.setChecked(bool(values["auto_update_ytdlp"]))
        self.auto_update_app_action.setChecked(bool(values["auto_update_app"]))
        self._save_settings()
        self.statusBar().showMessage("设置已保存", 3000)

    def _load_history_url(self, url: str) -> None:
        self.url_edit.setText(url)
        self.url_edit.setFocus()
        self.task_status.setText("历史链接已填入；确认设置后可分析或重新下载")

    def _cancel_queue_task(self, task_id: str) -> None:
        if self._active_queue_task_id == task_id and self.runner.busy:
            self.runner.cancel()
        else:
            self.download_queue.mark_cancelled(task_id)

    def _start_next_queue(self) -> None:
        if (
            self.runner.busy
            or self._active_queue_task_id
            or self._app_update_download_active
        ):
            return
        task = self.download_queue.next_pending()
        if not task:
            return
        try:
            cookie_browser, cookie_file = self._prepare_cookie_source(
                task.options.url,
                task.cookie_source,
            )
            options = replace(
                task.options,
                cookie_browser=cookie_browser,
                cookie_file=cookie_file,
            ).validated()
            if not self.download_queue.mark_running(task.id):
                self._cleanup_active_cookie_file()
                return
            self._start_download(options, title=task.title, queue_task_id=task.id)
        except (OSError, OptionValidationError, RuntimeError) as exc:
            message = str(exc)
            self.download_queue.mark_failed(task.id, message)
            self._record_history(
                task.options,
                title=task.title,
                status="failed",
                error=message,
            )
            self._cleanup_active_cookie_file()
            self.task_status.setText("队列任务无法启动，已继续下一个任务")
            QTimer.singleShot(0, self._start_next_queue)

    def _update_queue_badge(self) -> None:
        pending = self.download_queue.pending_count
        self.queue_button.setText(f"队列 {pending}" if pending else "队列")
        self.queue_button.setToolTip(
            f"还有 {pending} 个任务未结束" if pending else "查看批量下载任务"
        )

    def _title_for_url(self, url: str) -> str:
        if url == self._analyzed_url:
            title = self.media_title.text().strip()
            if title and title not in {"正在分析视频……", "还没有读取视频信息"}:
                return title
        return url

    def _record_history(
        self,
        options: DownloadOptions,
        *,
        title: str,
        status: str,
        output_files: tuple[str, ...] = (),
        error: str = "",
    ) -> None:
        try:
            self.history_store.add(
                url=options.url,
                title=title,
                status=status,
                output_dir=options.output_dir,
                output_files=output_files,
                media_kind=options.media_kind,
                output_format=options.output_format,
                error=error,
            )
        except (OSError, ValueError):
            self._append_log("提示：下载历史写入失败，但不影响已完成的任务。")

    def _release_queue_retry(self, task_id: str) -> None:
        self.download_queue.release_retry(task_id)
        self._start_next_queue()

    def _set_busy(self, busy: bool) -> None:
        enabled = not busy and self.toolchain.ready
        self.analyze_button.setEnabled(enabled)
        self.download_button.setEnabled(enabled)
        self.cancel_button.setEnabled(busy)
        self.paste_button.setEnabled(not busy)
        self.browse_button.setEnabled(not busy)
        self.url_edit.setEnabled(not busy)
        self.output_edit.setEnabled(not busy)
        for card in self.option_cards:
            card.setEnabled(not busy)
        self.statusBar().showMessage("任务运行中" if busy else "就绪")
        if not busy:
            self._operation = None
            self._cleanup_active_cookie_file()
            if self._pending_toolchain_refresh:
                self._apply_updated_toolchain()
            QTimer.singleShot(0, self._start_next_queue)

    def _analysis_succeeded(self, info: MediaInfo) -> None:
        try:
            self._analyzed_url = AnalysisRequest(url=self.url_edit.text()).validated().url
        except OptionValidationError:
            self._analyzed_url = self.url_edit.text().strip()
        self._mark_builtin_douyin_verified(self._analyzed_url)
        self._analyzed_playlist_count = (
            info.playlist_count if info.is_playlist else None
        )
        self._configure_playlist_range(self._analyzed_playlist_count)
        self._playlist_mode_changed()
        self.media_title.setText(info.title)
        self._set_media_state("已识别", "success")
        duration = self._format_duration(info.duration)
        heights = "、".join(f"{height}P" for height in info.available_heights[:8])
        meta = [f"作者：{info.uploader}", f"时长：{duration}", f"来源：{info.extractor}"]
        if heights:
            meta.append(f"可用清晰度：{heights}")
        if info.is_playlist and info.playlist_count:
            meta.append(f"播放列表：共 {info.playlist_count} 个视频")
        self.media_meta.setText("　|　".join(meta))
        if self.playlist_checkbox.isChecked() and info.playlist_count:
            self.task_status.setText(
                f"已读取播放列表，共 {info.playlist_count} 个视频；默认下载第 1 个到最后一个"
            )
        else:
            self.task_status.setText("分析完成，可以开始下载")
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("分析完成")

    def _analysis_failed(self, message: str) -> None:
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        if needs_fresh_browser_cookies(message):
            self.progress_bar.setFormat("需要浏览器 Cookie")
            self.media_title.setText("抖音需要浏览器 Cookie")
            self._set_media_state("需要 Cookie", "error")
            if self._selected_cookie_source() == "builtin":
                self.media_meta.setText(
                    "当前会话未被 yt-dlp 接受；内置页面无需确认视频能够播放"
                )
            else:
                self.media_meta.setText(
                    "请先在浏览器打开视频并完成验证，再选择同一浏览器重试"
                )
            self.task_status.setText("请选择浏览器 Cookie 后重新分析")
            self._handle_fresh_cookie_error(self._analyze)
            return
        if browser_cookie_read_failed(message):
            self.progress_bar.setFormat("Cookie 读取失败")
            self.media_title.setText("无法读取浏览器 Cookie")
            self._set_media_state("Cookie 读取失败", "error")
            self.media_meta.setText("请完全退出所选浏览器后再试，或换另一个浏览器")
            self.task_status.setText("浏览器 Cookie 读取失败")
            self._handle_cookie_read_error(message)
            return
        self.media_title.setText("分析失败")
        self.progress_bar.setFormat("分析失败")
        self._set_media_state("分析失败", "error")
        self.media_meta.setText("请检查地址、网络或登录状态")
        self.task_status.setText("分析失败")
        self._show_error(message)

    def _progress_changed(self, update: ProgressUpdate) -> None:
        percent = update.percent
        if self._active_queue_task_id:
            self.download_queue.update_progress(self._active_queue_task_id, percent)
        if percent is None:
            self.progress_bar.setRange(0, 0)
            progress_text = "下载中"
        else:
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(round(percent * 10))
            self.progress_bar.setFormat(f"{percent:.1f}%")
            progress_text = f"{percent:.1f}%"

        details = [progress_text]
        if update.speed:
            details.append(self._format_bytes(update.speed) + "/s")
        if update.eta is not None:
            details.append("剩余 " + self._format_duration(update.eta))
        if update.fragment_index and update.fragment_count:
            details.append(f"分片 {update.fragment_index}/{update.fragment_count}")
        self.task_status.setText("　|　".join(details))

    def _postprocessing(self) -> None:
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFormat("正在合并/转换……")
        self.task_status.setText("下载完成，正在进行音视频合并或格式转换")

    def _output_file(self, path: str) -> None:
        output = self._normalize_output_path(path)
        if output not in self._last_output_files:
            self._last_output_files.append(output)
        self._append_log(f"输出文件：{output}")

    def _download_succeeded(self, paths: tuple[str, ...]) -> None:
        for path in paths:
            item = self._normalize_output_path(path)
            if item not in self._last_output_files:
                self._last_output_files.append(item)
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(1000)
        self.progress_bar.setFormat("下载完成")
        count = len(self._last_output_files)
        destination = self._active_output_dir
        if self._download_warning:
            summary = "视频下载完成，但字幕未能下载"
        else:
            summary = f"下载完成{f'，共 {count} 个文件' if count else ''}"
        if destination:
            summary += f"　|　保存到：{destination}"
        self.task_status.setText(summary)
        output_files = tuple(str(path) for path in self._last_output_files)
        options = self._active_download_options
        title = self._active_download_title
        if options:
            self._mark_builtin_douyin_verified(options.url)
        if self._active_queue_task_id:
            self.download_queue.mark_success(self._active_queue_task_id, output_files)
        if options:
            self._record_history(
                options,
                title=title,
                status="success",
                output_files=output_files,
            )
        self._active_queue_task_id = None
        self._active_download_options = None
        self._active_download_title = ""

    def _handle_download_warning(self, message: str) -> None:
        self._download_warning = message
        self._append_log(f"提示：{message}")

    def _download_skipped(self, message: str) -> None:
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(1000)
        self.progress_bar.setFormat("已跳过")
        self.task_status.setText(message)
        self._append_log(f"提示：{message}")
        options = self._active_download_options
        title = self._active_download_title
        if options:
            self._mark_builtin_douyin_verified(options.url)
        if self._active_queue_task_id:
            self.download_queue.mark_success(self._active_queue_task_id, ())
        if options:
            self._record_history(options, title=title, status="success")
        self._active_queue_task_id = None
        self._active_download_options = None
        self._active_download_title = ""

    def _download_failed(self, message: str) -> None:
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        if self._active_queue_task_id and self._active_download_options:
            task_id = self._active_queue_task_id
            options = self._active_download_options
            task = self.download_queue.get(task_id)
            title = self._active_download_title
            if (
                task
                and is_transient_download_error(message)
                and task.attempts <= self._automatic_retries
            ):
                delay_seconds = min(30, 2 ** task.attempts)
                self.download_queue.mark_waiting_retry(task_id, message)
                self.progress_bar.setFormat("等待自动重试")
                self.task_status.setText(
                    f"网络异常，{delay_seconds} 秒后自动重试（第 {task.attempts} 次失败）"
                )
                QTimer.singleShot(
                    delay_seconds * 1000,
                    lambda current_id=task_id: self._release_queue_retry(current_id),
                )
            else:
                self.download_queue.mark_failed(task_id, message)
                self._record_history(
                    options,
                    title=title,
                    status="failed",
                    error=message,
                )
                self.progress_bar.setFormat("下载失败")
                self.task_status.setText("队列任务下载失败，已继续后续任务")
                self._append_log(f"队列任务失败：{message}")
            self._active_queue_task_id = None
            self._active_download_options = None
            self._active_download_title = ""
            return
        if needs_fresh_browser_cookies(message):
            self.progress_bar.setFormat("需要浏览器 Cookie")
            self.task_status.setText("请选择浏览器 Cookie 后重新下载")
            self._handle_fresh_cookie_error(self._download)
            return
        if browser_cookie_read_failed(message):
            self.progress_bar.setFormat("Cookie 读取失败")
            self.task_status.setText("请完全退出所选浏览器后重试")
            self._handle_cookie_read_error(message)
            return
        self.progress_bar.setFormat("下载失败")
        self.task_status.setText("下载失败")
        if self._active_download_options:
            self._record_history(
                self._active_download_options,
                title=self._active_download_title,
                status="failed",
                error=message,
            )
        self._active_download_options = None
        self._active_download_title = ""
        self._show_error(message)

    def _cancelled(self) -> None:
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("已取消")
        self.task_status.setText("任务已取消；未完成的 .part 文件会保留以便续传")
        if self._active_queue_task_id:
            self.download_queue.mark_cancelled(self._active_queue_task_id)
        if self._active_download_options:
            self._record_history(
                self._active_download_options,
                title=self._active_download_title,
                status="cancelled",
            )
        self._active_queue_task_id = None
        self._active_download_options = None
        self._active_download_title = ""

    def _media_kind_changed(self, _index: int | None = None) -> None:
        kind = self.media_kind_combo.currentData()
        current = self.output_format_combo.currentData()
        self.output_format_combo.clear()
        if kind == "audio":
            choices = (("MP3", "mp3"), ("M4A", "m4a"), ("Opus", "opus"))
            self.quality_combo.setEnabled(False)
        else:
            choices = (
                ("MP4（推荐）", "mp4"),
                ("自动（可能为 WebM）", "auto"),
                ("MKV", "mkv"),
                ("WebM（仅兼容编码）", "webm"),
            )
            self.quality_combo.setEnabled(True)
        for label, value in choices:
            self.output_format_combo.addItem(label, value)
        if current:
            index = self.output_format_combo.findData(current)
            if index >= 0:
                self.output_format_combo.setCurrentIndex(index)

    def _playlist_mode_changed(self, checked: bool | None = None) -> None:
        enabled = self.playlist_checkbox.isChecked() if checked is None else checked
        self.playlist_range_widget.setEnabled(enabled)
        if not enabled:
            self.playlist_range_widget.setToolTip(
                "勾选“下载整个播放列表”后可设置范围"
            )
            return

        if self._analyzed_playlist_count:
            self.playlist_range_widget.setToolTip(
                f"当前播放列表共 {self._analyzed_playlist_count} 个视频"
            )
            return

        self.playlist_range_widget.setToolTip("正在分析播放列表并读取实际视频数量")
        if checked is not True or self.runner.busy or not self.toolchain.ready:
            return
        try:
            current_url = AnalysisRequest(url=self.url_edit.text()).validated().url
        except OptionValidationError:
            return
        if current_url == self._analyzed_url and self._analyzed_playlist_count:
            return
        self.task_status.setText("正在读取播放列表数量……")
        QTimer.singleShot(0, self._analyze)

    def _configure_playlist_range(self, playlist_count: int | None) -> None:
        self.playlist_start_spin.blockSignals(True)
        self.playlist_end_spin.blockSignals(True)
        try:
            if playlist_count:
                count = max(1, min(9999, playlist_count))
                if self.playlist_range_label:
                    self.playlist_range_label.setText(f"列表范围 · 共 {playlist_count} 个")
                self.playlist_start_spin.setRange(1, count)
                self.playlist_start_spin.setValue(1)
                self.playlist_end_spin.setSpecialValueText("")
                self.playlist_end_spin.setPrefix("到 ")
                self.playlist_end_spin.setRange(1, count)
                self.playlist_end_spin.setValue(count)
                self.playlist_range_widget.setToolTip(
                    f"当前播放列表共 {playlist_count} 个视频"
                )
            else:
                if self.playlist_range_label:
                    self.playlist_range_label.setText("列表范围")
                self.playlist_start_spin.setRange(1, 9999)
                self.playlist_start_spin.setValue(1)
                self.playlist_end_spin.setRange(0, 9999)
                self.playlist_end_spin.setPrefix("到 ")
                self.playlist_end_spin.setSpecialValueText("至末尾")
                self.playlist_end_spin.setValue(0)
        finally:
            self.playlist_start_spin.blockSignals(False)
            self.playlist_end_spin.blockSignals(False)

    def _playlist_start_changed(self, start: int) -> None:
        if not self._analyzed_playlist_count:
            return
        maximum = min(9999, self._analyzed_playlist_count)
        self.playlist_end_spin.setRange(start, maximum)
        if self.playlist_end_spin.value() < start:
            self.playlist_end_spin.setValue(start)

    def _cookie_source_changed(self, _index: int | None = None) -> None:
        source = self._selected_cookie_source()
        builtin_selected = source == "builtin"
        self.verify_douyin_button.setEnabled(builtin_selected)
        self.clear_douyin_button.setEnabled(builtin_selected)
        if builtin_selected and self._douyin_session:
            self._update_douyin_cookie_status(self._douyin_session.cookie_count)
        elif builtin_selected:
            self._set_douyin_auth_state(self._douyin_auth_state, 0)
        elif source:
            self._set_auth_status(
                f"将从 {self.cookie_combo.currentText()} 读取 Cookie，请先正常退出浏览器",
                "warning",
            )
        else:
            self._set_auth_status("当前任务不会读取任何浏览器 Cookie", "neutral")

    def _ensure_douyin_session(self) -> DouyinSession:
        if self._douyin_session is None:
            self._douyin_session = DouyinSession(self)
            self._douyin_session.cookie_count_changed.connect(
                self._update_douyin_cookie_status
            )
        return self._douyin_session

    def _open_douyin_auth(self) -> bool:
        try:
            session = self._ensure_douyin_session()
            accepted = session.open_verification(self, self.url_edit.text().strip())
        except RuntimeError as exc:
            self._show_warning(str(exc))
            return False
        if accepted:
            state = "session_ready" if session.cookie_count else "unverified"
            self._set_douyin_auth_state(state, session.cookie_count)
        return accepted

    def _clear_douyin_login(self) -> None:
        answer = QMessageBox.question(
            self,
            "清除抖音登录数据",
            "这会立即清除抖音 Cookie，并在下次启动软件时彻底删除内置网页的"
            "缓存、本地存储和登录数据。清除后需要重新验证或登录，是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._ensure_douyin_session().clear_login_data()
        except RuntimeError as exc:
            self._show_warning(str(exc))
            return
        self._set_douyin_auth_state("unverified", 0)
        self._set_auth_status("Cookie 已清除 · 重启软件后完成全部网站数据清理", "warning")
        self._append_log(
            "已清除内置验证页 Cookie；缓存、本地存储等数据将在下次启动前彻底删除。"
        )
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Information)
        dialog.setWindowTitle("清理已安排")
        dialog.setText("Cookie 已立即清除")
        dialog.setInformativeText(
            "重启后会在打开内置网页前彻底删除缓存、本地存储和其他登录数据。"
        )
        restart_button = dialog.addButton(
            "立即重启并验证",
            QMessageBox.ButtonRole.AcceptRole,
        )
        later_button = dialog.addButton("稍后重启", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(restart_button)
        dialog.setEscapeButton(later_button)
        dialog.exec()
        if dialog.clickedButton() is restart_button:
            self._restart_for_douyin_verification()

    def _update_douyin_cookie_status(self, count: int) -> None:
        if count <= 0:
            self._set_douyin_auth_state("unverified", 0)
        elif self._douyin_auth_state in {"verified", "expired"}:
            self._set_douyin_auth_state(self._douyin_auth_state, count)
        else:
            self._set_douyin_auth_state("session_ready", count)

    def _set_douyin_auth_state(self, state: str, count: int | None = None) -> None:
        if state not in {"unverified", "session_ready", "verified", "expired"}:
            raise ValueError(f"未知的抖音验证状态：{state}")
        self._douyin_auth_state = state
        index = self.cookie_combo.findData("builtin")
        if index < 0:
            return
        cookie_count = max(0, int(count or 0))
        presentation = {
            "unverified": (
                "内置抖音验证（推荐）",
                "首次分析抖音链接时会自动打开内置验证页面",
                "尚未验证 · 分析抖音链接时会自动打开验证页",
                "ready",
            ),
            "session_ready": (
                "内置抖音（待校验）",
                f"已获取 {cookie_count} 条抖音站点 Cookie；分析成功后才确认有效",
                f"已获取 {cookie_count} 条 Cookie · 等待 yt-dlp 校验",
                "warning",
            ),
            "verified": (
                "内置抖音（验证成功）",
                f"yt-dlp 已确认当前会话可用；已保存 {cookie_count} 条抖音 Cookie",
                f"yt-dlp 已确认验证成功 · 已保存 {cookie_count} 条 Cookie",
                "success",
            ),
            "expired": (
                "内置抖音（已失效）",
                "当前 Cookie 未被 yt-dlp 接受；请清除数据并重新验证",
                "当前 Cookie 已失效 · 请清除数据并重新验证",
                "warning",
            ),
        }
        item_text, tooltip, status_text, status_state = presentation[state]
        self.cookie_combo.setItemText(index, item_text)
        self.cookie_combo.setItemData(
            index,
            tooltip,
            Qt.ItemDataRole.ToolTipRole,
        )
        if self._selected_cookie_source() == "builtin":
            self._set_auth_status(status_text, status_state)

    def _mark_builtin_douyin_verified(self, url: str) -> None:
        if self._selected_cookie_source() != "builtin" or not is_douyin_url(url):
            return
        count = self._douyin_session.cookie_count if self._douyin_session else 0
        self._set_douyin_auth_state("verified", count)

    def _build_douyin_restart_command(self) -> tuple[str, list[str], str]:
        program = str(Path(sys.executable).resolve())
        restart_args = [
            "--restart-after-pid",
            str(os.getpid()),
            "--verify-douyin",
        ]
        url = self.url_edit.text().strip()
        if url:
            restart_args.extend(("--url", url))
        if getattr(sys, "frozen", False):
            return program, restart_args, str(Path(program).parent)
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        return program, [str(app_path), *restart_args], str(app_path.parent)

    def _restart_for_douyin_verification(self) -> None:
        if self.runner.busy:
            self._show_warning("请先等待当前任务结束或取消任务，再重启抖音验证。")
            return
        program, arguments, working_directory = self._build_douyin_restart_command()
        result = QProcess.startDetached(program, arguments, working_directory)
        started = result[0] if isinstance(result, tuple) else bool(result)
        if not started:
            self._show_warning(
                "无法自动重启软件。请手动退出并重新打开，然后点击“验证”。"
            )
            return
        self._append_log("正在重启软件并重新打开抖音验证页……")
        self.close()

    def _clear_and_restart_douyin_verification(self) -> None:
        try:
            self._ensure_douyin_session().clear_login_data()
        except RuntimeError as exc:
            self._show_warning(str(exc))
            return
        self._set_douyin_auth_state("unverified", 0)
        self._append_log(
            "已清除 Cookie，并安排在重启后彻底删除内置网页的缓存和本地存储。"
        )
        self._restart_for_douyin_verification()

    def _set_auth_status(self, text: str, state: str) -> None:
        self.auth_status_label.setText(text)
        self.auth_status_label.setProperty("state", state)
        self.auth_status_label.style().unpolish(self.auth_status_label)
        self.auth_status_label.style().polish(self.auth_status_label)
        self.auth_status_label.update()

    def _cleanup_active_cookie_file(self) -> None:
        path = self._active_cookie_file
        self._active_cookie_file = None
        if not path:
            return
        if self._douyin_session:
            self._douyin_session.remove_cookie_file(path)
        else:
            path.unlink(missing_ok=True)

    def _verify_and_retry(self, retry: Callable[[], None]) -> None:
        if not self._open_douyin_auth():
            self.task_status.setText("已取消抖音网页验证")
            return
        session = self._douyin_session
        if not session or session.cookie_count <= 0:
            self._show_warning(
                "没有读取到抖音 Cookie。请确认内置页面已完成登录或安全验证；"
                "视频无需在验证页中成功播放。"
            )
            return
        self._set_douyin_auth_state("session_ready", session.cookie_count)
        self.task_status.setText("已获取 Cookie，正在交给 yt-dlp 校验")
        retry()

    def _auto_update_toggled(self, enabled: bool) -> None:
        self.settings.setValue("auto_update_ytdlp", enabled)
        if enabled:
            QTimer.singleShot(0, self._auto_check_ytdlp_update)

    def _auto_check_ytdlp_update(self) -> None:
        if not self.auto_update_action.isChecked():
            return
        last_check = self.settings.value("yt_dlp_last_update_check", 0, type=int)
        if int(time.time()) - last_check < 6 * 60 * 60:
            return
        self._check_ytdlp_update(manual=False)

    def _check_ytdlp_update(self, *, manual: bool) -> None:
        if self.ytdlp_updater.running or self.app_updater.running:
            if manual:
                self.statusBar().showMessage("yt-dlp 更新检查正在进行")
            return
        self._update_was_manual = manual
        self.settings.setValue("yt_dlp_last_update_check", int(time.time()))
        self.ytdlp_updater.check(self.toolchain.yt_dlp)

    def _update_started(self) -> None:
        self.update_menu_button.setEnabled(False)
        self.update_menu_button.setText("检查中…")
        self.update_menu_button.setToolTip("正在连接 yt-dlp 官方发布页")
        self.statusBar().showMessage("正在检查 yt-dlp 更新…")

    def _update_finished(self, result: UpdateResult) -> None:
        self.update_menu_button.setEnabled(True)
        self.update_menu_button.setText("更新")
        self.update_menu_button.setToolTip("管理 yt-dlp 自动更新")

        if result.status == "error":
            message = f"yt-dlp 更新检查失败：{result.message}"
            self._append_log(message)
            self.statusBar().showMessage("yt-dlp 更新检查失败", 5000)
            if self._update_was_manual:
                self._show_warning(message)
            return

        if result.status == "updated":
            if self.runner.busy:
                self._pending_toolchain_refresh = True
            else:
                self._apply_updated_toolchain()
            self._append_log(result.message)
            self.statusBar().showMessage(result.message, 8000)
            if self._update_was_manual:
                QMessageBox.information(self, "yt-dlp 更新完成", result.message)
            return

        self.statusBar().showMessage(result.message, 5000)
        if self._update_was_manual:
            QMessageBox.information(self, "yt-dlp 已是最新版本", result.message)

    def _apply_updated_toolchain(self) -> None:
        self._pending_toolchain_refresh = False
        self.toolchain = discover_toolchain()
        self.runner.toolchain = self.toolchain
        self._refresh_dependency_text()

    def _auto_app_update_toggled(self, enabled: bool) -> None:
        self.settings.setValue("auto_update_app", enabled)
        if enabled:
            QTimer.singleShot(0, self._auto_check_app_update)

    def _auto_check_app_update(self) -> None:
        if not self.auto_update_app_action.isChecked():
            return
        last_check = self.settings.value("app_last_update_check", 0, type=int)
        if int(time.time()) - last_check < 12 * 60 * 60:
            return
        self._check_app_update(manual=False)

    def _check_app_update(self, *, manual: bool) -> None:
        if self.app_updater.running or self.ytdlp_updater.running:
            if manual:
                self.statusBar().showMessage("软件更新任务正在进行")
            return
        self._app_update_was_manual = manual
        self.settings.setValue("app_last_update_check", int(time.time()))
        self.app_updater.check()

    def _app_update_started(self) -> None:
        self.update_menu_button.setEnabled(False)
        self.update_menu_button.setText("检查中…")
        self.statusBar().showMessage("正在检查软件新版本…")

    def _app_update_finished(self, result: AppUpdateResult) -> None:
        self.update_menu_button.setEnabled(True)
        self.update_menu_button.setText("更新")
        if result.status == "error":
            self._append_log(f"软件更新检查失败：{result.message}")
            self.statusBar().showMessage("软件更新检查失败", 5000)
            if self._app_update_was_manual:
                self._show_warning(f"软件更新检查失败：{result.message}")
            return
        if result.status == "up_to_date":
            self.statusBar().showMessage(result.message, 5000)
            if self._app_update_was_manual:
                QMessageBox.information(self, "软件已是最新版本", result.message)
            return

        question = QMessageBox(self)
        question.setIcon(QMessageBox.Icon.Information)
        question.setWindowTitle("发现软件新版本")
        question.setText(f"发现视频下载器 {result.latest_version}")
        question.setInformativeText(
            "是否下载完整便携包？下载完成后会验证 GitHub 提供的 SHA-256，"
            "安装前还会再次确认。"
        )
        download_button = question.addButton(
            "下载更新",
            QMessageBox.ButtonRole.AcceptRole,
        )
        release_button = question.addButton(
            "查看发布页",
            QMessageBox.ButtonRole.ActionRole,
        )
        question.addButton("稍后", QMessageBox.ButtonRole.RejectRole)
        question.exec()
        if question.clickedButton() is release_button:
            QDesktopServices.openUrl(QUrl(result.release_url))
        elif question.clickedButton() is download_button:
            if self.runner.busy:
                self._show_warning("请等待当前下载任务结束后再更新软件。")
                return
            self.app_updater.download(result)

    def _app_download_started(self) -> None:
        self._app_update_download_active = True
        self.download_button.setEnabled(False)
        self.enqueue_button.setEnabled(False)
        self.batch_add_button.setEnabled(False)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFormat("正在下载软件更新…")
        self.task_status.setText("正在从 GitHub 下载并校验软件更新包")

    def _app_download_progress(self, downloaded: int, total: int) -> None:
        if total > 0:
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(round(downloaded * 1000 / total))
            self.progress_bar.setFormat(f"更新下载 {downloaded * 100 / total:.1f}%")
        self.task_status.setText(
            f"软件更新：{self._format_bytes(downloaded)}"
            + (f" / {self._format_bytes(total)}" if total else "")
        )

    def _app_download_finished(self, result: AppUpdateResult) -> None:
        self._app_update_download_active = False
        self.download_button.setEnabled(self.toolchain.ready and not self.runner.busy)
        self.enqueue_button.setEnabled(True)
        self.batch_add_button.setEnabled(True)
        if result.status == "error" or not result.downloaded_path:
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("更新下载失败")
            self.task_status.setText("软件更新下载或校验失败")
            self._show_warning(result.message)
            return

        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(1000)
        self.progress_bar.setFormat("更新已校验")
        if not getattr(sys, "frozen", False):
            self.task_status.setText("源码运行模式不自动替换程序，请从 Release 获取新版本")
            QMessageBox.information(
                self,
                "更新包已下载",
                f"{result.message}\n\n当前是源码运行模式，不会自动替换项目文件。",
            )
            QDesktopServices.openUrl(QUrl(result.release_url))
            return

        answer = QMessageBox.question(
            self,
            "安装并重启",
            f"{result.message}\n\n现在退出软件、保留当前版本备份并安装新版本吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self.task_status.setText("更新包已下载；稍后可再次检查更新进行安装")
            return
        try:
            launch_portable_update(
                result.downloaded_path,
                Path(sys.executable),
                __version__,
            )
        except (OSError, ValueError) as exc:
            self._show_warning(f"无法启动软件更新程序：{exc}")
            return
        QApplication.quit()

    def _open_output_dir(self) -> None:
        try:
            directory = self._current_output_dir(create=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))
        except (OSError, OptionValidationError) as exc:
            self._show_warning(f"无法打开保存目录：{exc}")

    def _current_output_dir(self, *, create: bool) -> Path:
        output_text = self.output_edit.text().strip()
        if not output_text:
            raise OptionValidationError("请选择保存目录。")
        directory = Path(output_text).expanduser().resolve()
        if directory.exists() and not directory.is_dir():
            raise OptionValidationError("所选保存位置不是文件夹。")
        if create:
            directory.mkdir(parents=True, exist_ok=True)
        self.output_edit.setText(str(directory))
        self.output_edit.setCursorPosition(0)
        self.output_edit.setToolTip(str(directory))
        return directory

    def _normalize_output_path(self, path: str) -> Path:
        output = Path(path)
        if not output.is_absolute() and self._active_output_dir:
            output = self._active_output_dir / output
        output = output.resolve()
        if self._active_output_dir and not output.is_relative_to(self._active_output_dir):
            self._append_log(
                f"警告：yt-dlp 返回的文件位置不在所选保存目录中：{output}"
            )
        return output

    def _append_log(self, text: str) -> None:
        if text.strip():
            self.log_output.appendPlainText(text.strip())

    @staticmethod
    def _format_duration(seconds: float | None) -> str:
        if seconds is None:
            return "未知"
        total = max(0, int(seconds))
        hours, remainder = divmod(total, 3600)
        minutes, secs = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"

    @staticmethod
    def _format_bytes(value: float) -> str:
        size = float(value)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if abs(size) < 1024 or unit == "TB":
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"

    def _show_warning(self, message: str) -> None:
        QMessageBox.warning(self, "无法继续", message)

    def _show_error(self, message: str) -> None:
        QMessageBox.critical(self, "任务失败", message)

    def _handle_fresh_cookie_error(
        self,
        retry: Callable[[], None],
    ) -> None:
        if self._selected_cookie_source() == "builtin":
            count = self._douyin_session.cookie_count if self._douyin_session else 0
            self._set_douyin_auth_state("expired", count)
            self._append_log(
                "提示：当前抖音 Cookie 未被 yt-dlp 接受。为避免重复弹出验证页，"
                "软件已停止自动重试。"
            )
            self.task_status.setText("内置 Cookie 已失效，请选择清理重验或外部浏览器")
            self._schedule_after_task(
                lambda: self._show_builtin_cookie_expired_dialog(retry)
            )
            return

        current_browser = self._selected_cookie()
        if current_browser:
            guidance = fresh_cookie_guidance(self.cookie_combo.currentText())
            self._append_log(f"提示：{guidance}")
            self._show_cookie_help(self.cookie_combo.currentText())
            self._schedule_after_task(self._focus_cookie_combo)
            return

        guidance = fresh_cookie_guidance()
        self._append_log(f"提示：{guidance}")
        selected_source = self._prompt_cookie_browser()
        if not selected_source:
            self._schedule_after_task(self._focus_cookie_combo)
            return

        index = self.cookie_combo.findData(selected_source)
        if index < 0:
            return
        self.cookie_combo.setCurrentIndex(index)
        if selected_source == "builtin":
            self.task_status.setText("请在内置抖音页面完成验证")
            self._schedule_after_task(lambda: self._verify_and_retry(retry))
            return
        self.task_status.setText(
            f"将使用 {self.cookie_combo.currentText()} Cookie 自动重试"
        )
        self._schedule_after_task(retry)

    def _show_builtin_cookie_expired_dialog(
        self,
        retry: Callable[[], None],
    ) -> None:
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("内置抖音验证已失效")
        dialog.setText("当前 Cookie 未被 yt-dlp 接受")
        dialog.setInformativeText(
            "内置页面无法播放视频通常只是 H.264 解码兼容问题，不代表验证失败。"
            "这次错误说明网站没有接受当前会话，建议彻底清除旧网站数据后重新验证。"
        )
        clear_button = dialog.addButton(
            "清除数据并重启验证",
            QMessageBox.ButtonRole.AcceptRole,
        )
        external_button = dialog.addButton(
            "改用外部浏览器",
            QMessageBox.ButtonRole.ActionRole,
        )
        cancel_button = dialog.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(clear_button)
        dialog.setEscapeButton(cancel_button)
        dialog.exec()

        if dialog.clickedButton() is clear_button:
            self._clear_and_restart_douyin_verification()
            return
        if dialog.clickedButton() is not external_button:
            return

        selected_source = self._prompt_cookie_browser(include_builtin=False)
        if not selected_source:
            self._focus_cookie_combo()
            return
        index = self.cookie_combo.findData(selected_source)
        if index < 0:
            return
        self.cookie_combo.setCurrentIndex(index)
        self.task_status.setText(
            f"将使用 {self.cookie_combo.currentText()} Cookie 自动重试"
        )
        self._schedule_after_task(retry)

    def _prompt_cookie_browser(self, *, include_builtin: bool = True) -> str | None:
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("抖音需要浏览器 Cookie")
        dialog.setText("抖音拒绝了不带最新 Cookie 的请求")
        if include_builtin:
            dialog.setInformativeText(
                "推荐使用软件内置验证，不需要安装 Firefox。公开内容通常无需登录；"
                "如果抖音显示验证码或登录要求，请在网页中正常完成。"
            )
        else:
            dialog.setInformativeText(
                "请选择已经打开过目标视频并完成网站验证的浏览器。"
                "读取 Cookie 前请先正常退出该浏览器。"
            )
        browser_buttons: list[tuple[QPushButton, str]] = []
        choices = []
        if include_builtin and WEBENGINE_AVAILABLE:
            choices.append(("使用内置验证（推荐）", "builtin"))
        choices.extend((
            ("使用 Firefox 重试（推荐）", "firefox"),
            ("使用 Chrome 重试", "chrome"),
            ("使用 Edge 重试", "edge"),
        ))
        for button_text, browser_value in choices:
            button = dialog.addButton(
                button_text,
                QMessageBox.ButtonRole.ActionRole,
            )
            browser_buttons.append((button, browser_value))
        cancel_button = dialog.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel_button)
        dialog.setEscapeButton(cancel_button)
        dialog.exec()

        clicked = dialog.clickedButton()
        for button, browser_value in browser_buttons:
            if clicked is button:
                return browser_value
        return None

    def _show_cookie_help(self, browser_name: str) -> None:
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("浏览器 Cookie 仍不可用")
        dialog.setText(f"{browser_name} Cookie 未被抖音接受")
        dialog.setInformativeText(fresh_cookie_guidance(browser_name))
        dialog.addButton("知道了", QMessageBox.ButtonRole.AcceptRole)
        dialog.exec()

    def _handle_cookie_read_error(self, raw_message: str) -> None:
        browser_name = (
            self.cookie_combo.currentText()
            if self._selected_cookie()
            else None
        )
        guidance = browser_cookie_read_guidance(browser_name, raw_message)
        self._append_log(f"提示：{guidance}")

        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("无法读取浏览器 Cookie")
        dialog.setText("浏览器 Cookie 数据库可能正在使用或无法解密")
        dialog.setInformativeText(guidance)
        dialog.addButton("知道了", QMessageBox.ButtonRole.AcceptRole)
        dialog.exec()
        self._schedule_after_task(self._focus_cookie_combo)

    @staticmethod
    def _schedule_after_task(callback: Callable[[], None]) -> None:
        QTimer.singleShot(0, callback)

    def _focus_cookie_combo(self) -> None:
        self.cookie_combo.setFocus(Qt.FocusReason.OtherFocusReason)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt API
        self._save_settings()
        if self.runner.busy:
            answer = QMessageBox.question(
                self,
                "任务仍在运行",
                "关闭软件会取消当前任务，确定要退出吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.runner.shutdown()
        self._cleanup_active_cookie_file()
        if self._douyin_session:
            self._douyin_session.shutdown()
        event.accept()
