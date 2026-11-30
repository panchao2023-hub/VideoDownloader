from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QMimeData,
    QObject,
    QProcess,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QIcon,
    QKeyEvent,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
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
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .app_paths import (
    asset_path,
    download_archive_path,
    history_database_path,
    queue_state_path,
    user_data_root,
)
from .app_updater import (
    AppUpdater,
    AppUpdateResult,
    launch_portable_update,
)
from .dependency_installer import (
    DependencyInstaller,
    DependencyInstallResult,
    dependency_display_name,
    missing_dependencies,
)
from .dialogs import (
    STATUS_TEXT,
    BatchAddDialog,
    EpisodePickerDialog,
    HistoryDialog,
    QueueDialog,
    SettingsDialog,
    _style_status_item,
    play_media_file,
    reveal_file_in_explorer,
)
from .douyin_auth import (
    WEBENGINE_AVAILABLE,
    DouyinSession,
    is_bilibili_url,
    match_builtin_site,
)
from .error_messages import (
    browser_cookie_read_failed,
    browser_cookie_read_guidance,
    diagnose_user_friendly_error,
    fresh_cookie_guidance,
    is_transient_download_error,
    needs_fresh_browser_cookies,
)
from .history import HistoryStore
from .models import (
    AnalysisRequest,
    DownloadOptions,
    MediaInfo,
    OptionValidationError,
    PlaylistEntry,
    validate_proxy_url,
    validate_web_url,
)
from .parsers import ProgressUpdate
from .runner import YtDlpRunner
from .settings_store import AppSettings, SettingsStore
from .task_queue import COOKIE_SOURCES, DownloadQueue
from .thumbnail_loader import ThumbnailLoader
from .toolchain import Toolchain, discover_toolchain
from .updater import UpdateResult, YtDlpUpdater

_USE_SELECTED_COOKIE = object()
_MAX_CUSTOM_COOKIE_BYTES = 10 * 1024 * 1024
_HTTP_URL_PATTERN = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_THUMBNAIL_WIDTH = 160
_THUMBNAIL_HEIGHT = 90
_DEFAULT_QUALITY_CHOICES: tuple[tuple[str, int | None], ...] = (
    ("最佳画质（推荐）", None),
    ("4K 超清 (2160P)", 2160),
    ("2K 超清 (1440P)", 1440),
    ("1080P 高清", 1080),
    ("720P 准高清", 720),
    ("480P 标清", 480),
    ("360P 流畅", 360),
)
_QUALITY_LABELS: dict[int, str] = {
    4320: "8K 超高清 (4320P)",
    2160: "4K 超清 (2160P)",
    1440: "2K 超清 (1440P)",
    1080: "1080P 高清",
    720: "720P 准高清",
    480: "480P 标清",
    360: "360P 流畅",
    240: "240P 极速",
    144: "144P 极速",
}


def extract_url_from_text(raw_text: str) -> str | None:
    """Extract the first valid HTTP(S) URL from plain text or social share copy."""

    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            return validate_web_url(stripped)
        except OptionValidationError:
            pass
        for match in _HTTP_URL_PATTERN.finditer(stripped):
            token = match.group(0).rstrip(".,;:!?)'\"）】》]")
            try:
                return validate_web_url(token)
            except OptionValidationError:
                continue
    return None


def extract_dropped_url(mime_data: QMimeData | None) -> str | None:
    """Extract the first valid HTTP(S) URL from dragged QMimeData."""

    if mime_data is None:
        return None
    if mime_data.hasUrls():
        for qurl in mime_data.urls():
            candidate = qurl.toString().strip()
            try:
                return validate_web_url(candidate)
            except OptionValidationError:
                continue
    if mime_data.hasText():
        return extract_url_from_text(mime_data.text())
    return None


def validate_custom_cookie_file(path: Path) -> Path:
    """Validate that a user-selected cookies.txt looks like a text Netscape cookie jar."""

    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise OptionValidationError("所选本地 cookies.txt 文件不存在。")
    try:
        size = resolved.stat().st_size
    except OSError as exc:
        raise OptionValidationError(f"无法读取所选 Cookie 文件：{exc}") from exc
    if size <= 0:
        raise OptionValidationError("所选 cookies.txt 文件为空。")
    if size > _MAX_CUSTOM_COOKIE_BYTES:
        raise OptionValidationError("所选 Cookie 文件超过 10 MB，请确认选择的是 cookies.txt。")
    try:
        with resolved.open("rb") as handle:
            sample = handle.read(8192)
    except OSError as exc:
        raise OptionValidationError(f"无法读取所选 Cookie 文件：{exc}") from exc
    if b"\x00" in sample:
        raise OptionValidationError("所选文件是二进制文件，不是有效的 Netscape 格式 cookies.txt。")
    text = sample.decode("utf-8", errors="replace")
    has_header = any(
        line.strip().lower().startswith(("# netscape http cookie file", "# http cookie file"))
        for line in text.splitlines()[:5]
    )
    has_cookie_row = any(
        not line.lstrip().startswith("#") and line.count("\t") >= 6
        for line in text.splitlines()
        if line.strip()
    )
    if not has_header and not has_cookie_row:
        raise OptionValidationError(
            "所选文件不是有效的 Netscape 格式 cookies.txt（请使用扩展导出 Netscape 格式）。"
        )
    return resolved


def _rounded_thumbnail_pixmap(
    source: QPixmap,
    width: int = _THUMBNAIL_WIDTH,
    height: int = _THUMBNAIL_HEIGHT,
    radius: int = 9,
) -> QPixmap:
    scaled = source.scaled(
        width,
        height,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x_offset = max(0, (scaled.width() - width) // 2)
    y_offset = max(0, (scaled.height() - height) // 2)
    cropped = scaled.copy(x_offset, y_offset, width, height)

    canvas = QPixmap(width, height)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(0.0, 0.0, float(width), float(height), float(radius), float(radius))
    painter.setClipPath(clip)
    painter.drawPixmap(0, 0, cropped)
    painter.setClipping(False)
    border = QPainterPath()
    border.addRoundedRect(
        0.5,
        0.5,
        float(width) - 1.0,
        float(height) - 1.0,
        float(radius),
        float(radius),
    )
    painter.setPen(QPen(QColor(0, 0, 0, 22), 1.0))
    painter.drawPath(border)
    painter.end()
    return canvas


class _SyncedProgressBar(QProgressBar):
    """Sleek progress bar that mirrors its status format text to an external readout label."""

    def __init__(self, on_format_changed: Callable[[str], None] | None = None) -> None:
        super().__init__()
        self._on_format_changed = on_format_changed
        self.setTextVisible(False)

    def setFormat(self, format_text: str) -> None:  # noqa: N802 - Qt API
        super().setFormat(format_text)
        if self._on_format_changed is not None:
            self._on_format_changed(format_text)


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
        self.resize(1220, 860)
        self.setMinimumSize(1020, 700)
        self.setAcceptDrops(True)

        self.settings_store = SettingsStore(settings)
        self.settings = self.settings_store.qsettings
        archive_path: Path | None = None
        if self.settings_store.is_external and self.settings.fileName():
            test_data_root = Path(self.settings.fileName()).resolve().parent
            queue_path = queue_path or test_data_root / "queue.json"
            history_path = history_path or test_data_root / "history.sqlite3"
            archive_path = test_data_root / "download-archive.txt"
        self._archive_path = archive_path or download_archive_path()
        self.download_queue = DownloadQueue(queue_path or queue_state_path(), self)
        self.history_store = HistoryStore(history_path or history_database_path())
        self.toolchain: Toolchain = discover_toolchain()
        self.analysis_runner = YtDlpRunner(self.toolchain, self)
        self.runner = YtDlpRunner(self.toolchain, self)
        self.thumbnail_loader = ThumbnailLoader(self)
        self.ytdlp_updater = YtDlpUpdater(self)
        self.app_updater = AppUpdater(__version__, self)
        self.dependency_installer = DependencyInstaller(self)
        self._operation: str | None = None
        self._last_output_files: list[Path] = []
        self._active_output_dir: Path | None = None
        self._analysis_cookie_file: Path | None = None
        self._download_cookie_file: Path | None = None
        self._douyin_session: DouyinSession | None = None
        self._douyin_auth_state = "unverified"
        self._download_warning: str | None = None
        self._update_was_manual = False
        self._app_update_was_manual = False
        self._deps_install_was_manual = False
        self._app_update_download_active = False
        self._dependency_install_active = False
        self._closed = False
        self._pending_toolchain_refresh = False
        self._analyzing_url = ""
        self._analyzing_cookie_source: str | None = None
        self._analyzed_url = ""
        self._analyzed_playlist_count: int | None = None
        self._analyzed_playlist_entries: tuple[PlaylistEntry, ...] = ()
        self._selected_playlist_items: str | None = None
        self._current_episode: tuple[int, int | None] | None = None
        self._active_queue_task_id: str | None = None
        self._active_download_options: DownloadOptions | None = None
        self._active_download_title = ""
        self._active_download_cookie_source: str | None = None
        self._fragments = 4
        self._filename_rule = "title_id"
        self._rate_limit_mbps: int | None = None
        self._embed_media_info = False
        self._prevent_duplicates = True
        self._auto_analyze_on_paste = True
        self._prefer_compatible_codec = True
        self._force_redownload_url = ""
        self._last_skipped_url = ""
        self._direct_session_items: list[tuple[str, str, str, Path | None]] = []
        self._tray_icon: QSystemTrayIcon | None = None
        self._automatic_retries = 2
        self._proxy: str | None = None
        self._custom_cookie_file = ""
        self._current_thumbnail_url = ""
        self._queue_active = False
        self._restored_pending_on_startup = self.download_queue.pending_count > 0
        self._startup_queue_prompted = False

        self._build_ui()
        self._connect_signals()
        self._install_shortcuts()
        self._restore_settings()
        self._refresh_dependency_text()
        self._media_kind_changed()
        self._subtitle_mode_changed()
        self._cookie_source_changed()
        self._playlist_mode_changed()
        self._refresh_session_table()
        if self._restored_pending_on_startup:
            pending = self.download_queue.pending_count
            self.task_status.setText(
                f"发现 {pending} 个未完成的队列任务，可在“队列”中继续下载"
            )
        QTimer.singleShot(1200, self._auto_check_dependencies)
        QTimer.singleShot(2000, self._auto_check_ytdlp_update)
        QTimer.singleShot(3500, self._auto_check_app_update)

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("centralRoot")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 14, 16, 6)
        root.setSpacing(12)

        header = QFrame()
        header.setObjectName("topBar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(18, 12, 18, 12)
        header_layout.setSpacing(14)

        logo = QLabel()
        logo.setObjectName("appLogo")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setFixedSize(40, 40)
        logo_pixmap = QPixmap(str(asset_path("app-icon.png")))
        if not logo_pixmap.isNull():
            logo.setPixmap(
                logo_pixmap.scaled(
                    40,
                    40,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        header_layout.addWidget(logo, 0, Qt.AlignmentFlag.AlignVCenter)

        brand_layout = QVBoxLayout()
        brand_layout.setContentsMargins(0, 0, 0, 0)
        brand_layout.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        title = QLabel("视频下载器")
        title.setObjectName("appTitle")
        version_pill = QLabel(f"v{__version__}")
        version_pill.setObjectName("versionPill")
        title_row.addWidget(title)
        title_row.addWidget(version_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch(1)
        subtitle = QLabel("快速解析网页视频 · 自由选择画质、格式与字幕")
        subtitle.setObjectName("subtitle")
        brand_layout.addLayout(title_row)
        brand_layout.addWidget(subtitle)
        header_layout.addLayout(brand_layout)
        header_layout.addStretch(1)

        env_capsule = QFrame()
        env_capsule.setObjectName("envCapsule")
        env_capsule_layout = QHBoxLayout(env_capsule)
        env_capsule_layout.setContentsMargins(11, 6, 10, 6)
        env_capsule_layout.setSpacing(6)
        self.env_dot = QFrame()
        self.env_dot.setObjectName("envDot")
        env_capsule_layout.addWidget(self.env_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.dependency_label = QLabel()
        self.dependency_label.setObjectName("environmentSummary")
        self.dependency_label.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        env_capsule_layout.addWidget(self.dependency_label)
        self.ytdlp_badge = QLabel("yt-dlp")
        self.ffmpeg_badge = QLabel("FFmpeg")
        self.deno_badge = QLabel("Deno")
        for badge in (self.ytdlp_badge, self.ffmpeg_badge, self.deno_badge):
            badge.setObjectName("toolBadge")
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            env_capsule_layout.addWidget(badge)
        header_layout.addWidget(env_capsule, 0, Qt.AlignmentFlag.AlignVCenter)

        header_divider = QFrame()
        header_divider.setObjectName("headerDivider")
        header_divider.setFixedHeight(24)
        header_layout.addWidget(header_divider, 0, Qt.AlignmentFlag.AlignVCenter)

        toolbar_layout = QHBoxLayout()
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.setSpacing(6)
        self.update_menu_button = QToolButton()
        self.update_menu_button.setObjectName("updateButton")
        self.update_menu_button.setText("更新")
        self.update_menu_button.setIcon(QIcon(str(asset_path("icon-update.svg"))))
        self.update_menu_button.setIconSize(QSize(18, 14))
        self.update_menu_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.update_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.update_menu = QMenu(self.update_menu_button)
        self.auto_update_action = self.update_menu.addAction("自动安装 yt-dlp 更新")
        self.auto_update_action.setCheckable(True)
        self.check_update_action = self.update_menu.addAction("立即检查更新")
        self.update_menu.addSeparator()
        self.auto_install_deps_action = self.update_menu.addAction(
            "自动补充缺失依赖（FFmpeg / Deno）"
        )
        self.auto_install_deps_action.setCheckable(True)
        self.install_deps_action = self.update_menu.addAction("立即补齐缺失依赖")
        self.update_menu.addSeparator()
        self.auto_update_app_action = self.update_menu.addAction("自动检查软件更新")
        self.auto_update_app_action.setCheckable(True)
        self.check_app_update_action = self.update_menu.addAction("检查软件新版本")
        self.update_menu_button.setMenu(self.update_menu)
        self.update_menu_button.setToolTip("管理运行依赖、yt-dlp 与主程序更新")
        toolbar_layout.addWidget(self.update_menu_button)
        self.queue_button = QToolButton()
        self.queue_button.setObjectName("headerActionButton")
        self.queue_button.setText("队列")
        self.queue_button.setIcon(QIcon(str(asset_path("icon-queue.svg"))))
        self.queue_button.setIconSize(QSize(18, 14))
        self.queue_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.queue_button.setToolTip("查看批量下载任务")
        toolbar_layout.addWidget(self.queue_button)
        self.history_button = QToolButton()
        self.history_button.setObjectName("headerActionButton")
        self.history_button.setText("历史")
        self.history_button.setIcon(QIcon(str(asset_path("icon-history.svg"))))
        self.history_button.setIconSize(QSize(18, 14))
        self.history_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.history_button.setToolTip("查看下载历史")
        toolbar_layout.addWidget(self.history_button)
        self.settings_button = QToolButton()
        self.settings_button.setObjectName("headerActionButton")
        self.settings_button.setText("设置")
        self.settings_button.setIcon(QIcon(str(asset_path("icon-settings.svg"))))
        self.settings_button.setIconSize(QSize(18, 14))
        self.settings_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.settings_button.setToolTip("管理默认参数与更新策略")
        toolbar_layout.addWidget(self.settings_button)
        header_layout.addLayout(toolbar_layout)
        root.addWidget(header)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("mainSplitter")
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(12)

        left_scroll = QScrollArea()
        left_scroll.setObjectName("contentScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_content = QWidget()
        left_content.setObjectName("scrollContent")
        left_content.setMinimumWidth(500)
        left_layout = QVBoxLayout(left_content)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(12)
        left_scroll.setWidget(left_content)

        url_card, url_layout = self._create_card(
            "视频地址",
            "粘贴或拖入网页地址（支持直接提取抖音、Bilibili、YouTube 等分享文本中的链接）",
        )
        url_card.setObjectName("urlCard")
        self.url_card = url_card
        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        self.url_edit = QLineEdit()
        self.url_edit.setObjectName("urlInput")
        self.url_edit.setPlaceholderText("粘贴或拖入视频链接，例如 https://www.youtube.com/watch?v=...")
        self.url_edit.addAction(
            QIcon(str(asset_path("icon-link.svg"))),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.setAcceptDrops(False)
        self.url_edit.setMinimumHeight(40)
        self.url_edit.installEventFilter(self)
        self.paste_button = QPushButton("粘贴")
        self.paste_button.setObjectName("secondaryButton")
        self.paste_button.setMinimumHeight(40)
        self.paste_button.setToolTip("粘贴剪贴板中的链接或分享口令")
        self.analyze_button = QPushButton("分析视频")
        self.analyze_button.setObjectName("primaryButton")
        self.analyze_button.setMinimumHeight(40)
        self.analyze_button.setToolTip("读取视频封面、标题、清晰度与体积（Ctrl+Enter）")
        url_row.addWidget(self.url_edit, 1)
        url_row.addWidget(self.paste_button)
        url_row.addWidget(self.analyze_button)
        url_layout.addLayout(url_row)
        left_layout.addWidget(url_card)

        info_card = QFrame()
        info_card.setObjectName("card")
        info_layout = QVBoxLayout(info_card)
        info_layout.setContentsMargins(18, 15, 18, 16)
        info_layout.setSpacing(10)
        info_header = QHBoxLayout()
        info_heading = QLabel("视频信息")
        info_heading.setObjectName("sectionTitle")
        self.media_state_badge = QLabel("等待分析")
        self.media_state_badge.setObjectName("statusPill")
        info_header.addWidget(info_heading)
        info_header.addStretch(1)
        info_header.addWidget(self.media_state_badge)
        info_layout.addLayout(info_header)

        info_body = QHBoxLayout()
        info_body.setContentsMargins(0, 0, 0, 0)
        info_body.setSpacing(14)
        self.media_thumbnail = QLabel("暂无封面")
        self.media_thumbnail.setObjectName("mediaThumbnail")
        self.media_thumbnail.setProperty("hasCover", False)
        self.media_thumbnail.setFixedSize(_THUMBNAIL_WIDTH, _THUMBNAIL_HEIGHT)
        self.media_thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        info_body.addWidget(self.media_thumbnail, 0, Qt.AlignmentFlag.AlignTop)

        info_text_layout = QVBoxLayout()
        info_text_layout.setContentsMargins(0, 0, 0, 0)
        info_text_layout.setSpacing(6)
        self.media_title = QLabel("还没有读取视频信息")
        self.media_title.setObjectName("mediaTitle")
        self.media_title.setTextFormat(Qt.TextFormat.PlainText)
        self.media_title.setWordWrap(True)
        self.media_meta = QLabel("粘贴或拖入链接并点击“分析视频”，这里会显示封面、标题、作者与技术参数")
        self.media_meta.setObjectName("muted")
        self.media_meta.setTextFormat(Qt.TextFormat.PlainText)
        self.media_meta.setWordWrap(True)
        self.media_meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.media_specs_widget = QWidget()
        self.media_specs_widget.setObjectName("transparentContainer")
        self.media_specs_layout = QHBoxLayout(self.media_specs_widget)
        self.media_specs_layout.setContentsMargins(0, 2, 0, 0)
        self.media_specs_layout.setSpacing(6)
        self.media_specs_widget.hide()
        info_text_layout.addWidget(self.media_title)
        info_text_layout.addWidget(self.media_meta)
        info_text_layout.addWidget(self.media_specs_widget)
        info_text_layout.addStretch(1)
        info_body.addLayout(info_text_layout, 1)
        info_layout.addLayout(info_body)
        left_layout.addWidget(info_card)

        task_card = QFrame()
        task_card.setObjectName("card")
        task_layout = QVBoxLayout(task_card)
        task_layout.setContentsMargins(18, 15, 18, 16)
        task_layout.setSpacing(10)
        task_header = QHBoxLayout()
        task_header.setSpacing(8)
        task_heading = QLabel("下载状态")
        task_heading.setObjectName("sectionTitle")
        self.play_file_button = QPushButton("播放视频")
        self.play_file_button.setObjectName("primaryButton")
        self.play_file_button.setToolTip("使用系统默认播放器直接打开刚保存的文件")
        self.play_file_button.hide()
        self.force_redownload_button = QPushButton("重新下载一份")
        self.force_redownload_button.setObjectName("secondaryButton")
        self.force_redownload_button.setToolTip("忽略已下载记录，立即重新保存一份新文件")
        self.force_redownload_button.hide()
        self.cancel_button = QPushButton("取消任务")
        self.cancel_button.setObjectName("dangerButton")
        self.cancel_button.setEnabled(False)
        self.open_folder_button = QPushButton("打开文件夹")
        self.open_folder_button.setObjectName("secondaryButton")
        self.open_folder_button.setToolTip("打开当前保存目录；若刚下载完成则自动定位文件")
        task_header.addWidget(task_heading)
        task_header.addStretch(1)
        task_header.addWidget(self.play_file_button)
        task_header.addWidget(self.force_redownload_button)
        task_header.addWidget(self.cancel_button)
        task_header.addWidget(self.open_folder_button)
        task_layout.addLayout(task_header)

        self.progress_readout = QLabel("等待下载")
        self.progress_readout.setObjectName("progressReadout")
        self.progress_readout.setProperty("state", "idle")
        self.progress_readout.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.progress_bar = _SyncedProgressBar(self._on_progress_format_changed)
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("等待下载")
        self.task_status = QLabel("粘贴视频链接即可自动识别，确认右侧参数后点击“立即下载”")
        self.task_status.setObjectName("muted")
        self.task_status.setWordWrap(True)
        progress_meta_row = QHBoxLayout()
        progress_meta_row.setContentsMargins(0, 2, 0, 0)
        progress_meta_row.setSpacing(12)
        progress_meta_row.addWidget(self.task_status, 1)
        progress_meta_row.addWidget(
            self.progress_readout,
            0,
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight,
        )
        task_layout.addWidget(self.progress_bar)
        task_layout.addLayout(progress_meta_row)

        self.session_box = QFrame()
        self.session_box.setObjectName("sessionBox")
        session_layout = QVBoxLayout(self.session_box)
        session_layout.setContentsMargins(14, 12, 14, 12)
        session_layout.setSpacing(8)
        session_header = QHBoxLayout()
        session_title = QLabel("本次下载任务")
        session_title.setObjectName("fieldLabel")
        self.session_hint_label = QLabel("双击已完成任务可直接播放")
        self.session_hint_label.setObjectName("mutedSmall")
        session_header.addWidget(session_title)
        session_header.addStretch(1)
        session_header.addWidget(self.session_hint_label)
        session_layout.addLayout(session_header)

        self.session_empty_state = QWidget()
        self.session_empty_state.setObjectName("transparentContainer")
        empty_layout = QVBoxLayout(self.session_empty_state)
        empty_layout.setContentsMargins(16, 12, 16, 16)
        empty_layout.setSpacing(6)
        empty_layout.addStretch(1)
        empty_icon = QLabel()
        empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_pixmap = QIcon(str(asset_path("icon-tray-empty.svg"))).pixmap(30, 30)
        if not empty_pixmap.isNull():
            empty_icon.setPixmap(empty_pixmap)
        empty_title = QLabel("暂无活动任务")
        empty_title.setObjectName("emptyStateTitle")
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.session_empty_label = QLabel(
            "粘贴或拖入链接即可开始 · 下载完成的视频会显示在这里，方便直接双击播放"
        )
        self.session_empty_label.setObjectName("mutedSmall")
        self.session_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.session_empty_label.setWordWrap(True)
        empty_layout.addWidget(empty_icon, 0, Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_title, 0, Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.session_empty_label)
        empty_layout.addStretch(1)
        session_layout.addWidget(self.session_empty_state, 1)

        self.session_table = QTableWidget(0, 3)
        self.session_table.setObjectName("embeddedTable")
        self.session_table.setHorizontalHeaderLabels(("视频任务", "状态", "进度"))
        self._align_table_headers(self.session_table, centered_columns=(1, 2))
        self.session_table.setAlternatingRowColors(True)
        self.session_table.setShowGrid(False)
        self.session_table.setWordWrap(False)
        self.session_table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.session_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.session_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.session_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.session_table.verticalHeader().setVisible(False)
        self.session_table.verticalHeader().setDefaultSectionSize(36)
        self.session_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.session_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.session_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
        )
        self.session_table.setMinimumHeight(110)
        self.session_table.hide()
        session_layout.addWidget(self.session_table, 1)
        self.session_spacer = QWidget()
        self.session_spacer.setObjectName("transparentContainer")
        self.session_spacer.hide()
        task_layout.addWidget(self.session_box, 1)

        log_header = QHBoxLayout()
        log_header.setContentsMargins(0, 2, 0, 0)
        log_header.setSpacing(6)
        self.toggle_log_button = QPushButton("查看运行详情 ▾")
        self.toggle_log_button.setObjectName("ghostButton")
        self.toggle_log_button.setCheckable(True)
        self.toggle_log_button.setToolTip("展开或收起底层解析与下载详细日志")
        self.copy_log_button = QPushButton("复制日志")
        self.copy_log_button.setObjectName("ghostButton")
        self.copy_log_button.setToolTip("复制全部运行日志到剪贴板")
        self.copy_log_button.hide()
        self.clear_log_button = QPushButton("清空")
        self.clear_log_button.setObjectName("ghostButton")
        self.clear_log_button.setToolTip("清空当前日志输出框")
        self.clear_log_button.hide()
        log_header.addWidget(self.toggle_log_button)
        log_header.addStretch(1)
        log_header.addWidget(self.copy_log_button)
        log_header.addWidget(self.clear_log_button)
        task_layout.addLayout(log_header)

        self.log_output = QPlainTextEdit()
        self.log_output.setObjectName("logOutput")
        self.log_output.setReadOnly(True)
        self.log_output.setPlaceholderText("分析与下载的实时日志会显示在这里……")
        self.log_output.setMaximumBlockCount(1000)
        self.log_output.setMinimumHeight(130)
        self.log_output.hide()
        task_layout.addWidget(self.log_output)
        left_layout.addWidget(task_card, 1)

        right_panel = QWidget()
        right_panel.setObjectName("rightPane")
        right_panel_layout = QVBoxLayout(right_panel)
        right_panel_layout.setContentsMargins(0, 0, 0, 0)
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
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(12)
        right_scroll.setWidget(right_content)
        right_panel_layout.addWidget(right_scroll, 1)

        self.settings_card = QFrame()
        self.settings_card.setObjectName("settingsCard")
        settings_layout = QVBoxLayout(self.settings_card)
        settings_layout.setContentsMargins(18, 15, 18, 15)
        settings_layout.setSpacing(10)
        settings_header = QHBoxLayout()
        settings_title = QLabel("下载设置")
        settings_title.setObjectName("sectionTitle")
        settings_hint = QLabel("默认参数适合大多数站点")
        settings_hint.setObjectName("mutedSmall")
        settings_header.addWidget(settings_title)
        settings_header.addStretch(1)
        settings_header.addWidget(settings_hint)
        settings_layout.addLayout(settings_header)

        self.media_kind_combo = QComboBox()
        self.media_kind_combo.addItem("视频", "video")
        self.media_kind_combo.addItem("仅音频", "audio")

        self.quality_combo = QComboBox()
        for label, height in _DEFAULT_QUALITY_CHOICES:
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
            self.cookie_combo.addItem("智能内置验证（推荐）", "builtin")
        self.cookie_combo.addItem("不使用 Cookie", None)
        self.cookie_combo.addItem("导入本地 cookies.txt", "file")
        self.cookie_combo.addItem("Chrome", "chrome")
        self.cookie_combo.addItem("Edge", "edge")
        self.cookie_combo.addItem("Firefox", "firefox")
        self.cookie_combo.setToolTip(
            "内置验证支持抖音、B站扫码高清、小红书、快手与 YouTube，按站点隔离临时提供 Cookie；"
            "无需关闭外部浏览器。"
        )
        self.choose_cookie_file_button = QPushButton("选择文件")
        self.choose_cookie_file_button.setObjectName("secondaryButton")
        self.choose_cookie_file_button.setToolTip("选择本地 Netscape 格式 cookies.txt 文件")
        self.verify_douyin_button = QPushButton("打开验证")
        self.verify_douyin_button.setObjectName("secondaryButton")
        self.verify_douyin_button.setToolTip("在软件内打开抖音网页，刷新登录或验证状态")
        self.clear_douyin_button = QPushButton("清除数据")
        self.clear_douyin_button.setObjectName("dangerButton")
        self.clear_douyin_button.setToolTip(
            "清除 Cookie，并在下次启动时彻底删除内置网页缓存和本地存储"
        )

        self.playlist_checkbox = QCheckBox("合集 / 多P下载")
        self.playlist_checkbox.setToolTip("勾选后可下载整个播放列表或按标题自由勾选分P集数")
        self.playlist_summary_label = QLabel("")
        self.playlist_summary_label.setObjectName("mutedSmall")
        self.pick_episodes_button = QPushButton("选择集数…")
        self.pick_episodes_button.setObjectName("ghostButton")
        self.pick_episodes_button.setToolTip("按视频标题勾选要下载的集数")
        self.pick_episodes_button.hide()

        self.playlist_start_spin = QSpinBox(self)
        self.playlist_start_spin.setRange(1, 9999)
        self.playlist_start_spin.setValue(1)
        self.playlist_start_spin.hide()
        self.playlist_end_spin = QSpinBox(self)
        self.playlist_end_spin.setRange(0, 9999)
        self.playlist_end_spin.setSpecialValueText("至末尾")
        self.playlist_end_spin.hide()

        option_grid = QGridLayout()
        option_grid.setContentsMargins(0, 2, 0, 0)
        option_grid.setHorizontalSpacing(10)
        option_grid.setVerticalSpacing(8)
        option_grid.addWidget(self._create_field("下载类型", self.media_kind_combo), 0, 0)
        option_grid.addWidget(self._create_field("输出格式", self.output_format_combo), 0, 1)
        option_grid.addWidget(self._create_field("最高画质", self.quality_combo), 1, 0)
        option_grid.addWidget(self._create_field("字幕", self.subtitle_combo), 1, 1)
        self.language_field = self._create_field("字幕语言", self.language_combo)
        option_grid.addWidget(self.language_field, 2, 0, 1, 2)
        option_grid.setColumnStretch(0, 1)
        option_grid.setColumnStretch(1, 1)
        settings_layout.addLayout(option_grid)

        playlist_bar = QHBoxLayout()
        playlist_bar.setContentsMargins(2, 2, 2, 0)
        playlist_bar.setSpacing(8)
        playlist_bar.addWidget(self.playlist_checkbox)
        playlist_bar.addWidget(self.playlist_summary_label)
        playlist_bar.addStretch(1)
        playlist_bar.addWidget(self.pick_episodes_button)
        settings_layout.addLayout(playlist_bar)
        right_layout.addWidget(self.settings_card)

        self.access_card = QFrame()
        self.access_card.setObjectName("accessCard")
        access_layout = QVBoxLayout(self.access_card)
        access_layout.setContentsMargins(18, 14, 18, 15)
        access_layout.setSpacing(8)
        access_header = QHBoxLayout()
        access_title = QLabel("网站访问")
        access_title.setObjectName("sectionTitle")
        access_badge = QLabel("隐私保护")
        access_badge.setObjectName("privacyBadge")
        access_header.addWidget(access_title)
        access_header.addStretch(1)
        access_header.addWidget(access_badge)
        access_layout.addLayout(access_header)
        self.cookie_combo.setMinimumHeight(36)
        access_layout.addWidget(self.cookie_combo)
        self.auth_status_label = QLabel("首次使用抖音时会打开内置验证页")
        self.auth_status_label.setObjectName("authStatus")
        self.auth_status_label.setWordWrap(True)
        access_layout.addWidget(self.auth_status_label)
        access_actions = QHBoxLayout()
        access_actions.setContentsMargins(0, 2, 0, 0)
        access_actions.setSpacing(8)
        access_actions.addWidget(self.choose_cookie_file_button, 1)
        access_actions.addWidget(self.verify_douyin_button, 1)
        access_actions.addWidget(self.clear_douyin_button, 1)
        access_layout.addLayout(access_actions)
        right_layout.addWidget(self.access_card)
        right_layout.addStretch(1)

        action_card = QFrame()
        action_card.setObjectName("actionCard")
        self.action_card = action_card
        action_layout = QVBoxLayout()
        action_layout.setContentsMargins(18, 15, 18, 14)
        action_layout.setSpacing(10)
        action_card.setLayout(action_layout)
        destination_header = QHBoxLayout()
        destination_label = QLabel("保存到")
        destination_label.setObjectName("fieldLabel")
        destination_hint = QLabel("完成后可一键定位文件")
        destination_hint.setObjectName("mutedSmall")
        destination_header.addWidget(destination_label)
        destination_header.addStretch(1)
        destination_header.addWidget(destination_hint)
        action_layout.addLayout(destination_header)
        save_row = QHBoxLayout()
        save_row.setSpacing(8)
        self.output_edit = QLineEdit()
        self.output_edit.addAction(
            QIcon(str(asset_path("icon-folder.svg"))),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.output_edit.setClearButtonEnabled(True)
        self.output_edit.setMinimumHeight(36)
        self.browse_button = QPushButton("浏览")
        self.browse_button.setObjectName("secondaryButton")
        self.browse_button.setMinimumHeight(36)
        save_row.addWidget(self.output_edit, 1)
        save_row.addWidget(self.browse_button)
        action_layout.addLayout(save_row)

        action_divider = QFrame()
        action_divider.setObjectName("subtleDivider")
        action_layout.addWidget(action_divider)

        queue_action_row = QHBoxLayout()
        queue_action_row.setSpacing(8)
        self.enqueue_button = QPushButton("加入队列")
        self.enqueue_button.setObjectName("secondaryButton")
        self.enqueue_button.setMinimumHeight(36)
        self.batch_add_button = QPushButton("批量添加")
        self.batch_add_button.setObjectName("secondaryButton")
        self.batch_add_button.setMinimumHeight(36)
        queue_action_row.addWidget(self.enqueue_button, 1)
        queue_action_row.addWidget(self.batch_add_button, 1)
        action_layout.addLayout(queue_action_row)
        self.download_button = QPushButton("立即下载")
        self.download_button.setObjectName("primaryButton")
        self.download_button.setProperty("hero", True)
        self.download_button.setIcon(QIcon(str(asset_path("icon-download-white.svg"))))
        self.download_button.setIconSize(QSize(20, 15))
        self.download_button.setMinimumHeight(44)
        self.download_button.setToolTip("立即下载当前链接（Ctrl+Shift+Enter）")
        action_layout.addWidget(self.download_button)

        safety_note = QLabel("请仅下载你有权保存的内容；DRM 加密视频不受支持。")
        safety_note.setObjectName("footnote")
        safety_note.setWordWrap(True)
        action_layout.addWidget(safety_note)
        right_panel_layout.addWidget(action_card)

        self.option_cards = (self.settings_card, self.access_card)

        splitter.addWidget(left_scroll)
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([700, 470])
        root.addWidget(splitter, 1)

        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().setContentsMargins(10, 0, 10, 2)
        self.statusBar().showMessage("就绪")

    @staticmethod
    def _align_table_headers(
        table: QTableWidget,
        *,
        centered_columns: tuple[int, ...] = (),
    ) -> None:
        header = table.horizontalHeader()
        header.setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        for col in centered_columns:
            item = table.horizontalHeaderItem(col)
            if item is not None:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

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
        self.play_file_button.clicked.connect(self._play_latest_file)
        self.force_redownload_button.clicked.connect(self._force_redownload_last)
        self.enqueue_button.clicked.connect(self._enqueue_current)
        self.batch_add_button.clicked.connect(self._show_batch_add_dialog)
        self.queue_button.clicked.connect(self._show_queue_dialog)
        self.history_button.clicked.connect(self._show_history_dialog)
        self.settings_button.clicked.connect(self._show_settings_dialog)
        self.cancel_button.clicked.connect(self._cancel_active_task)
        self.browse_button.clicked.connect(self._choose_output_dir)
        self.open_folder_button.clicked.connect(self._open_output_dir)
        self.toggle_log_button.toggled.connect(self._toggle_log_drawer)
        self.copy_log_button.clicked.connect(self._copy_log)
        self.clear_log_button.clicked.connect(self.log_output.clear)
        self.session_table.doubleClicked.connect(self._activate_session_row)
        self.media_kind_combo.currentIndexChanged.connect(self._media_kind_changed)
        self.subtitle_combo.currentIndexChanged.connect(self._subtitle_mode_changed)
        self.cookie_combo.currentIndexChanged.connect(self._cookie_source_changed)
        self.cookie_combo.activated.connect(self._cookie_combo_activated)
        self.choose_cookie_file_button.clicked.connect(self._choose_cookie_file)
        self.playlist_checkbox.toggled.connect(self._playlist_mode_changed)
        self.playlist_start_spin.valueChanged.connect(self._playlist_start_changed)
        self.pick_episodes_button.clicked.connect(self._open_episode_picker)
        self.verify_douyin_button.clicked.connect(self._open_douyin_auth)
        self.clear_douyin_button.clicked.connect(self._clear_douyin_login)
        self.url_edit.returnPressed.connect(self._analyze)
        self.url_edit.textChanged.connect(self._on_url_text_changed)
        self.auto_update_action.toggled.connect(self._auto_update_toggled)
        self.check_update_action.triggered.connect(
            lambda: self._check_ytdlp_update(manual=True)
        )
        self.auto_install_deps_action.toggled.connect(self._auto_deps_toggled)
        self.install_deps_action.triggered.connect(
            lambda: self._check_dependencies(manual=True)
        )
        self.auto_update_app_action.toggled.connect(self._auto_app_update_toggled)
        self.check_app_update_action.triggered.connect(
            lambda: self._check_app_update(manual=True)
        )

        self.analysis_runner.busy_changed.connect(self._on_analysis_busy_changed)
        self.analysis_runner.log_line.connect(self._append_log)
        self.analysis_runner.analysis_succeeded.connect(self._analysis_succeeded)
        self.analysis_runner.analysis_failed.connect(self._analysis_failed)
        self.analysis_runner.cancelled.connect(self._analysis_cancelled)

        self.runner.busy_changed.connect(self._on_download_busy_changed)
        self.runner.log_line.connect(self._append_log)
        self.runner.progress_changed.connect(self._progress_changed)
        self.runner.postprocessing.connect(self._postprocessing)
        self.runner.title_resolved.connect(self._download_title_resolved)
        self.runner.episode_changed.connect(self._on_episode_changed)
        self.runner.output_file.connect(self._output_file)
        self.runner.download_warning.connect(self._handle_download_warning)
        self.runner.download_skipped.connect(self._download_skipped)
        self.runner.download_succeeded.connect(self._download_succeeded)
        self.runner.download_failed.connect(self._download_failed)
        self.runner.cancelled.connect(self._cancelled)
        self.thumbnail_loader.loaded.connect(self._on_thumbnail_loaded)
        self.thumbnail_loader.failed.connect(self._on_thumbnail_failed)
        self.ytdlp_updater.started.connect(self._update_started)
        self.ytdlp_updater.finished.connect(self._update_finished)
        self.dependency_installer.started.connect(self._dependency_install_started)
        self.dependency_installer.progress.connect(self._dependency_install_progress)
        self.dependency_installer.component_installed.connect(
            self._dependency_component_installed
        )
        self.dependency_installer.finished.connect(self._dependency_install_finished)
        self.app_updater.check_started.connect(self._app_update_started)
        self.app_updater.check_finished.connect(self._app_update_finished)
        self.app_updater.download_started.connect(self._app_download_started)
        self.app_updater.download_progress.connect(self._app_download_progress)
        self.app_updater.download_finished.connect(self._app_download_finished)
        self.download_queue.changed.connect(self._update_queue_badge)
        self.download_queue.changed.connect(self._refresh_session_table)
        self.download_queue.task_progress_changed.connect(self._update_session_progress)
        self.download_queue.task_title_changed.connect(self._update_session_title)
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
        loaded = self.settings_store.load()
        self.output_edit.setText(loaded.output_dir)
        self.output_edit.setCursorPosition(0)
        self.output_edit.setToolTip(loaded.output_dir)
        self._fragments = loaded.fragments
        self._filename_rule = loaded.filename_rule
        self._rate_limit_mbps = loaded.rate_limit_mbps
        self._embed_media_info = loaded.embed_media_info
        self._prevent_duplicates = loaded.prevent_duplicates
        self._auto_analyze_on_paste = loaded.auto_analyze_on_paste
        self._prefer_compatible_codec = loaded.prefer_compatible_codec
        self._automatic_retries = loaded.automatic_retries
        self._proxy = loaded.proxy
        self._custom_cookie_file = loaded.custom_cookie_file
        self._refresh_custom_cookie_item()
        self._configure_playlist_range(None)
        self.auto_update_action.blockSignals(True)
        self.auto_update_action.setChecked(loaded.auto_update_ytdlp)
        self.auto_update_action.blockSignals(False)
        self.auto_install_deps_action.blockSignals(True)
        self.auto_install_deps_action.setChecked(loaded.auto_install_dependencies)
        self.auto_install_deps_action.blockSignals(False)
        self.auto_update_app_action.blockSignals(True)
        self.auto_update_app_action.setChecked(loaded.auto_update_app)
        self.auto_update_app_action.blockSignals(False)

    def _save_settings(self) -> None:
        self.settings_store.save(
            AppSettings(
                output_dir=self.output_edit.text().strip(),
                fragments=self._fragments,
                filename_rule=self._filename_rule,
                rate_limit_mbps=self._rate_limit_mbps,
                embed_media_info=self._embed_media_info,
                prevent_duplicates=self._prevent_duplicates,
                automatic_retries=self._automatic_retries,
                auto_update_ytdlp=self.auto_update_action.isChecked(),
                auto_update_app=self.auto_update_app_action.isChecked(),
                auto_install_dependencies=self.auto_install_deps_action.isChecked(),
                proxy=self._proxy,
                custom_cookie_file=self._custom_cookie_file,
                auto_analyze_on_paste=self._auto_analyze_on_paste,
                prefer_compatible_codec=self._prefer_compatible_codec,
            )
        )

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
        ffmpeg_ready_tip = (
            f"FFmpeg 与 ffprobe 已就绪（来源：{self.toolchain.ffmpeg_source}）"
            if self.toolchain.ffmpeg_source
            else "FFmpeg 与 ffprobe 已就绪"
        )
        self._set_badge_state(
            self.ffmpeg_badge,
            "FFmpeg",
            "ready" if self.toolchain.media_tools_ready else "error",
            ffmpeg_ready_tip
            if self.toolchain.media_tools_ready
            else "需要 FFmpeg 与 ffprobe；可通过右上角“更新 → 立即补齐缺失依赖”自动安装",
        )
        deno_ready_tip = (
            f"YouTube JavaScript 运行时已就绪（来源：{self.toolchain.deno_source}）"
            if self.toolchain.deno_source
            else "YouTube JavaScript 运行时已就绪"
        )
        self._set_badge_state(
            self.deno_badge,
            "Deno",
            "ready" if self.toolchain.deno else "warning",
            deno_ready_tip
            if self.toolchain.deno
            else "普通网站可用；YouTube 完整支持需要 Deno（可通过“更新 → 立即补齐缺失依赖”自动安装）",
        )

        missing = missing_dependencies(self.toolchain)
        if missing:
            missing_names = "、".join(dependency_display_name(item) for item in missing)
            self.install_deps_action.setToolTip(f"自动下载并安装缺失组件：{missing_names}")
        else:
            self.install_deps_action.setToolTip("所有运行依赖均已就绪")

        if self.toolchain.ready and self.toolchain.media_tools_ready and self.toolchain.deno:
            summary = "环境就绪"
            dot_state = "ready"
        elif self.toolchain.ready and self.toolchain.media_tools_ready:
            summary = "基础就绪"
            dot_state = "warning"
        else:
            summary = "依赖缺失"
            dot_state = "error"
        self.dependency_label.setText(summary)
        self.env_dot.setProperty("state", dot_state)
        self.env_dot.style().unpolish(self.env_dot)
        self.env_dot.style().polish(self.env_dot)
        self.env_dot.update()
        self._refresh_controls_state()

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

    def _set_progress_state(self, state: str = "") -> None:
        if self.progress_bar.property("state") != state:
            self.progress_bar.setProperty("state", state)
            self.progress_bar.style().unpolish(self.progress_bar)
            self.progress_bar.style().polish(self.progress_bar)
            self.progress_bar.update()
        self._sync_progress_readout_state(self.progress_bar.format(), state)

    def _on_progress_format_changed(self, format_text: str) -> None:
        self.progress_readout.setText(format_text)
        state = str(self.progress_bar.property("state") or "")
        self._sync_progress_readout_state(format_text, state)

    def _sync_progress_readout_state(self, format_text: str, bar_state: str) -> None:
        idle_labels = {"等待下载", "已取消", "已取消更新"}
        if bar_state in {"success", "error"}:
            readout_state = bar_state
        elif format_text in idle_labels:
            readout_state = "idle"
        else:
            readout_state = ""
        if self.progress_readout.property("state") != readout_state:
            self.progress_readout.setProperty("state", readout_state)
            self.progress_readout.style().unpolish(self.progress_readout)
            self.progress_readout.style().polish(self.progress_readout)
            self.progress_readout.update()

    def _set_drag_active(self, active: bool) -> None:
        if self.url_card.property("dragActive") == active:
            return
        self.url_card.setProperty("dragActive", active)
        self.url_card.style().unpolish(self.url_card)
        self.url_card.style().polish(self.url_card)
        self.url_card.update()

    def _resolve_input_url(self) -> str:
        raw_text = self.url_edit.text()
        try:
            return AnalysisRequest(url=raw_text).validated().url
        except OptionValidationError:
            if "\n" not in raw_text and "\r" not in raw_text:
                extracted = extract_url_from_text(raw_text)
                if extracted:
                    self.url_edit.setText(extracted)
                    return extracted
            raise

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API
        if (
            watched is self.url_edit
            and event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.matches(QKeySequence.StandardKey.Paste)
        ):
            self._paste_url()
            return True
        return super().eventFilter(watched, event)

    def _on_url_text_changed(self, text: str) -> None:
        cleaned = text.strip()
        if cleaned != self._analyzed_url:
            self._selected_playlist_items = None
        if self._force_redownload_url and cleaned != self._force_redownload_url:
            self._force_redownload_url = ""

    def _schedule_auto_analyze(self, url: str) -> None:
        if not self._auto_analyze_on_paste:
            return

        def _run_if_ready() -> None:
            if (
                not self.isVisible()
                or self.analysis_runner.busy
                or not self.toolchain.ready
            ):
                return
            if self.url_edit.text().strip() == url and url != self._analyzed_url:
                self._analyze()

        QTimer.singleShot(0, _run_if_ready)

    def _paste_url(self) -> None:
        text = QApplication.clipboard().text().strip()
        if not text:
            return
        extracted = extract_url_from_text(text)
        final_text = extracted or text
        self.url_edit.setText(final_text)
        self.url_edit.setFocus()
        if extracted:
            self._schedule_auto_analyze(extracted)

    def _toggle_log_drawer(self, expanded: bool) -> None:
        self.log_output.setVisible(expanded)
        self.copy_log_button.setVisible(expanded)
        self.clear_log_button.setVisible(expanded)
        self.toggle_log_button.setText(
            "收起运行详情 ▴" if expanded else "查看运行详情 ▾"
        )

    def _copy_log(self) -> None:
        content = self.log_output.toPlainText().strip()
        if not content:
            self.statusBar().showMessage("当前没有可复制的日志内容", 3000)
            return
        QApplication.clipboard().setText(content)
        self.statusBar().showMessage("运行日志已复制到剪贴板", 3000)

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
        *,
        purpose: str = "download",
    ) -> tuple[str | None, Path | None]:
        self._cleanup_cookie_file(purpose)
        source = (
            self._selected_cookie_source()
            if source_override is _USE_SELECTED_COOKIE
            else source_override
        )
        if source not in COOKIE_SOURCES:
            raise OptionValidationError("队列任务的 Cookie 来源无效。")
        if source == "file":
            raw_cookie = self._custom_cookie_file.strip()
            if (
                (not raw_cookie or not Path(raw_cookie).expanduser().is_file())
                and source_override is _USE_SELECTED_COOKIE
            ):
                if not self._choose_cookie_file():
                    raise OptionValidationError("尚未选择本地 cookies.txt 文件。")
                raw_cookie = self._custom_cookie_file.strip()
            if not raw_cookie:
                raise OptionValidationError("尚未选择本地 cookies.txt 文件。")
            return None, validate_custom_cookie_file(Path(raw_cookie))
        if source != "builtin":
            return str(source) if source else None, None
        matched_site = match_builtin_site(url)
        if matched_site is None:
            return None, None
        if not matched_site.requires_initial_cookie:
            has_saved_profile = (user_data_root() / "douyin" / "profile").is_dir()
            if self._douyin_session is None and not has_saved_profile:
                return None, None
            session = self._ensure_douyin_session()
            cookie_file = session.create_cookie_file(url)
            if cookie_file is not None:
                if purpose == "analysis":
                    self._analysis_cookie_file = cookie_file
                else:
                    self._download_cookie_file = cookie_file
            return None, cookie_file

        session = self._ensure_douyin_session()
        cookie_file = session.create_cookie_file(url)
        if cookie_file is None:
            if not self._open_douyin_auth():
                raise OptionValidationError(
                    "尚未完成抖音网页验证，已取消本次任务。"
                )
            cookie_file = session.create_cookie_file(url)
        if cookie_file is None:
            raise OptionValidationError(
                "没有读取到可用的抖音 Cookie。请在内置页面完成登录或安全验证后"
                "返回下载器；视频无需在验证页中成功播放。"
            )
        if purpose == "analysis":
            self._analysis_cookie_file = cookie_file
        else:
            self._download_cookie_file = cookie_file
        return None, cookie_file

    def _analyze(self) -> None:
        if self.analysis_runner.busy or not self.toolchain.ready:
            return
        try:
            clean_url = self._resolve_input_url()
            selected_source = self._selected_cookie_source()
            cookie_browser, cookie_file = self._prepare_cookie_source(
                clean_url,
                purpose="analysis",
            )
            request = AnalysisRequest(
                url=clean_url,
                cookie_browser=cookie_browser,
                cookie_file=cookie_file,
                playlist=self.playlist_checkbox.isChecked(),
                proxy=self._proxy,
            ).validated()
            self._analyzing_url = clean_url
            self._analyzing_cookie_source = selected_source
            self._current_thumbnail_url = ""
            self.thumbnail_loader.cancel()
            self._set_thumbnail_placeholder("分析中…")
            self._set_media_spec_chips(())
            if not self.runner.busy and not self._background_transfer_active:
                self._operation = "analysis"
                self.log_output.clear()
                self._set_progress_state("")
                self.progress_bar.setRange(0, 0)
                self.progress_bar.setFormat("正在分析……")
                self.task_status.setText("正在分析")
            else:
                self._append_log(f"正在分析视频：{clean_url}")
            self.media_title.setText("正在分析视频……")
            self.media_meta.setText("yt-dlp 正在读取页面信息")
            self._set_media_state("分析中", "ready")
            self.analysis_runner.analyze(request)
        except (OptionValidationError, RuntimeError) as exc:
            self._analyzing_url = ""
            self._analyzing_cookie_source = None
            self._cleanup_cookie_file("analysis")
            self._show_warning(str(exc))

    def _download(self, *, force_no_archive: bool = False) -> None:
        if (
            self.runner.busy
            or not self.toolchain.ready
            or self._app_update_download_active
        ):
            return
        try:
            clean_url = self._resolve_input_url()
            base_options = self._collect_download_options(
                clean_url,
                force_no_archive=force_no_archive,
            )
            if base_options.requires_ffmpeg and not self.toolchain.media_tools_ready:
                if self._dependency_install_active or self.dependency_installer.running:
                    self._show_warning(
                        "正在后台自动补充 FFmpeg 依赖，请等待进度完成后再开始下载。"
                    )
                    return
                if self._prompt_missing_ffmpeg_install():
                    self._check_dependencies(manual=True)
                    return
            selected_source = self._selected_cookie_source()
            cookie_browser, cookie_file = self._prepare_cookie_source(clean_url)
            options = replace(
                base_options,
                cookie_browser=cookie_browser,
                cookie_file=cookie_file,
            ).validated()
            if self._force_redownload_url == clean_url:
                self._force_redownload_url = ""
            self._active_download_cookie_source = selected_source
            self._start_download(
                options,
                title=self._title_for_url(clean_url),
                queue_task_id=None,
            )
        except (OSError, OptionValidationError, RuntimeError) as exc:
            self._active_download_cookie_source = None
            self._cleanup_cookie_file("download")
            self._show_warning(str(exc))

    def _should_prevent_duplicates(
        self,
        url: str,
        media_kind: str,
        *,
        force_no_archive: bool = False,
    ) -> bool:
        if not self._prevent_duplicates or force_no_archive:
            return False
        if self._force_redownload_url and url == self._force_redownload_url:
            return False

        matching_entries = [
            entry
            for entry in self.history_store.list(url, limit=10)
            if entry.url == url and entry.status == "success"
        ]
        if not matching_entries:
            return True

        if media_kind == "audio" and not any(
            entry.media_kind == "audio"
            and any(Path(path).exists() for path in entry.output_files)
            for entry in matching_entries
        ):
            return False

        recorded_files = [
            Path(path)
            for entry in matching_entries
            for path in entry.output_files
            if path
        ]
        return not (
            recorded_files and not any(path.exists() for path in recorded_files)
        )

    def _collect_download_options(
        self,
        url: str,
        *,
        force_no_archive: bool = False,
    ) -> DownloadOptions:
        media_kind = str(self.media_kind_combo.currentData())
        is_playlist = self.playlist_checkbox.isChecked()
        playlist_items = (
            self._selected_playlist_items
            if is_playlist and url == self._analyzed_url
            else None
        )
        return DownloadOptions(
            url=url,
            output_dir=self._current_output_dir(create=True),
            media_kind=media_kind,
            quality_height=self.quality_combo.currentData(),
            output_format=str(self.output_format_combo.currentData()),
            subtitle_mode=str(self.subtitle_combo.currentData()),
            subtitle_languages=str(self.language_combo.currentData()),
            playlist=is_playlist,
            concurrent_fragments=self._fragments,
            filename_rule=self._filename_rule,
            embed_thumbnail=self._embed_media_info,
            embed_metadata=self._embed_media_info,
            rate_limit_mbps=self._rate_limit_mbps,
            prevent_duplicates=self._should_prevent_duplicates(
                url,
                media_kind,
                force_no_archive=force_no_archive,
            ),
            playlist_start=self.playlist_start_spin.value(),
            playlist_end=(
                self.playlist_end_spin.value()
                if self.playlist_end_spin.value() > 0
                else None
            ),
            playlist_items=playlist_items,
            prefer_compatible_codec=self._prefer_compatible_codec,
            archive_file=self._archive_path,
            proxy=self._proxy,
        ).validated()

    def _start_download(
        self,
        options: DownloadOptions,
        *,
        title: str,
        queue_task_id: str | None,
    ) -> None:
        if options.requires_ffmpeg and not self.toolchain.media_tools_ready:
            raise OptionValidationError(
                "当前所选格式、字幕或媒体信息嵌入需要位于同一目录的 FFmpeg 和 ffprobe。"
                "可通过右上角“更新 → 立即补齐缺失依赖”自动下载，"
                "或将输出格式改为“自动”且不下载字幕、不嵌入媒体信息。"
            )
        self._save_settings()
        self._operation = "download"
        self._active_output_dir = options.output_dir
        self._active_download_options = options
        self._active_download_title = title.strip() or options.url
        self._active_queue_task_id = queue_task_id
        self._download_warning = None
        self._current_episode = None
        self._last_skipped_url = ""
        self._last_output_files.clear()
        self.play_file_button.hide()
        self.force_redownload_button.hide()
        self.log_output.clear()
        self._append_log(f"保存目录：{options.output_dir}")
        if queue_task_id:
            self._append_log(f"队列任务：{self._active_download_title}")
        self._set_progress_state("")
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFormat("正在启动……")
        self.task_status.setText(f"正在启动下载　|　保存到：{options.output_dir}")
        self.runner.download(options)

    def _enqueue_current(self) -> None:
        try:
            clean_url = self._resolve_input_url()
            options = self._collect_download_options(clean_url)
            self.download_queue.add(
                options,
                cookie_source=self._selected_cookie_source(),
                title=self._title_for_url(clean_url),
            )
        except (OSError, OptionValidationError) as exc:
            self._show_warning(str(exc))
            return
        if self.runner.busy:
            self.statusBar().showMessage("任务已加入队列，将在当前下载完成后继续", 4000)
        else:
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
            if self.runner.busy:
                self.statusBar().showMessage(f"已加入 {added} 个队列任务", 4000)
            else:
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
            fragments=self._fragments,
            automatic_retries=self._automatic_retries,
            filename_rule=self._filename_rule,
            rate_limit_mbps=self._rate_limit_mbps,
            embed_media_info=self._embed_media_info,
            prevent_duplicates=self._prevent_duplicates,
            auto_update_ytdlp=self.auto_update_action.isChecked(),
            auto_update_app=self.auto_update_app_action.isChecked(),
            auto_install_dependencies=self.auto_install_deps_action.isChecked(),
            proxy=self._proxy,
            auto_analyze_on_paste=self._auto_analyze_on_paste,
            prefer_compatible_codec=self._prefer_compatible_codec,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            values = dialog.values()
            proxy = validate_proxy_url(
                str(values["proxy"]) if values.get("proxy") is not None else None
            )
        except OptionValidationError as exc:
            self._show_warning(str(exc))
            return
        output_dir = str(values["output_dir"] or "").strip()
        if not output_dir:
            self._show_warning("默认保存目录不能为空。")
            return
        self.output_edit.setText(output_dir)
        self.output_edit.setToolTip(output_dir)
        self._fragments = int(str(values["fragments"]))
        self._automatic_retries = int(str(values["automatic_retries"]))
        self._proxy = proxy
        self._filename_rule = str(values["filename_rule"] or "title_id")
        raw_rate = values.get("rate_limit_mbps")
        self._rate_limit_mbps = int(str(raw_rate)) if raw_rate is not None else None
        self._embed_media_info = bool(values["embed_media_info"])
        self._prevent_duplicates = bool(values["prevent_duplicates"])
        self._auto_analyze_on_paste = bool(values.get("auto_analyze_on_paste", True))
        self._prefer_compatible_codec = bool(
            values.get("prefer_compatible_codec", True)
        )
        self.auto_update_action.setChecked(bool(values["auto_update_ytdlp"]))
        self.auto_install_deps_action.setChecked(
            bool(values.get("auto_install_dependencies", True))
        )
        self.auto_update_app_action.setChecked(bool(values["auto_update_app"]))
        self._save_settings()
        self.statusBar().showMessage("设置已保存", 3000)

    def _load_history_url(self, url: str) -> None:
        self._force_redownload_url = url.strip()
        self.url_edit.setText(url)
        self.url_edit.setFocus()
        self.task_status.setText(
            "历史链接已填入；点击“立即下载”将自动忽略旧记录并重新保存一份"
        )
        self._schedule_auto_analyze(url.strip())

    def suppress_startup_queue_prompt(self) -> None:
        self._startup_queue_prompted = True

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        if self._restored_pending_on_startup and not self._startup_queue_prompted:
            self._startup_queue_prompted = True
            QTimer.singleShot(0, self._check_unfinished_queue_on_startup)

    def _check_unfinished_queue_on_startup(self) -> None:
        pending = self.download_queue.pending_count
        if (
            pending <= 0
            or self._queue_active
            or self.runner.busy
            or self._app_update_download_active
        ):
            return
        choice = self._prompt_unfinished_queue(pending)
        if choice == "resume":
            self._start_next_queue()
        elif choice == "open_queue":
            self._show_queue_dialog()
        else:
            self.task_status.setText(
                f"已保留 {pending} 个未完成队列任务；点击“队列 → 开始队列”可继续下载"
            )

    def _prompt_unfinished_queue(self, pending_count: int) -> str:
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle("发现未完成的队列任务")
        dialog.setText(f"上次退出时还有 {pending_count} 个队列任务未完成。")
        dialog.setInformativeText(
            "是否现在继续下载？选择“稍后处理”会保留任务，不会在分析视频后自动启动。"
        )
        resume_button = dialog.addButton(
            "继续下载",
            QMessageBox.ButtonRole.AcceptRole,
        )
        open_button = dialog.addButton(
            "查看队列",
            QMessageBox.ButtonRole.ActionRole,
        )
        later_button = dialog.addButton(
            "稍后处理",
            QMessageBox.ButtonRole.RejectRole,
        )
        dialog.setDefaultButton(resume_button)
        dialog.setEscapeButton(later_button)
        dialog.exec()
        clicked = dialog.clickedButton()
        if clicked is resume_button:
            return "resume"
        if clicked is open_button:
            return "open_queue"
        return "later"

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802 - Qt API
        if extract_dropped_url(event.mimeData()):
            self._set_drag_active(True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802 - Qt API
        self._set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 - Qt API
        self._set_drag_active(False)
        url = extract_dropped_url(event.mimeData())
        if not url:
            event.ignore()
            return
        self.url_edit.setText(url)
        self.url_edit.setFocus()
        self.statusBar().showMessage("已填入拖入的网页链接", 3000)
        event.acceptProposedAction()
        self._schedule_auto_analyze(url)

    def _cancel_active_task(self) -> None:
        if self._app_update_download_active:
            self.cancel_button.setEnabled(False)
            self.task_status.setText("正在取消软件更新下载……")
            self.app_updater.cancel()
            return
        if self.runner.busy:
            self._queue_active = False
            self.runner.cancel()
        elif self.analysis_runner.busy:
            self.analysis_runner.cancel()
        elif self._dependency_install_active:
            self.cancel_button.setEnabled(False)
            self.task_status.setText("正在取消依赖补充下载……")
            self.dependency_installer.cancel()

    def _cancel_queue_task(self, task_id: str) -> None:
        if self._active_queue_task_id == task_id and self.runner.busy:
            self.runner.cancel()
        else:
            self.download_queue.mark_cancelled(task_id)

    def _start_next_queue(self) -> None:
        self._queue_active = True
        if (
            self.runner.busy
            or self._active_queue_task_id
            or self._app_update_download_active
            or self._dependency_install_active
        ):
            return
        task = self.download_queue.next_pending()
        if not task:
            if not self.download_queue.has_waiting_retry:
                self._queue_active = False
            return
        try:
            cookie_browser, cookie_file = self._prepare_cookie_source(
                task.options.url,
                task.cookie_source,
            )
            effective_options = task.options
            if effective_options.proxy is None and self._proxy is not None:
                effective_options = replace(effective_options, proxy=self._proxy)
            options = replace(
                effective_options,
                cookie_browser=cookie_browser,
                cookie_file=cookie_file,
            ).validated()
            if not self.download_queue.mark_running(task.id):
                self._cleanup_cookie_file("download")
                return
            self._active_download_cookie_source = task.cookie_source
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
            self._active_download_cookie_source = None
            self._cleanup_cookie_file("download")
            self.task_status.setText("队列任务无法启动，已继续下一个任务")
            QTimer.singleShot(0, self._start_next_queue)

    def _update_queue_badge(self) -> None:
        pending = self.download_queue.pending_count
        self.queue_button.setText(f"队列 {pending}" if pending else "队列")
        self.queue_button.setIcon(
            QIcon(
                str(
                    asset_path(
                        "icon-queue-active.svg" if pending > 0 else "icon-queue.svg"
                    )
                )
            )
        )
        self.queue_button.setProperty("hasBadge", pending > 0)
        self.queue_button.style().unpolish(self.queue_button)
        self.queue_button.style().polish(self.queue_button)
        self.queue_button.update()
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
        if self._queue_active:
            self._start_next_queue()

    @property
    def _any_runner_busy(self) -> bool:
        return self.runner.busy or self.analysis_runner.busy

    @property
    def _background_transfer_active(self) -> bool:
        return self._app_update_download_active or self._dependency_install_active

    def _refresh_controls_state(self) -> None:
        ready = self.toolchain.ready
        analyzing = self.analysis_runner.busy
        downloading = self.runner.busy
        updating = self._app_update_download_active
        installing_deps = self._dependency_install_active

        self.analyze_button.setEnabled(ready and not analyzing)
        self.download_button.setEnabled(ready and not downloading and not updating)
        self.enqueue_button.setEnabled(not updating)
        self.batch_add_button.setEnabled(not updating)
        if updating and not downloading:
            cancel_text = "取消更新"
        elif installing_deps and not downloading and not analyzing:
            cancel_text = "取消补齐"
        else:
            cancel_text = "取消任务"
        self.cancel_button.setText(cancel_text)
        self.cancel_button.setEnabled(
            downloading or analyzing or updating or installing_deps
        )

        if not ready:
            self.statusBar().showMessage("未找到 yt-dlp，请先安装 requirements.txt")
        elif downloading and analyzing:
            self.statusBar().showMessage("正在下载并解析视频")
        elif downloading:
            self.statusBar().showMessage("正在下载")
        elif analyzing:
            self.statusBar().showMessage("正在分析视频")
        else:
            self.statusBar().showMessage("就绪")

    def _on_analysis_busy_changed(self, busy: bool) -> None:
        self._refresh_controls_state()
        if not busy:
            if self._operation == "analysis":
                self._operation = None
            self._analyzing_url = ""
            self._analyzing_cookie_source = None
            self._cleanup_cookie_file("analysis")
            if not self._any_runner_busy and self._pending_toolchain_refresh:
                self._apply_updated_toolchain()

    def _on_download_busy_changed(self, busy: bool) -> None:
        self._refresh_controls_state()
        if not busy:
            self._operation = None
            self._active_download_cookie_source = None
            self._cleanup_cookie_file("download")
            if not self._any_runner_busy and self._pending_toolchain_refresh:
                self._apply_updated_toolchain()
            if self._queue_active:
                QTimer.singleShot(0, self._start_next_queue)

    def _set_thumbnail_placeholder(self, text: str = "暂无封面") -> None:
        self.media_thumbnail.clear()
        self.media_thumbnail.setText(text)
        if self.media_thumbnail.property("hasCover"):
            self.media_thumbnail.setProperty("hasCover", False)
            self.media_thumbnail.style().unpolish(self.media_thumbnail)
            self.media_thumbnail.style().polish(self.media_thumbnail)
            self.media_thumbnail.update()

    def _on_thumbnail_loaded(self, url: str, pixmap: QPixmap) -> None:
        if url != self._current_thumbnail_url:
            return
        self.media_thumbnail.setText("")
        if not self.media_thumbnail.property("hasCover"):
            self.media_thumbnail.setProperty("hasCover", True)
            self.media_thumbnail.style().unpolish(self.media_thumbnail)
            self.media_thumbnail.style().polish(self.media_thumbnail)
        self.media_thumbnail.setPixmap(_rounded_thumbnail_pixmap(pixmap))
        self.media_thumbnail.update()

    def _on_thumbnail_failed(self, url: str, _message: str) -> None:
        if url != self._current_thumbnail_url:
            return
        self._set_thumbnail_placeholder("无可用封面")

    def _set_media_spec_chips(self, items: tuple[str, ...] | list[str]) -> None:
        while self.media_specs_layout.count():
            child = self.media_specs_layout.takeAt(0)
            if child is not None:
                widget = child.widget()
                if widget is not None:
                    widget.deleteLater()
        cleaned = [text.strip() for text in items if text.strip()]
        if not cleaned:
            self.media_specs_widget.hide()
            return
        for text in cleaned:
            chip = QLabel(text)
            chip.setObjectName("mediaSpecChip")
            self.media_specs_layout.addWidget(chip)
        self.media_specs_layout.addStretch(1)
        self.media_specs_widget.show()

    def _update_quality_choices(self, info: MediaInfo | None) -> None:
        previous_height = self.quality_combo.currentData()
        self.quality_combo.blockSignals(True)
        self.quality_combo.clear()
        try:
            valid_heights = {4320, 2160, 1440, 1080, 720, 480, 360, 240, 144}
            actual = (
                [h for h in info.available_heights if h in valid_heights]
                if info
                else []
            )
            size_map = dict(info.height_sizes) if info else {}
            best_label = "最佳画质（推荐）"
            if info and info.filesize_approx:
                best_label = f"最佳画质（约 {self._format_bytes(info.filesize_approx)}）"
            self.quality_combo.addItem(best_label, None)

            if actual:
                for height in actual:
                    base_label = _QUALITY_LABELS.get(height, f"最高 {height}P")
                    est_bytes = size_map.get(height)
                    if est_bytes:
                        base_label = f"{base_label}（约 {self._format_bytes(est_bytes)}）"
                    self.quality_combo.addItem(base_label, height)
            else:
                for label, preset_height in _DEFAULT_QUALITY_CHOICES[1:]:
                    self.quality_combo.addItem(label, preset_height)

            restored = self.quality_combo.findData(previous_height)
            self.quality_combo.setCurrentIndex(restored if restored >= 0 else 0)
        finally:
            self.quality_combo.blockSignals(False)

    def _analysis_succeeded(self, info: MediaInfo) -> None:
        analyzed_url = self._analyzing_url
        if not analyzed_url:
            try:
                analyzed_url = AnalysisRequest(url=self.url_edit.text()).validated().url
            except OptionValidationError:
                analyzed_url = self.url_edit.text().strip() or info.webpage_url
        self._analyzed_url = analyzed_url
        self._mark_builtin_douyin_verified(
            self._analyzed_url,
            self._analyzing_cookie_source,
        )
        self._analyzed_playlist_count = (
            info.playlist_count if info.is_playlist else None
        )
        self._analyzed_playlist_entries = (
            info.playlist_entries if info.is_playlist else ()
        )
        self._selected_playlist_items = None
        if info.is_playlist and not self.playlist_checkbox.isChecked():
            self.playlist_checkbox.blockSignals(True)
            self.playlist_checkbox.setChecked(True)
            self.playlist_checkbox.blockSignals(False)
        self._configure_playlist_range(self._analyzed_playlist_count)
        self._playlist_mode_changed()
        self._update_quality_choices(info)
        self.media_title.setText(info.title)
        self._set_media_state("已识别", "success")
        duration = self._format_duration(info.duration)
        heights = "、".join(f"{height}P" for height in info.available_heights[:8])
        meta = [f"作者：{info.uploader}", f"时长：{duration}", f"来源：{info.extractor}"]
        chips: list[str] = []
        if heights:
            meta.append(f"可用清晰度：{heights}")
            chips.append(f"最高 {info.available_heights[0]}P")
        if info.max_fps:
            meta.append(f"帧率：{info.max_fps} FPS")
            chips.append(f"{info.max_fps} FPS")
        if info.video_codec:
            meta.append(f"编码：{info.video_codec}")
            chips.append(info.video_codec)
        if info.filesize_approx:
            formatted_size = self._format_bytes(info.filesize_approx)
            meta.append(f"预估体积：约 {formatted_size}")
            chips.append(f"约 {formatted_size}")
        if info.is_playlist and info.playlist_count:
            meta.append(f"播放列表：共 {info.playlist_count} 个视频")
            chips.append(f"共 {info.playlist_count} 集")
        self.media_meta.setText("　|　".join(meta))
        self._set_media_spec_chips(chips)

        if info.thumbnail_url:
            self._current_thumbnail_url = info.thumbnail_url
            self._set_thumbnail_placeholder("加载封面…")
            self.thumbnail_loader.load(info.thumbnail_url, proxy=self._proxy)
        else:
            self._current_thumbnail_url = ""
            self.thumbnail_loader.cancel()
            self._set_thumbnail_placeholder("暂无封面")

        if not self.runner.busy and not self._background_transfer_active:
            bili_needs_hd_tip = (
                is_bilibili_url(self._analyzed_url)
                and bool(info.available_heights)
                and max(info.available_heights) <= 480
                and (
                    self._douyin_session is None
                    or self._douyin_session.site_cookie_count(self._analyzed_url) == 0
                )
            )
            if self.playlist_checkbox.isChecked() and info.playlist_count:
                self.task_status.setText(
                    f"已识别合集（共 {info.playlist_count} 集），默认全部下载，也可点击“选择集数”按标题勾选"
                )
            elif bili_needs_hd_tip:
                self.task_status.setText(
                    "分析完成 · 提示：B站未登录通常仅限 480P，点击右侧“打开验证”扫码即可解锁 1080P/4K 高清"
                )
            else:
                self.task_status.setText("分析完成，可以开始下载")
            self._set_progress_state("")
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("分析完成")
        else:
            self.statusBar().showMessage("分析完成，可直接加入队列", 4000)

    def _analysis_failed(self, message: str) -> None:
        self._current_thumbnail_url = ""
        self.thumbnail_loader.cancel()
        self._set_thumbnail_placeholder("暂无封面")
        self._set_media_spec_chips(())
        idle_download = not self.runner.busy and not self._background_transfer_active
        if idle_download:
            self._set_progress_state("error")
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(0)
        if needs_fresh_browser_cookies(message):
            if idle_download:
                self.progress_bar.setFormat("需要浏览器 Cookie")
                self.task_status.setText("请选择浏览器 Cookie 后重新分析")
            self.media_title.setText("抖音需要浏览器 Cookie")
            self._set_media_state("需要 Cookie", "error")
            effective_source = (
                self._analyzing_cookie_source
                if self._analyzing_cookie_source is not None
                else self._selected_cookie_source()
            )
            if effective_source == "builtin":
                self.media_meta.setText(
                    "当前会话未被 yt-dlp 接受；内置页面无需确认视频能够播放"
                )
            else:
                self.media_meta.setText(
                    "请先在浏览器打开视频并完成验证，再选择同一浏览器重试"
                )
            self._handle_fresh_cookie_error(self._analyze)
            return
        if browser_cookie_read_failed(message):
            if idle_download:
                self.progress_bar.setFormat("Cookie 读取失败")
                self.task_status.setText("浏览器 Cookie 读取失败")
            self.media_title.setText("无法读取浏览器 Cookie")
            self._set_media_state("Cookie 读取失败", "error")
            self.media_meta.setText("请完全退出所选浏览器后再试，或换另一个浏览器")
            self._handle_cookie_read_error(message)
            return
        self.media_title.setText("分析失败")
        self._set_media_state("分析失败", "error")
        self.media_meta.setText("请检查地址、网络或登录状态")
        if idle_download:
            self.progress_bar.setFormat("分析失败")
            self.task_status.setText("分析失败")
        self._show_error(message)

    def _analysis_cancelled(self) -> None:
        self._current_thumbnail_url = ""
        self.thumbnail_loader.cancel()
        self._set_thumbnail_placeholder("暂无封面")
        self._set_media_spec_chips(())
        self.media_title.setText("已取消分析")
        self._set_media_state("已取消", "")
        self.media_meta.setText("视频分析已取消，可重新点击“分析视频”")
        if not self.runner.busy and not self._background_transfer_active:
            self._set_progress_state("")
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("已取消")
            self.task_status.setText("视频分析已取消")

    def _on_episode_changed(self, index: int, total: int | None) -> None:
        self._current_episode = (index, total)

    def _progress_changed(self, update: ProgressUpdate) -> None:
        self._set_progress_state("")
        percent = update.percent
        if self._active_queue_task_id:
            self.download_queue.update_progress(self._active_queue_task_id, percent)
        episode_prefix = ""
        if self._current_episode and (
            self._current_episode[1] and self._current_episode[1] > 1
            or (self._active_download_options and self._active_download_options.playlist)
        ):
            ep_idx, ep_total = self._current_episode
            episode_prefix = (
                f"第 {ep_idx}/{ep_total} 集 · " if ep_total else f"第 {ep_idx} 集 · "
            )
        if percent is None:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setFormat(f"{episode_prefix}下载中")
            progress_text = f"{episode_prefix}下载中"
        else:
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(round(percent * 10))
            self.progress_bar.setFormat(f"{episode_prefix}{percent:.1f}%")
            progress_text = f"{episode_prefix}{percent:.1f}%"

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

    def _download_title_resolved(self, title: str) -> None:
        cleaned = title.strip()
        if not cleaned:
            return
        options = self._active_download_options
        if options and options.playlist:
            if (
                not self._active_download_title
                or self._active_download_title == options.url
            ):
                self._active_download_title = cleaned
                if self._active_queue_task_id:
                    self.download_queue.update_title(
                        self._active_queue_task_id, cleaned
                    )
            return
        self._active_download_title = cleaned
        if self._active_queue_task_id:
            self.download_queue.update_title(self._active_queue_task_id, cleaned)

    def _latest_history_title(self, url: str) -> str | None:
        for entry in self.history_store.list(url, limit=10):
            if entry.url == url and entry.title and entry.title != url:
                return entry.title
        return None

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
        self._set_progress_state("success")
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
            self._mark_builtin_douyin_verified(
                options.url,
                self._active_download_cookie_source,
            )
        first_file = self._last_output_files[-1] if self._last_output_files else None
        if self._active_queue_task_id:
            self.download_queue.mark_success(self._active_queue_task_id, output_files)
        elif options:
            self._record_direct_session_item(
                title or options.url,
                "success",
                first_file or options.output_dir,
            )
        if options:
            self._record_history(
                options,
                title=title,
                status="success",
                output_files=output_files,
            )
        self._sync_post_download_buttons()
        self._notify_background_completion(title or "视频已下载完成")
        self._active_queue_task_id = None
        self._active_download_options = None
        self._active_download_title = ""

    def _handle_download_warning(self, message: str) -> None:
        self._download_warning = message
        self._append_log(f"提示：{message}")

    def _download_skipped(self, message: str) -> None:
        self._set_progress_state("success")
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(1000)
        self.progress_bar.setFormat("已跳过")
        self.task_status.setText(
            f"{message}（可点击上方“播放视频”、“打开文件夹”或“重新下载一份”）"
        )
        self._append_log(f"提示：{message}")
        options = self._active_download_options
        title = self._active_download_title
        output_files = tuple(str(path) for path in self._last_output_files)
        if options:
            self._last_skipped_url = options.url
            if not output_files:
                output_files = self.history_store.latest_output_files(options.url)
                self._last_output_files = [Path(path) for path in output_files]
            if not title or title == options.url:
                existing_title = self._latest_history_title(options.url)
                if existing_title:
                    title = existing_title
            self._mark_builtin_douyin_verified(
                options.url,
                self._active_download_cookie_source,
            )
        first_file = self._last_output_files[-1] if self._last_output_files else None
        if self._active_queue_task_id:
            self.download_queue.mark_success(
                self._active_queue_task_id,
                output_files,
            )
        elif options:
            self._record_direct_session_item(
                title or options.url,
                "success",
                first_file or options.output_dir,
            )
        if options:
            self._record_history(
                options,
                title=title,
                status="success",
                output_files=output_files,
            )
        self._sync_post_download_buttons(show_force_redownload=bool(options))
        self._active_queue_task_id = None
        self._active_download_options = None
        self._active_download_title = ""

    def _download_failed(self, message: str) -> None:
        self._set_progress_state("error")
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
        self._set_progress_state("")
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
        choices: tuple[tuple[str, str], ...]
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

    def _subtitle_mode_changed(self, _index: int | None = None) -> None:
        has_subtitles = self.subtitle_combo.currentData() != "none"
        self.language_combo.setEnabled(has_subtitles)
        self.language_field.setVisible(has_subtitles)

    def _update_playlist_summary(self) -> None:
        if not self.playlist_checkbox.isChecked():
            if self._analyzed_playlist_count:
                self.playlist_summary_label.setText(
                    f"检测到共 {self._analyzed_playlist_count} 集"
                )
            else:
                self.playlist_summary_label.setText("")
            self.pick_episodes_button.hide()
            return

        self.pick_episodes_button.setVisible(bool(self._analyzed_playlist_entries))
        if self._selected_playlist_items:
            selected_count = len(self._selected_playlist_items.split(","))
            self.playlist_summary_label.setText(f"已勾选 {selected_count} 集")
        elif self._analyzed_playlist_count:
            self.playlist_summary_label.setText(
                f"共 {self._analyzed_playlist_count} 集 · 默认全部"
            )
        else:
            self.playlist_summary_label.setText("默认下载全部集数")

    def _playlist_mode_changed(self, checked: bool | None = None) -> None:
        enabled = self.playlist_checkbox.isChecked() if checked is None else checked
        self._update_playlist_summary()
        if not enabled:
            return
        if checked is not True or self.analysis_runner.busy or not self.toolchain.ready:
            return
        try:
            current_url = AnalysisRequest(url=self.url_edit.text()).validated().url
        except OptionValidationError:
            return
        if current_url == self._analyzed_url and self._analyzed_playlist_count:
            return
        if not self.runner.busy and not self._background_transfer_active:
            self.task_status.setText("正在读取播放列表集数与标题……")
        QTimer.singleShot(0, self._analyze)

    def _configure_playlist_range(self, playlist_count: int | None) -> None:
        self.playlist_start_spin.blockSignals(True)
        self.playlist_end_spin.blockSignals(True)
        try:
            if playlist_count:
                count = max(1, min(9999, playlist_count))
                self.playlist_start_spin.setRange(1, count)
                self.playlist_start_spin.setValue(1)
                self.playlist_end_spin.setSpecialValueText("")
                self.playlist_end_spin.setRange(1, count)
                self.playlist_end_spin.setValue(count)
            else:
                self.playlist_start_spin.setRange(1, 9999)
                self.playlist_start_spin.setValue(1)
                self.playlist_end_spin.setRange(0, 9999)
                self.playlist_end_spin.setSpecialValueText("至末尾")
                self.playlist_end_spin.setValue(0)
        finally:
            self.playlist_start_spin.blockSignals(False)
            self.playlist_end_spin.blockSignals(False)
        self._update_playlist_summary()

    def _playlist_start_changed(self, start: int) -> None:
        if not self._analyzed_playlist_count:
            return
        maximum = min(9999, self._analyzed_playlist_count)
        self.playlist_end_spin.setRange(start, maximum)
        if self.playlist_end_spin.value() < start:
            self.playlist_end_spin.setValue(start)

    def _open_episode_picker(self) -> None:
        if not self._analyzed_playlist_entries:
            self.task_status.setText("请先解析合集链接以读取各集标题")
            return
        dialog = EpisodePickerDialog(
            self._analyzed_playlist_entries,
            selected_items=self._selected_playlist_items,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._selected_playlist_items = dialog.selected_items_spec()
        if not self.playlist_checkbox.isChecked():
            self.playlist_checkbox.blockSignals(True)
            self.playlist_checkbox.setChecked(True)
            self.playlist_checkbox.blockSignals(False)
        self._update_playlist_summary()
        chosen_count = len(dialog.selected_indices())
        total_count = len(self._analyzed_playlist_entries)
        self.task_status.setText(
            f"已选择 {chosen_count}/{total_count} 集准备下载，点击“立即下载”或“加入队列”即可开始"
        )

    def _sync_post_download_buttons(self, *, show_force_redownload: bool = False) -> None:
        playable = next(
            (
                candidate
                for candidate in reversed(self._last_output_files)
                if candidate.is_file()
            ),
            None,
        )
        if playable is not None:
            is_audio = playable.suffix.lower() in {".mp3", ".m4a", ".opus", ".wav", ".flac"}
            self.play_file_button.setText("播放音频" if is_audio else "播放视频")
            self.play_file_button.show()
        else:
            self.play_file_button.hide()
        self.force_redownload_button.setVisible(show_force_redownload)

    def _play_latest_file(self) -> None:
        playable = next(
            (
                candidate
                for candidate in reversed(self._last_output_files)
                if candidate.is_file()
            ),
            None,
        )
        if playable is None or not play_media_file(playable):
            self._open_output_dir()

    def _force_redownload_last(self) -> None:
        if self._last_skipped_url and not self.url_edit.text().strip():
            self.url_edit.setText(self._last_skipped_url)
        self.force_redownload_button.hide()
        self._download(force_no_archive=True)

    def _record_direct_session_item(
        self,
        title: str,
        status: str,
        target_path: Path | None,
    ) -> None:
        item_id = f"direct-{len(self._direct_session_items) + 1}"
        self._direct_session_items.append((item_id, title, status, target_path))
        self._direct_session_items = self._direct_session_items[-50:]
        self._refresh_session_table()

    def _refresh_session_table(self) -> None:
        queue_tasks = self.download_queue.tasks
        rows: list[tuple[str, str, str, str, Path | None]] = []
        for task in queue_tasks:
            prog = (
                "100%"
                if task.status == "success"
                else ("—" if task.progress is None else f"{task.progress:.1f}%")
            )
            q_target: Path | None = (
                Path(task.output_files[-1])
                if task.output_files
                else task.options.output_dir
            )
            rows.append((task.id, task.title, task.status, prog, q_target))
        for item_id, title, status, d_target in reversed(self._direct_session_items):
            prog = "100%" if status == "success" else "—"
            rows.append((item_id, title, status, prog, d_target))

        has_rows = len(rows) > 0
        self.session_empty_state.setVisible(not has_rows)
        self.session_empty_label.setVisible(not has_rows)
        self.session_table.setVisible(has_rows)
        self.session_table.setRowCount(len(rows))
        for row_idx, (row_id, title, status, prog, row_target) in enumerate(rows):
            title_item = QTableWidgetItem(title)
            title_item.setData(Qt.ItemDataRole.UserRole, row_id)
            title_item.setData(
                Qt.ItemDataRole.UserRole + 1,
                str(row_target) if row_target else "",
            )
            if row_target:
                title_item.setToolTip(f"双击打开：{row_target}")
            status_item = QTableWidgetItem(STATUS_TEXT.get(status, status))
            _style_status_item(status_item, status)
            prog_item = QTableWidgetItem(prog)
            prog_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.session_table.setItem(row_idx, 0, title_item)
            self.session_table.setItem(row_idx, 1, status_item)
            self.session_table.setItem(row_idx, 2, prog_item)

    def _update_session_progress(self, task_id: str, progress: float | None) -> None:
        for row in range(self.session_table.rowCount()):
            item = self.session_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == task_id:
                cell = self.session_table.item(row, 2)
                text = "—" if progress is None else f"{progress:.1f}%"
                if cell is not None:
                    cell.setText(text)
                break

    def _update_session_title(self, task_id: str, title: str) -> None:
        for row in range(self.session_table.rowCount()):
            item = self.session_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == task_id:
                item.setText(title)
                break

    def _activate_session_row(self, *_args: object) -> None:
        row = self.session_table.currentRow()
        item = self.session_table.item(row, 0) if row >= 0 else None
        if not item:
            return
        raw_path = str(item.data(Qt.ItemDataRole.UserRole + 1) or "").strip()
        if not raw_path:
            return
        target = Path(raw_path)
        if target.is_file():
            if not play_media_file(target):
                reveal_file_in_explorer(target)
        elif target.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _cookie_combo_activated(self, _index: int) -> None:
        if self._selected_cookie_source() != "file":
            return
        current = self._custom_cookie_file.strip()
        if not current or not Path(current).expanduser().is_file():
            self._choose_cookie_file()

    def _choose_cookie_file(self) -> bool:
        initial_dir = (
            str(Path(self._custom_cookie_file).expanduser().parent)
            if self._custom_cookie_file.strip()
            else str(Path.home())
        )
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "导入本地 Netscape 格式 cookies.txt",
            initial_dir,
            "Cookie 文件 (*.txt);;所有文件 (*.*)",
        )
        if not selected:
            self._cookie_source_changed()
            return False
        try:
            validated = validate_custom_cookie_file(Path(selected))
        except OptionValidationError as exc:
            self._show_warning(str(exc))
            self._cookie_source_changed()
            return False
        self._custom_cookie_file = str(validated)
        self.settings_store.set_custom_cookie_file(self._custom_cookie_file)
        file_index = self.cookie_combo.findData("file")
        if file_index >= 0 and self.cookie_combo.currentIndex() != file_index:
            self.cookie_combo.setCurrentIndex(file_index)
        self._refresh_custom_cookie_item()
        self._cookie_source_changed()
        return True

    def _refresh_custom_cookie_item(self) -> None:
        index = self.cookie_combo.findData("file")
        if index < 0:
            return
        raw_path = self._custom_cookie_file.strip()
        cookie_path = Path(raw_path).expanduser() if raw_path else None
        if cookie_path and cookie_path.is_file():
            resolved = cookie_path.resolve()
            self.cookie_combo.setItemText(
                index,
                f"导入本地 cookies.txt（{resolved.name}）",
            )
            self.cookie_combo.setItemData(
                index,
                f"已选择本地 Cookie 文件：{resolved}",
                Qt.ItemDataRole.ToolTipRole,
            )
        else:
            self.cookie_combo.setItemText(index, "导入本地 cookies.txt")
            self.cookie_combo.setItemData(
                index,
                "选择通过浏览器扩展导出的 Netscape 格式 cookies.txt",
                Qt.ItemDataRole.ToolTipRole,
            )

    def _cookie_source_changed(self, _index: int | None = None) -> None:
        source = self._selected_cookie_source()
        builtin_selected = source == "builtin"
        file_selected = source == "file"
        self.choose_cookie_file_button.setVisible(file_selected)
        self.verify_douyin_button.setVisible(not file_selected)
        self.clear_douyin_button.setVisible(not file_selected)
        self.verify_douyin_button.setEnabled(builtin_selected)
        self.clear_douyin_button.setEnabled(builtin_selected)
        if builtin_selected and self._douyin_session:
            self._update_douyin_cookie_status(self._douyin_session.cookie_count)
        elif builtin_selected:
            self._set_douyin_auth_state(self._douyin_auth_state, 0)
        elif file_selected:
            self._refresh_custom_cookie_item()
            raw_path = self._custom_cookie_file.strip()
            cookie_path = Path(raw_path).expanduser() if raw_path else None
            if cookie_path and cookie_path.is_file():
                self._set_auth_status(
                    f"已就绪 · 将使用本地 Cookie：{cookie_path.name}",
                    "success",
                )
            else:
                self._set_auth_status(
                    "尚未选择文件 · 请点击右侧“选择文件”导入 cookies.txt",
                    "warning",
                )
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
            "清除内置网页登录状态",
            "这会立即清除内置验证窗口保存的所有站点登录状态与 Cookie，无需重启软件。是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._ensure_douyin_session().clear_login_data(schedule_disk_purge=False)
        except RuntimeError as exc:
            self._show_warning(str(exc))
            return
        self._set_douyin_auth_state("unverified", 0)
        self._set_auth_status("内置登录状态与 Cookie 已立即清除", "ready")
        self._append_log("已立即清除内置验证窗口的 Cookie 与缓存数据。")
        self.statusBar().showMessage("内置网页登录状态已清除", 3000)

    def _update_douyin_cookie_status(self, count: int) -> None:
        if count <= 0:
            self._set_douyin_auth_state("unverified", 0)
        elif self._douyin_auth_state in {"verified", "expired"}:
            self._set_douyin_auth_state(self._douyin_auth_state, count)
        else:
            self._set_douyin_auth_state("session_ready", count)

    def _set_douyin_auth_state(self, state: str, count: int | None = None) -> None:
        if state not in {"unverified", "session_ready", "verified", "expired"}:
            raise ValueError(f"未知的内置验证状态：{state}")
        self._douyin_auth_state = state
        index = self.cookie_combo.findData("builtin")
        if index < 0:
            return
        cookie_count = max(0, int(count or 0))
        sites_note = ""
        if self._douyin_session and cookie_count > 0:
            labels = self._douyin_session.verified_site_labels()
            if labels:
                sites_note = f"（{'/'.join(labels)}）"
        presentation = {
            "unverified": (
                "智能内置验证（推荐）",
                "支持抖音验证、B站扫码解锁高清、小红书、快手与 YouTube 登录",
                "按需启用 · 抖音自动弹窗验证，B站等可点下方“打开验证”扫码解锁高清",
                "ready",
            ),
            "session_ready": (
                f"智能内置验证（待校验）{sites_note}",
                f"已获取 {cookie_count} 条站点 Cookie；等待 yt-dlp 校验",
                f"已获取 {cookie_count} 条 Cookie{sites_note} · 等待 yt-dlp 校验",
                "warning",
            ),
            "verified": (
                f"智能内置验证（验证成功）{sites_note}",
                f"yt-dlp 已确认当前会话可用；已保存 {cookie_count} 条隔离 Cookie",
                f"yt-dlp 已确认验证成功{sites_note} · 已保存 {cookie_count} 条 Cookie",
                "success",
            ),
            "expired": (
                "智能内置验证（已失效）",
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

    def _mark_builtin_douyin_verified(
        self,
        url: str,
        cookie_source: str | None = None,
    ) -> None:
        effective_source = (
            self._selected_cookie_source()
            if cookie_source is None
            else cookie_source
        )
        site = match_builtin_site(url)
        if effective_source != "builtin" or site is None:
            return
        if not site.requires_initial_cookie and (
            self._douyin_session is None
            or self._douyin_session.site_cookie_count(url) == 0
        ):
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
        if self._any_runner_busy:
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

    def _cleanup_cookie_file(self, purpose: str | None = None) -> None:
        targets: tuple[str, ...] = (
            ("analysis", "download") if purpose is None else (purpose,)
        )
        for target in targets:
            if target == "analysis":
                path = self._analysis_cookie_file
                self._analysis_cookie_file = None
            else:
                path = self._download_cookie_file
                self._download_cookie_file = None
            if not path:
                continue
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
        self.settings_store.set_auto_update_ytdlp(enabled)
        if enabled:
            QTimer.singleShot(0, self._auto_check_ytdlp_update)

    def _auto_check_ytdlp_update(self) -> None:
        if self._closed or not self.auto_update_action.isChecked():
            return
        last_check = self.settings_store.last_ytdlp_update_check()
        if int(time.time()) - last_check < 6 * 60 * 60:
            return
        self._check_ytdlp_update(manual=False)

    def _check_ytdlp_update(self, *, manual: bool) -> None:
        if (
            self.ytdlp_updater.running
            or self.app_updater.running
            or self.dependency_installer.running
        ):
            if manual:
                self.statusBar().showMessage("后台更新或依赖补齐任务正在进行")
            return
        self._update_was_manual = manual
        self.settings_store.set_last_ytdlp_update_check(int(time.time()))
        self.ytdlp_updater.check(self.toolchain.yt_dlp, proxy=self._proxy)

    def _update_started(self) -> None:
        self.update_menu_button.setEnabled(False)
        self.update_menu_button.setText("检查中…")
        self.update_menu_button.setToolTip("正在连接 yt-dlp 官方发布页")
        self.statusBar().showMessage("正在检查 yt-dlp 更新…")

    def _update_finished(self, result: UpdateResult) -> None:
        self.update_menu_button.setEnabled(True)
        self.update_menu_button.setText("更新")
        self.update_menu_button.setToolTip("管理运行依赖、yt-dlp 与主程序更新")

        if result.status == "cancelled":
            self.statusBar().showMessage(result.message or "已取消更新检查", 4000)
            return

        if result.status == "error":
            message = f"yt-dlp 更新检查失败：{result.message}"
            self._append_log(message)
            self.statusBar().showMessage("yt-dlp 更新检查失败", 5000)
            if self._update_was_manual:
                self._show_warning(message)
            return

        if result.status == "updated":
            if self._any_runner_busy:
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
        self.analysis_runner.toolchain = self.toolchain
        self.runner.toolchain = self.toolchain
        self._refresh_dependency_text()

    def _prompt_missing_ffmpeg_install(self) -> bool:
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle("检测到缺少 FFmpeg")
        dialog.setText("当前所选格式、字幕或媒体信息嵌入需要 FFmpeg 与 ffprobe。")
        dialog.setInformativeText(
            "是否立即从官方 GitHub 发布源自动下载并补充缺失依赖（校验 SHA-256）？\n"
            "选择“暂不补充”则需将输出格式改为“自动”且不下载字幕、不嵌入媒体信息。"
        )
        install_button = dialog.addButton(
            "立即自动补充",
            QMessageBox.ButtonRole.AcceptRole,
        )
        later_button = dialog.addButton(
            "暂不补充",
            QMessageBox.ButtonRole.RejectRole,
        )
        dialog.setDefaultButton(install_button)
        dialog.setEscapeButton(later_button)
        dialog.exec()
        return dialog.clickedButton() is install_button

    def _auto_deps_toggled(self, enabled: bool) -> None:
        self.settings_store.set_auto_install_dependencies(enabled)
        if enabled:
            self.settings_store.set_last_dependency_check(0)
            QTimer.singleShot(0, self._auto_check_dependencies)

    def _auto_check_dependencies(self) -> None:
        if self._closed or not self.auto_install_deps_action.isChecked():
            return
        if not missing_dependencies(self.toolchain):
            return
        last_check = self.settings_store.last_dependency_check()
        if int(time.time()) - last_check < 30 * 60:
            return
        self._check_dependencies(manual=False)

    def _check_dependencies(self, *, manual: bool) -> None:
        if not self._any_runner_busy:
            self._apply_updated_toolchain()
        if (
            self.dependency_installer.running
            or self.ytdlp_updater.running
            or self.app_updater.running
        ):
            if manual:
                self.statusBar().showMessage("后台更新或依赖补齐任务正在进行")
            return
        missing = missing_dependencies(self.toolchain)
        if not missing:
            self.statusBar().showMessage("运行依赖均已就绪", 4000)
            if manual:
                QMessageBox.information(
                    self,
                    "运行环境已就绪",
                    "当前 yt-dlp、FFmpeg 与 Deno 均已就绪，无需补充。",
                )
            return
        self._deps_install_was_manual = manual
        self.settings_store.set_last_dependency_check(int(time.time()))
        self.dependency_installer.install_missing(
            self.toolchain,
            proxy=self._proxy,
        )

    def _dependency_install_started(self, targets: tuple[str, ...]) -> None:
        self._dependency_install_active = True
        names = "、".join(dependency_display_name(item) for item in targets) or "运行依赖"
        self.update_menu_button.setEnabled(False)
        self.update_menu_button.setText("补齐中…")
        self.update_menu_button.setToolTip(f"正在自动下载并校验：{names}")
        self._append_log(f"正在自动补充缺失依赖：{names}")
        self._refresh_controls_state()
        if not self.runner.busy and not self._app_update_download_active:
            self._set_progress_state("")
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setFormat(f"正在准备补充 {names}…")
            self.task_status.setText(f"正在从官方源下载并校验缺失依赖：{names}")
        else:
            self.statusBar().showMessage(f"正在后台补充依赖：{names}")

    def _dependency_install_progress(
        self,
        component: str,
        step_index: int,
        step_total: int,
        downloaded: int,
        total: int,
    ) -> None:
        if self.runner.busy or self._app_update_download_active:
            return
        label = dependency_display_name(component)
        prefix = f"（{step_index}/{step_total}）" if step_total > 1 else ""
        self._set_progress_state("")
        if total > 0 and downloaded > 0:
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(min(1000, round(downloaded * 1000 / total)))
            self.progress_bar.setFormat(
                f"补充 {label} {downloaded * 100 / total:.1f}%"
            )
            self.task_status.setText(
                f"正在补充依赖{prefix} {label}：{self._format_bytes(downloaded)} / {self._format_bytes(total)}"
            )
        elif downloaded > 0:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setFormat(f"补充 {label}…")
            self.task_status.setText(
                f"正在补充依赖{prefix} {label}：{self._format_bytes(downloaded)}"
            )
        else:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setFormat(f"正在获取 {label}…")
            self.task_status.setText(f"正在连接官方发布源获取{prefix} {label}…")

    def _dependency_component_installed(self, component: str) -> None:
        self._append_log(
            f"依赖组件已安装并通过校验：{dependency_display_name(component)}"
        )
        if self._any_runner_busy:
            self._pending_toolchain_refresh = True
        else:
            self._apply_updated_toolchain()

    def _dependency_install_finished(self, result: DependencyInstallResult) -> None:
        self._dependency_install_active = False
        self.update_menu_button.setEnabled(True)
        self.update_menu_button.setText("更新")
        self.update_menu_button.setToolTip("管理运行依赖、yt-dlp 与主程序更新")
        if result.installed:
            if self._any_runner_busy:
                self._pending_toolchain_refresh = True
            else:
                self._apply_updated_toolchain()
        self._refresh_controls_state()
        if self._queue_active:
            QTimer.singleShot(0, self._start_next_queue)

        idle_ui = not self.runner.busy and not self._app_update_download_active
        if result.status == "cancelled":
            self.settings_store.set_last_dependency_check(0)
            if idle_ui:
                self._set_progress_state("")
                self.progress_bar.setRange(0, 1000)
                self.progress_bar.setValue(0)
                self.progress_bar.setFormat("已取消补齐")
                self.task_status.setText(result.message or "已取消依赖补充")
            self.statusBar().showMessage(result.message or "已取消依赖补充", 4000)
            return

        if result.status in {"error", "partial"}:
            self._append_log(result.message)
            if idle_ui:
                self._set_progress_state("error")
                self.progress_bar.setRange(0, 1000)
                self.progress_bar.setValue(0)
                self.progress_bar.setFormat(
                    "部分依赖失败" if result.status == "partial" else "依赖补齐失败"
                )
                self.task_status.setText(result.message)
            self.statusBar().showMessage("部分或全部依赖补充失败", 6000)
            if self._deps_install_was_manual:
                self._show_warning(result.message)
            return

        if result.status == "installed":
            self._append_log(result.message)
            if idle_ui:
                self._set_progress_state("success")
                self.progress_bar.setRange(0, 1000)
                self.progress_bar.setValue(1000)
                self.progress_bar.setFormat("环境已就绪")
                self.task_status.setText(result.message)
            self.statusBar().showMessage(result.message, 8000)
            if self._deps_install_was_manual:
                QMessageBox.information(self, "依赖补充完成", result.message)
            return

        self.statusBar().showMessage(result.message, 5000)
        if self._deps_install_was_manual:
            QMessageBox.information(self, "运行环境已就绪", result.message)

    def _auto_app_update_toggled(self, enabled: bool) -> None:
        self.settings_store.set_auto_update_app(enabled)
        if enabled:
            QTimer.singleShot(0, self._auto_check_app_update)

    def _auto_check_app_update(self) -> None:
        if self._closed or not self.auto_update_app_action.isChecked():
            return
        last_check = self.settings_store.last_app_update_check()
        if int(time.time()) - last_check < 12 * 60 * 60:
            return
        self._check_app_update(manual=False)

    def _check_app_update(self, *, manual: bool) -> None:
        if (
            self.app_updater.running
            or self.ytdlp_updater.running
            or self.dependency_installer.running
        ):
            if manual:
                self.statusBar().showMessage("后台更新或依赖补齐任务正在进行")
            return
        self._app_update_was_manual = manual
        self.settings_store.set_last_app_update_check(int(time.time()))
        self.app_updater.check(proxy=self._proxy)

    def _app_update_started(self) -> None:
        self.update_menu_button.setEnabled(False)
        self.update_menu_button.setText("检查中…")
        self.statusBar().showMessage("正在检查软件新版本…")

    def _app_update_finished(self, result: AppUpdateResult) -> None:
        self.update_menu_button.setEnabled(True)
        self.update_menu_button.setText("更新")
        if result.status == "cancelled":
            self.statusBar().showMessage(result.message or "已取消软件更新检查", 4000)
            return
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
            if self._any_runner_busy:
                self._show_warning("请等待当前任务结束后再更新软件。")
                return
            self.app_updater.download(result, proxy=self._proxy)

    def _app_download_started(self) -> None:
        self._app_update_download_active = True
        self._refresh_controls_state()
        self._set_progress_state("")
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFormat("正在下载软件更新…")
        self.task_status.setText("正在从 GitHub 下载并校验软件更新包")

    def _app_download_progress(self, downloaded: int, total: int) -> None:
        self._set_progress_state("")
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
        self._refresh_controls_state()
        if self._queue_active:
            QTimer.singleShot(0, self._start_next_queue)
        if result.status == "cancelled":
            self._set_progress_state("")
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("已取消更新")
            self.task_status.setText(result.message or "已取消软件更新下载")
            return
        if result.status == "error" or not result.downloaded_path:
            self._set_progress_state("error")
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("更新下载失败")
            self.task_status.setText("软件更新下载或校验失败")
            self._show_warning(result.message)
            return

        self._set_progress_state("success")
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
            recent_file = next(
                (
                    candidate
                    for candidate in reversed(self._last_output_files)
                    if candidate.exists() and candidate.is_relative_to(directory)
                ),
                None,
            )
            if recent_file is not None and reveal_file_in_explorer(recent_file):
                return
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

    def _notify_background_completion(self, title: str) -> None:
        if not self.isVisible() or (not self.isMinimized() and self.isActiveWindow()):
            return
        QApplication.alert(self, 0)
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if self._tray_icon is None:
            icon = self.windowIcon()
            if icon.isNull():
                icon = QIcon(str(asset_path("app-icon.ico")))
            tray = QSystemTrayIcon(icon, self)
            tray.setToolTip("视频下载器")
            tray.show()
            self._tray_icon = tray
        if self._tray_icon.supportsMessages():
            self._tray_icon.showMessage(
                "下载完成",
                title,
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )

    def _show_warning(self, message: str) -> None:
        QMessageBox.warning(self, "无法继续", message)

    def _show_error(self, message: str) -> None:
        diagnosis = diagnose_user_friendly_error(message)
        if diagnosis is None:
            QMessageBox.critical(self, "任务失败", message)
            return

        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle(diagnosis.title)
        dialog.setText(diagnosis.title)
        dialog.setInformativeText(diagnosis.summary)
        dialog.setDetailedText(message)
        action_btn: QPushButton | None = None
        if diagnosis.action and diagnosis.action_label:
            action_btn = dialog.addButton(
                diagnosis.action_label,
                QMessageBox.ButtonRole.AcceptRole,
            )
        close_btn = dialog.addButton("知道了", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(action_btn or close_btn)
        dialog.setEscapeButton(close_btn)
        dialog.exec()

        if action_btn is not None and dialog.clickedButton() is action_btn:
            if diagnosis.action == "open_settings":
                self._show_settings_dialog()
            elif diagnosis.action == "open_auth":
                if WEBENGINE_AVAILABLE:
                    builtin_idx = self.cookie_combo.findData("builtin")
                    if builtin_idx >= 0:
                        self.cookie_combo.setCurrentIndex(builtin_idx)
                    self._open_douyin_auth()
                else:
                    self._focus_cookie_combo()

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
            "清除状态并重新验证",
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
            try:
                self._ensure_douyin_session().clear_login_data(schedule_disk_purge=False)
            except RuntimeError as exc:
                self._show_warning(str(exc))
                return
            self._set_douyin_auth_state("unverified", 0)
            self._verify_and_retry(retry)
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
        if self._any_runner_busy:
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
            self._queue_active = False
            self.analysis_runner.shutdown()
            self.runner.shutdown()
        self._closed = True
        self.app_updater.cancel()
        self.ytdlp_updater.cancel()
        self.dependency_installer.cancel()
        self.thumbnail_loader.cancel()
        self._cleanup_cookie_file()
        if self._douyin_session:
            self._douyin_session.shutdown()
        if self._tray_icon:
            self._tray_icon.hide()
        event.accept()
