from __future__ import annotations

import contextlib
import os
import re
import subprocess
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from threading import Thread

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .app_paths import asset_path
from .history import HistoryEntry, HistoryStore
from .models import (
    OptionValidationError,
    PlaylistEntry,
    validate_playlist_items,
    validate_proxy_url,
    validate_web_url,
)
from .network import check_proxy_connectivity
from .task_queue import DownloadQueue, QueueTask

STATUS_TEXT = {
    "pending": "等待中",
    "running": "下载中",
    "waiting_retry": "等待重试",
    "success": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
}

STATUS_COLORS = {
    "pending": "#86868B",
    "running": "#007AFF",
    "waiting_retry": "#B25000",
    "success": "#1D7A39",
    "failed": "#D70015",
    "cancelled": "#86868B",
}

_INLINE_URL_PATTERN = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


def _extract_line_url(line: str) -> str:
    cleaned = line.strip()
    if not cleaned:
        return ""
    try:
        return validate_web_url(cleaned)
    except OptionValidationError:
        pass
    for match in _INLINE_URL_PATTERN.finditer(cleaned):
        token = match.group(0).rstrip(".,;:!?)'\"）】》]")
        try:
            return validate_web_url(token)
        except OptionValidationError:
            continue
    return cleaned


def _style_status_item(item: QTableWidgetItem, status: str) -> None:
    color = STATUS_COLORS.get(status)
    if color:
        item.setForeground(QColor(color))
    font = QFont()
    font.setWeight(QFont.Weight.DemiBold)
    item.setFont(font)
    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)


def _align_dialog_table_headers(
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


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class BatchAddDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("批量添加下载任务")
        self.resize(700, 480)
        self.setMinimumSize(540, 380)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        header_card = QFrame()
        header_card.setObjectName("dialogCard")
        header_layout = QVBoxLayout(header_card)
        header_layout.setContentsMargins(16, 13, 16, 13)
        header_layout.setSpacing(5)
        top_row = QHBoxLayout()
        heading = QLabel("每行粘贴一个视频或播放列表链接")
        heading.setObjectName("sectionTitle")
        self.count_badge = QLabel("已识别 0 个条目")
        self.count_badge.setObjectName("statusPill")
        top_row.addWidget(heading)
        top_row.addStretch(1)
        top_row.addWidget(self.count_badge)
        hint = QLabel("支持直接粘贴含链接的分享文本；所有链接会继承当前主窗口设置并按顺序加入队列。")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        header_layout.addLayout(top_row)
        header_layout.addWidget(hint)
        root.addWidget(header_card)

        self.url_input = QPlainTextEdit()
        self.url_input.setObjectName("batchUrlInput")
        self.url_input.setPlaceholderText(
            "https://www.youtube.com/watch?v=example1\n"
            "https://www.bilibili.com/video/BV1xx411c7mD"
        )
        self.url_input.textChanged.connect(self._update_count)
        root.addWidget(self.url_input, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        paste_button = QPushButton("从剪贴板粘贴")
        paste_button.setObjectName("secondaryButton")
        paste_button.clicked.connect(self._paste_clipboard)
        clear_button = QPushButton("清空")
        clear_button.setObjectName("secondaryButton")
        clear_button.clicked.connect(self.url_input.clear)
        actions.addWidget(paste_button)
        actions.addWidget(clear_button)
        actions.addStretch(1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Ok
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setText("加入队列")
        ok_button.setObjectName("primaryButton")
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel_button.setText("取消")
        cancel_button.setObjectName("secondaryButton")
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        actions.addWidget(buttons)
        root.addLayout(actions)

    def _paste_clipboard(self) -> None:
        clip = QApplication.clipboard().text().strip()
        if not clip:
            return
        existing = self.url_input.toPlainText().strip()
        self.url_input.setPlainText(f"{existing}\n{clip}" if existing else clip)

    def _update_count(self) -> None:
        count = len(self.urls())
        self.count_badge.setText(f"已识别 {count} 个条目")
        self.count_badge.setProperty("state", "ready" if count else "")
        _repolish(self.count_badge)

    def urls(self) -> tuple[str, ...]:
        seen: set[str] = set()
        urls: list[str] = []
        for raw_line in self.url_input.toPlainText().splitlines():
            extracted = _extract_line_url(raw_line)
            if extracted and extracted not in seen:
                seen.add(extracted)
                urls.append(extracted)
        return tuple(urls)

    def _accept_if_valid(self) -> None:
        if not self.urls():
            QMessageBox.warning(self, "没有链接", "请至少输入一个视频页面地址。")
            return
        self.accept()


def format_playlist_items(indices: Sequence[int]) -> str:
    """Compress sorted positive episode indices into a compact yt-dlp spec like '1-3,5,8-10'."""

    unique = sorted({int(i) for i in indices if int(i) > 0})
    if not unique:
        return ""
    ranges: list[str] = []
    start = prev = unique[0]
    for current in unique[1:]:
        if current == prev + 1:
            prev = current
        else:
            ranges.append(f"{start}-{prev}" if start != prev else f"{start}")
            start = prev = current
    ranges.append(f"{start}-{prev}" if start != prev else f"{start}")
    return ",".join(ranges)


def parse_playlist_items_set(spec: str | None, all_indices: Sequence[int]) -> set[int]:
    """Expand a playlist_items spec back into a set of indices (defaulting to all)."""

    available = {int(i) for i in all_indices}
    validated = validate_playlist_items(spec)
    if not validated:
        return set(available)
    chosen: set[int] = set()
    for token in validated.split(","):
        if "-" in token:
            s_str, e_str = token.split("-", 1)
            for idx in range(int(s_str), int(e_str) + 1):
                if idx in available:
                    chosen.add(idx)
        else:
            idx = int(token)
            if idx in available:
                chosen.add(idx)
    return chosen or set(available)


class EpisodePickerDialog(QDialog):
    def __init__(
        self,
        entries: Sequence[PlaylistEntry],
        *,
        selected_items: str | None = None,
        playlist_title: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._entries = tuple(entries)
        all_indices = [entry.index for entry in self._entries]
        self._checked_indices = parse_playlist_items_set(selected_items, all_indices)
        self._updating_checks = False

        self.setWindowTitle("选择要下载的集数")
        self.resize(720, 540)
        self.setMinimumSize(560, 420)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        header_card = QFrame()
        header_card.setObjectName("dialogCard")
        header_layout = QVBoxLayout(header_card)
        header_layout.setContentsMargins(16, 12, 16, 12)
        header_layout.setSpacing(6)
        top_row = QHBoxLayout()
        heading = QLabel(playlist_title.strip() or "勾选需要保存的视频集数")
        heading.setObjectName("sectionTitle")
        self.count_badge = QLabel()
        self.count_badge.setObjectName("statusPill")
        top_row.addWidget(heading, 1)
        top_row.addWidget(self.count_badge)
        header_layout.addLayout(top_row)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.addAction(
            QIcon(str(asset_path("icon-search.svg"))),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_edit.setPlaceholderText("输入关键词快速筛选分集标题……")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumHeight(36)
        self.select_all_button = QPushButton("全选")
        self.select_all_button.setObjectName("secondaryButton")
        self.invert_button = QPushButton("反选")
        self.invert_button.setObjectName("secondaryButton")
        self.first_only_button = QPushButton("仅第 1 集")
        self.first_only_button.setObjectName("secondaryButton")
        filter_row.addWidget(self.search_edit, 1)
        filter_row.addWidget(self.select_all_button)
        filter_row.addWidget(self.invert_button)
        filter_row.addWidget(self.first_only_button)
        header_layout.addLayout(filter_row)
        root.addWidget(header_card)

        self.table = QTableWidget(len(self._entries), 3)
        self.table.setHorizontalHeaderLabels(("集数", "分集标题", "时长"))
        _align_dialog_table_headers(self.table, centered_columns=(2,))
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
        )
        root.addWidget(self.table, 1)

        footer = QHBoxLayout()
        hint = QLabel("点击任意行即可勾选或取消勾选。")
        hint.setObjectName("muted")
        footer.addWidget(hint, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setText("确认选集")
        ok_button.setObjectName("primaryButton")
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel_button.setText("取消")
        cancel_button.setObjectName("secondaryButton")
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        root.addLayout(footer)

        self._populate_rows()
        self.search_edit.textChanged.connect(self._apply_filter)
        self.select_all_button.clicked.connect(self._select_all_visible)
        self.invert_button.clicked.connect(self._invert_visible)
        self.first_only_button.clicked.connect(self._select_first_only)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.cellClicked.connect(self._on_cell_clicked)
        self._update_badge()

    @staticmethod
    def _format_duration(seconds: float | None) -> str:
        if seconds is None:
            return "—"
        total = max(0, int(seconds))
        hours, remainder = divmod(total, 3600)
        minutes, secs = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"

    def _populate_rows(self) -> None:
        self._updating_checks = True
        try:
            for row, entry in enumerate(self._entries):
                check_item = QTableWidgetItem(f"P{entry.index}")
                check_item.setData(Qt.ItemDataRole.UserRole, entry.index)
                check_item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsUserCheckable
                )
                check_item.setCheckState(
                    Qt.CheckState.Checked
                    if entry.index in self._checked_indices
                    else Qt.CheckState.Unchecked
                )
                title_item = QTableWidgetItem(entry.title)
                title_item.setToolTip(entry.title)
                dur_item = QTableWidgetItem(self._format_duration(entry.duration))
                dur_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, 0, check_item)
                self.table.setItem(row, 1, title_item)
                self.table.setItem(row, 2, dur_item)
        finally:
            self._updating_checks = False

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_checks or item.column() != 0:
            return
        idx = int(item.data(Qt.ItemDataRole.UserRole))
        if item.checkState() == Qt.CheckState.Checked:
            self._checked_indices.add(idx)
        else:
            self._checked_indices.discard(idx)
        self._update_badge()

    def _on_cell_clicked(self, row: int, column: int) -> None:
        if column == 0:
            return
        item = self.table.item(row, 0)
        if item is None:
            return
        next_state = (
            Qt.CheckState.Unchecked
            if item.checkState() == Qt.CheckState.Checked
            else Qt.CheckState.Checked
        )
        item.setCheckState(next_state)

    def _apply_filter(self, keyword: str) -> None:
        needle = keyword.strip().casefold()
        for row, entry in enumerate(self._entries):
            visible = (
                not needle
                or needle in entry.title.casefold()
                or needle in f"p{entry.index}"
            )
            self.table.setRowHidden(row, not visible)

    def _select_all_visible(self) -> None:
        self._updating_checks = True
        try:
            for row in range(self.table.rowCount()):
                if self.table.isRowHidden(row):
                    continue
                item = self.table.item(row, 0)
                if item is not None:
                    item.setCheckState(Qt.CheckState.Checked)
                    self._checked_indices.add(int(item.data(Qt.ItemDataRole.UserRole)))
        finally:
            self._updating_checks = False
        self._update_badge()

    def _invert_visible(self) -> None:
        self._updating_checks = True
        try:
            for row in range(self.table.rowCount()):
                if self.table.isRowHidden(row):
                    continue
                item = self.table.item(row, 0)
                if item is None:
                    continue
                idx = int(item.data(Qt.ItemDataRole.UserRole))
                if item.checkState() == Qt.CheckState.Checked:
                    item.setCheckState(Qt.CheckState.Unchecked)
                    self._checked_indices.discard(idx)
                else:
                    item.setCheckState(Qt.CheckState.Checked)
                    self._checked_indices.add(idx)
        finally:
            self._updating_checks = False
        self._update_badge()

    def _select_first_only(self) -> None:
        if not self._entries:
            return
        first_idx = self._entries[0].index
        self._checked_indices = {first_idx}
        self._updating_checks = True
        try:
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is not None:
                    idx = int(item.data(Qt.ItemDataRole.UserRole))
                    item.setCheckState(
                        Qt.CheckState.Checked
                        if idx == first_idx
                        else Qt.CheckState.Unchecked
                    )
        finally:
            self._updating_checks = False
        self._update_badge()

    def _update_badge(self) -> None:
        checked = len(self._checked_indices)
        total = len(self._entries)
        self.count_badge.setText(f"已选 {checked} / {total} 集")
        self.count_badge.setProperty("state", "ready" if checked else "error")
        _repolish(self.count_badge)

    def selected_indices(self) -> tuple[int, ...]:
        return tuple(sorted(self._checked_indices))

    def selected_items_spec(self) -> str | None:
        all_indices = {entry.index for entry in self._entries}
        if not self._checked_indices or self._checked_indices == all_indices:
            return None
        return format_playlist_items(tuple(self._checked_indices))

    def _accept_if_valid(self) -> None:
        if not self._checked_indices:
            QMessageBox.warning(self, "未选择集数", "请至少勾选 1 集需要下载的视频。")
            return
        self.accept()


class QueueDialog(QDialog):
    batch_requested = Signal()
    start_requested = Signal()
    cancel_requested = Signal(str)

    def __init__(self, queue: DownloadQueue, parent=None) -> None:
        super().__init__(parent)
        self.queue = queue
        self.setWindowTitle("下载任务队列")
        self.resize(880, 580)
        self.setMinimumSize(700, 450)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        header_card = QFrame()
        header_card.setObjectName("dialogCard")
        header_layout = QVBoxLayout(header_card)
        header_layout.setContentsMargins(16, 13, 16, 13)
        header_layout.setSpacing(4)
        header_top = QHBoxLayout()
        heading = QLabel("下载任务队列")
        heading.setObjectName("sectionTitle")
        self.summary_label = QLabel()
        self.summary_label.setObjectName("statusPill")
        header_top.addWidget(heading)
        header_top.addStretch(1)
        header_top.addWidget(self.summary_label)
        subtitle = QLabel("队列状态实时自动保存；临时网络错误将按设置自动指数退避重试。")
        subtitle.setObjectName("muted")
        header_layout.addLayout(header_top)
        header_layout.addWidget(subtitle)
        root.addWidget(header_card)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("任务", "状态", "进度", "尝试次数"))
        _align_dialog_table_headers(self.table, centered_columns=(1, 2, 3))
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.doubleClicked.connect(self._open_selected_location)
        self.table.itemSelectionChanged.connect(self._sync_action_buttons)
        root.addWidget(self.table, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.batch_button = QPushButton("批量添加")
        self.batch_button.setObjectName("primaryButton")
        self.start_button = QPushButton("开始队列")
        self.start_button.setObjectName("secondaryButton")
        self.open_button = QPushButton("打开位置")
        self.open_button.setObjectName("secondaryButton")
        self.retry_button = QPushButton("重试")
        self.retry_button.setObjectName("secondaryButton")
        self.remove_button = QPushButton("移除")
        self.remove_button.setObjectName("secondaryButton")
        self.cancel_button = QPushButton("取消当前任务")
        self.cancel_button.setObjectName("dangerButton")
        self.clear_button = QPushButton("清理已结束")
        self.clear_button.setObjectName("secondaryButton")
        self.batch_button.clicked.connect(self.batch_requested)
        self.start_button.clicked.connect(self.start_requested)
        self.open_button.clicked.connect(self._open_selected_location)
        self.retry_button.clicked.connect(self._retry_selected)
        self.remove_button.clicked.connect(self._remove_selected)
        self.cancel_button.clicked.connect(self._cancel_selected)
        self.clear_button.clicked.connect(self.queue.clear_finished)
        for button in (
            self.batch_button,
            self.start_button,
            self.open_button,
            self.retry_button,
            self.remove_button,
            self.cancel_button,
            self.clear_button,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        close_button = QPushButton("关闭")
        close_button.setObjectName("secondaryButton")
        close_button.clicked.connect(self.accept)
        actions.addWidget(close_button)
        root.addLayout(actions)

        self._row_by_task_id: dict[str, int] = {}
        self.queue.changed.connect(self.refresh)
        self.queue.task_progress_changed.connect(self._update_task_progress)
        self.queue.task_title_changed.connect(self._update_task_title)
        self.finished.connect(self._disconnect_queue_signals)
        self.refresh()

    def _disconnect_queue_signals(self, *_args: object) -> None:
        for signal, slot in (
            (self.queue.changed, self.refresh),
            (self.queue.task_progress_changed, self._update_task_progress),
            (self.queue.task_title_changed, self._update_task_title),
        ):
            with contextlib.suppress(RuntimeError, TypeError):
                signal.disconnect(slot)

    def refresh(self) -> None:
        selected_id = self._selected_task_id()
        tasks = self.queue.tasks
        self._row_by_task_id.clear()
        self.table.setRowCount(len(tasks))
        selected_row = -1
        for row, task in enumerate(tasks):
            self._row_by_task_id[task.id] = row
            title_item = QTableWidgetItem(task.title)
            title_item.setData(Qt.ItemDataRole.UserRole, task.id)
            title_item.setToolTip(task.options.url)
            status_item = QTableWidgetItem(STATUS_TEXT.get(task.status, task.status))
            _style_status_item(status_item, task.status)
            progress_text = "—" if task.progress is None else f"{task.progress:.1f}%"
            progress_item = QTableWidgetItem(progress_text)
            progress_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            attempts_item = QTableWidgetItem(str(task.attempts))
            attempts_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            for column, item in enumerate(
                (title_item, status_item, progress_item, attempts_item)
            ):
                self.table.setItem(row, column, item)
            if task.error:
                status_item.setToolTip(task.error)
            if task.id == selected_id:
                selected_row = row
        if selected_row >= 0:
            self.table.selectRow(selected_row)
        pending = self.queue.pending_count
        self.summary_label.setText(f"共 {len(tasks)} 个任务 · {pending} 个未结束")
        self.summary_label.setProperty("state", "ready" if pending else "")
        _repolish(self.summary_label)
        self._sync_action_buttons()

    def _sync_action_buttons(self) -> None:
        tasks = self.queue.tasks
        selected = self._selected_task()
        self.start_button.setEnabled(self.queue.pending_count > 0)
        self.open_button.setEnabled(
            bool(selected and (selected.output_files or selected.options.output_dir))
        )
        self.retry_button.setEnabled(
            bool(selected and selected.status in {"failed", "cancelled"})
        )
        self.remove_button.setEnabled(
            bool(selected and selected.status != "running")
        )
        self.cancel_button.setEnabled(
            bool(
                selected
                and selected.status in {"running", "pending", "waiting_retry"}
            )
        )
        self.clear_button.setEnabled(
            any(task.status in {"success", "failed", "cancelled"} for task in tasks)
        )

    def _find_task_row(self, task_id: str) -> int:
        cached = self._row_by_task_id.get(task_id, -1)
        if 0 <= cached < self.table.rowCount():
            cached_item = self.table.item(cached, 0)
            if cached_item and cached_item.data(Qt.ItemDataRole.UserRole) == task_id:
                return cached
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == task_id:
                self._row_by_task_id[task_id] = row
                return row
        return -1

    def _update_task_progress(self, task_id: str, progress: float | None) -> None:
        row = self._find_task_row(task_id)
        if row < 0:
            return
        progress_text = "—" if progress is None else f"{progress:.1f}%"
        item = self.table.item(row, 2)
        if item is None:
            new_item = QTableWidgetItem(progress_text)
            new_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 2, new_item)
        else:
            item.setText(progress_text)

    def _update_task_title(self, task_id: str, title: str) -> None:
        row = self._find_task_row(task_id)
        if row < 0:
            return
        item = self.table.item(row, 0)
        if item is None:
            new_item = QTableWidgetItem(title)
            new_item.setData(Qt.ItemDataRole.UserRole, task_id)
            self.table.setItem(row, 0, new_item)
        else:
            item.setText(title)

    def _selected_task_id(self) -> str | None:
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        return str(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _selected_task(self) -> QueueTask | None:
        task_id = self._selected_task_id()
        return self.queue.get(task_id) if task_id else None

    def _retry_selected(self) -> None:
        task = self._selected_task()
        if task and self.queue.retry(task.id):
            self.start_requested.emit()

    def _remove_selected(self) -> None:
        task = self._selected_task()
        if task and not self.queue.remove(task.id):
            QMessageBox.information(self, "无法移除", "正在运行的任务需要先取消。")

    def _cancel_selected(self) -> None:
        task = self._selected_task()
        if not task:
            return
        if task.status == "running":
            self.cancel_requested.emit(task.id)
        elif task.status in {"pending", "waiting_retry"}:
            self.queue.mark_cancelled(task.id)

    def _open_selected_location(self, *_args: object) -> None:
        task = self._selected_task()
        if not task:
            return
        candidates = [Path(path) for path in task.output_files]
        existing = next((path for path in candidates if path.exists()), None)
        if existing is not None and reveal_file_in_explorer(existing):
            return
        target = existing.parent if existing else task.options.output_dir
        if target.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))


def play_media_file(file_path: Path) -> bool:
    """Open `file_path` with the user's default media player."""

    resolved = file_path.expanduser().resolve()
    if not resolved.is_file():
        return False
    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(resolved))))


def reveal_file_in_explorer(file_path: Path) -> bool:
    """Highlight `file_path` in Windows Explorer when running on Windows."""

    if os.name != "nt":
        return False
    resolved = file_path.expanduser().resolve()
    if not resolved.exists() or '"' in str(resolved):
        return False
    system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    explorer = Path(system_root) / "explorer.exe"
    program = f'"{explorer}"' if explorer.is_file() else "explorer.exe"
    command = f'{program} /select,"{resolved}"'
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return True


class HistoryDialog(QDialog):
    SEARCH_DEBOUNCE_MS = 150
    redownload_requested = Signal(str)

    def __init__(self, store: HistoryStore, parent=None) -> None:
        super().__init__(parent)
        self.store = store
        self._entries: tuple[HistoryEntry, ...] = ()
        self.setWindowTitle("下载历史")
        self.resize(940, 600)
        self.setMinimumSize(740, 460)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(self.SEARCH_DEBOUNCE_MS)
        self._search_timer.timeout.connect(self.refresh)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        header_card = QFrame()
        header_card.setObjectName("dialogCard")
        header_layout = QVBoxLayout(header_card)
        header_layout.setContentsMargins(16, 13, 16, 14)
        header_layout.setSpacing(9)
        header_top = QHBoxLayout()
        heading = QLabel("下载历史")
        heading.setObjectName("sectionTitle")
        self.count_badge = QLabel("0 条记录")
        self.count_badge.setObjectName("statusPill")
        privacy = QLabel("仅保存本地任务结果，不记录 Cookie 或账号")
        privacy.setObjectName("privacyBadge")
        header_top.addWidget(heading)
        header_top.addSpacing(6)
        header_top.addWidget(self.count_badge)
        header_top.addStretch(1)
        header_top.addWidget(privacy)
        header_layout.addLayout(header_top)

        self.search_edit = QLineEdit()
        self.search_edit.addAction(
            QIcon(str(asset_path("icon-search.svg"))),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_edit.setPlaceholderText("搜索视频标题、网页链接或保存目录（支持即时过滤）")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumHeight(36)
        self.search_edit.textChanged.connect(self._schedule_search)
        self.search_edit.returnPressed.connect(self._flush_search)
        header_layout.addWidget(self.search_edit)
        root.addWidget(header_card)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("完成时间", "标题", "结果", "保存位置"))
        _align_dialog_table_headers(self.table, centered_columns=(0, 2))
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(self._open_selected_location)
        self.table.itemSelectionChanged.connect(self._sync_action_buttons)
        root.addWidget(self.table, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.redownload_button = QPushButton("重新下载")
        self.redownload_button.setObjectName("primaryButton")
        self.open_button = QPushButton("打开位置")
        self.open_button.setObjectName("secondaryButton")
        self.copy_url_button = QPushButton("复制链接")
        self.copy_url_button.setObjectName("secondaryButton")
        self.remove_button = QPushButton("删除记录")
        self.remove_button.setObjectName("secondaryButton")
        self.clear_button = QPushButton("清空历史")
        self.clear_button.setObjectName("dangerButton")
        self.redownload_button.clicked.connect(self._redownload_selected)
        self.open_button.clicked.connect(self._open_selected_location)
        self.copy_url_button.clicked.connect(self._copy_selected_url)
        self.remove_button.clicked.connect(self._remove_selected)
        self.clear_button.clicked.connect(self._clear_history)
        actions.addWidget(self.redownload_button)
        actions.addWidget(self.open_button)
        actions.addWidget(self.copy_url_button)
        actions.addWidget(self.remove_button)
        actions.addWidget(self.clear_button)
        actions.addStretch(1)
        close_button = QPushButton("关闭")
        close_button.setObjectName("secondaryButton")
        close_button.clicked.connect(self.accept)
        actions.addWidget(close_button)
        root.addLayout(actions)
        self.refresh()

    def refresh(self, _text: str | None = None) -> None:
        selected_id = self._selected_entry_id()
        self._entries = self.store.list(self.search_edit.text())
        self.table.setRowCount(len(self._entries))
        selected_row = -1
        for row, entry in enumerate(self._entries):
            try:
                display_time = datetime.fromisoformat(entry.completed_at).astimezone().strftime(
                    "%Y-%m-%d %H:%M"
                )
            except ValueError:
                display_time = entry.completed_at
            time_item = QTableWidgetItem(display_time)
            time_item.setData(Qt.ItemDataRole.UserRole, entry.id)
            time_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            kind_label = "音频" if entry.media_kind == "audio" else "视频"
            fmt_label = entry.output_format.upper()
            title_item = QTableWidgetItem(entry.title)
            title_item.setToolTip(f"[{kind_label} · {fmt_label}]\n{entry.url}")
            status_item = QTableWidgetItem(STATUS_TEXT.get(entry.status, entry.status))
            _style_status_item(status_item, entry.status)
            if entry.error:
                status_item.setToolTip(entry.error)
            directory_item = QTableWidgetItem(entry.output_dir)
            directory_item.setToolTip(
                "\n".join(entry.output_files) if entry.output_files else entry.output_dir
            )
            for column, item in enumerate(
                (time_item, title_item, status_item, directory_item)
            ):
                self.table.setItem(row, column, item)
            if entry.id == selected_id:
                selected_row = row
        if selected_row >= 0:
            self.table.selectRow(selected_row)
        self.count_badge.setText(f"{len(self._entries)} 条记录")
        self._sync_action_buttons()

    def _sync_action_buttons(self) -> None:
        has_selection = self._selected_entry() is not None
        self.redownload_button.setEnabled(has_selection)
        self.open_button.setEnabled(has_selection)
        self.copy_url_button.setEnabled(has_selection)
        self.remove_button.setEnabled(has_selection)
        self.clear_button.setEnabled(len(self._entries) > 0)

    def _selected_entry_id(self) -> int | None:
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        return int(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _selected_entry(self) -> HistoryEntry | None:
        entry_id = self._selected_entry_id()
        return next((entry for entry in self._entries if entry.id == entry_id), None)

    def _redownload_selected(self) -> None:
        entry = self._selected_entry()
        if entry:
            self.redownload_requested.emit(entry.url)
            self.accept()

    def _copy_selected_url(self) -> None:
        entry = self._selected_entry()
        if entry:
            QApplication.clipboard().setText(entry.url)

    def _schedule_search(self, _text: str = "") -> None:
        self._search_timer.start()

    def _flush_search(self) -> None:
        if self._search_timer.isActive():
            self._search_timer.stop()
        self.refresh()

    def _open_selected_location(self, *_args) -> None:
        entry = self._selected_entry()
        if not entry:
            return
        candidates = [Path(path) for path in entry.output_files]
        existing = next((path for path in candidates if path.exists()), None)
        if existing is not None and reveal_file_in_explorer(existing):
            return
        target = existing.parent if existing else Path(entry.output_dir)
        if target.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        else:
            QMessageBox.information(self, "位置不存在", "文件可能已被移动或删除。")

    def _remove_selected(self) -> None:
        entry_id = self._selected_entry_id()
        if entry_id is not None:
            self.store.remove(entry_id)
            self.refresh()

    def _clear_history(self) -> None:
        answer = QMessageBox.question(
            self,
            "清空下载历史",
            "只会删除历史记录，不会删除已经下载的文件。确定继续吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.store.clear()
            self.refresh()


class SettingsDialog(QDialog):
    proxy_test_finished = Signal(bool, str)

    def __init__(
        self,
        *,
        output_dir: str,
        fragments: int,
        automatic_retries: int,
        filename_rule: str,
        rate_limit_mbps: int | None,
        embed_media_info: bool,
        prevent_duplicates: bool,
        auto_update_ytdlp: bool,
        auto_update_app: bool,
        auto_install_dependencies: bool = True,
        proxy: str | None = None,
        auto_analyze_on_paste: bool = True,
        prefer_compatible_codec: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("软件设置")
        self.resize(660, 810)
        self.setMinimumSize(560, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        header = QVBoxLayout()
        header.setSpacing(3)
        heading = QLabel("软件设置")
        heading.setObjectName("sectionTitle")
        hint = QLabel("集中管理默认保存路径、并发限速、网络代理与自动更新策略。")
        hint.setObjectName("muted")
        header.addWidget(heading)
        header.addWidget(hint)
        root.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_body = QWidget()
        scroll_body.setObjectName("scrollContent")
        body_layout = QVBoxLayout(scroll_body)
        body_layout.setContentsMargins(0, 0, 4, 0)
        body_layout.setSpacing(10)
        scroll.setWidget(scroll_body)

        # Group 1: Storage & Naming
        storage_card, storage_form = self._create_group_card("存储与文件选项")
        output_row = QHBoxLayout()
        output_row.setSpacing(8)
        self.output_edit = QLineEdit(output_dir)
        self.output_edit.addAction(
            QIcon(str(asset_path("icon-folder.svg"))),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.output_edit.setClearButtonEnabled(True)
        browse_button = QPushButton("浏览")
        browse_button.setObjectName("secondaryButton")
        browse_button.clicked.connect(self._choose_output_dir)
        output_row.addWidget(self.output_edit, 1)
        output_row.addWidget(browse_button)
        storage_form.addRow(self._form_label("默认保存目录"), output_row)

        self.filename_combo = QComboBox()
        self.filename_combo.addItem("标题 + 视频 ID（推荐）", "title_id")
        self.filename_combo.addItem("仅标题", "title")
        self.filename_combo.addItem("作者 + 标题 + 视频 ID", "uploader_title")
        filename_index = self.filename_combo.findData(filename_rule)
        if filename_index >= 0:
            self.filename_combo.setCurrentIndex(filename_index)
        storage_form.addRow(self._form_label("文件名规则"), self.filename_combo)

        self.embed_checkbox = QCheckBox("默认嵌入封面与媒体信息")
        self.embed_checkbox.setChecked(embed_media_info)
        storage_form.addRow(self._form_label("媒体元数据"), self.embed_checkbox)

        self.duplicates_checkbox = QCheckBox("使用下载记录自动跳过重复内容")
        self.duplicates_checkbox.setChecked(prevent_duplicates)
        storage_form.addRow(self._form_label("防重复下载"), self.duplicates_checkbox)

        self.auto_analyze_checkbox = QCheckBox("粘贴或拖入链接后自动解析视频信息（推荐）")
        self.auto_analyze_checkbox.setChecked(auto_analyze_on_paste)
        storage_form.addRow(self._form_label("智能解析"), self.auto_analyze_checkbox)

        self.compatible_codec_checkbox = QCheckBox(
            "MP4 优先高兼容编码（H.264，手机/微信/旧电脑可直接播放）"
        )
        self.compatible_codec_checkbox.setChecked(prefer_compatible_codec)
        storage_form.addRow(self._form_label("播放兼容"), self.compatible_codec_checkbox)
        body_layout.addWidget(storage_card)

        # Group 2: Network & Concurrency
        network_card, network_form = self._create_group_card("网络、并发与重试")
        self.fragments_spin = QSpinBox()
        self.fragments_spin.setRange(1, 8)
        self.fragments_spin.setValue(fragments)
        self.fragments_spin.setSuffix(" 个分片")
        network_form.addRow(self._form_label("分片并发"), self.fragments_spin)

        self.rate_combo = QComboBox()
        self.rate_combo.addItem("不限速", None)
        for rate in (1, 2, 5, 10, 20):
            self.rate_combo.addItem(f"{rate} MB/s", rate)
        rate_index = self.rate_combo.findData(rate_limit_mbps)
        if rate_index >= 0:
            self.rate_combo.setCurrentIndex(rate_index)
        network_form.addRow(self._form_label("默认限速"), self.rate_combo)

        self.retry_spin = QSpinBox()
        self.retry_spin.setRange(0, 3)
        self.retry_spin.setValue(automatic_retries)
        self.retry_spin.setSuffix(" 次")
        self.retry_spin.setToolTip("只对超时、限流和临时网络错误自动重试")
        network_form.addRow(self._form_label("自动重试"), self.retry_spin)

        self.proxy_edit = QLineEdit(proxy or "")
        self.proxy_edit.setClearButtonEnabled(True)
        self.proxy_edit.setPlaceholderText(
            "留空跟随系统代理；direct 直连，或 http://127.0.0.1:7890"
        )
        self.proxy_edit.setToolTip(
            "支持 http://、https://、socks5://、socks5h:// 代理地址，或填写 direct 强制直连；留空则使用系统代理"
        )
        self.test_proxy_button = QPushButton("测试连接")
        self.test_proxy_button.setObjectName("secondaryButton")
        self.test_proxy_button.setToolTip("测试当前填写的网络代理能否正常访问视频站点")
        self.test_proxy_button.clicked.connect(self._start_proxy_test)
        proxy_row = QHBoxLayout()
        proxy_row.setSpacing(8)
        proxy_row.addWidget(self.proxy_edit, 1)
        proxy_row.addWidget(self.test_proxy_button)
        self.proxy_status_label = QLabel("")
        self.proxy_status_label.setObjectName("mutedSmall")
        self.proxy_status_label.setWordWrap(True)
        self.proxy_status_label.hide()
        proxy_box = QVBoxLayout()
        proxy_box.setContentsMargins(0, 0, 0, 0)
        proxy_box.setSpacing(4)
        proxy_box.addLayout(proxy_row)
        proxy_box.addWidget(self.proxy_status_label)
        network_form.addRow(self._form_label("网络代理"), proxy_box)
        self.proxy_test_finished.connect(self._on_proxy_test_finished)
        body_layout.addWidget(network_card)

        # Group 3: Updates
        update_card, update_form = self._create_group_card("安全与更新策略")
        self.auto_ytdlp_checkbox = QCheckBox("自动检查并安装 yt-dlp 官方稳定版更新（SHA-256 校验）")
        self.auto_ytdlp_checkbox.setChecked(auto_update_ytdlp)
        update_form.addRow(self._form_label("解析引擎"), self.auto_ytdlp_checkbox)

        self.auto_deps_checkbox = QCheckBox(
            "缺失时自动下载并补充 FFmpeg 与 Deno 运行依赖（SHA-256 校验）"
        )
        self.auto_deps_checkbox.setChecked(auto_install_dependencies)
        update_form.addRow(self._form_label("运行依赖"), self.auto_deps_checkbox)

        self.auto_app_checkbox = QCheckBox("自动检查软件新版本（安装前由用户确认）")
        self.auto_app_checkbox.setChecked(auto_update_app)
        update_form.addRow(self._form_label("软件版本"), self.auto_app_checkbox)
        body_layout.addWidget(update_card)
        body_layout.addStretch(1)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        privacy = QLabel("设置保存在当前 Windows 用户目录；Cookie 与账号信息绝不写入历史记录。")
        privacy.setObjectName("footnote")
        privacy.setWordWrap(True)
        footer.addWidget(privacy, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Save
        )
        save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        save_button.setText("保存设置")
        save_button.setObjectName("primaryButton")
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel_button.setText("取消")
        cancel_button.setObjectName("secondaryButton")
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        root.addLayout(footer)

    @staticmethod
    def _form_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("fieldLabel")
        label.setMinimumWidth(92)
        label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        return label

    @staticmethod
    def _create_group_card(title: str) -> tuple[QFrame, QFormLayout]:
        card = QFrame()
        card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 13, 18, 14)
        card_layout.setSpacing(9)
        group_title = QLabel(title)
        group_title.setObjectName("cardGroupTitle")
        card_layout.addWidget(group_title)

        divider = QFrame()
        divider.setObjectName("subtleDivider")
        card_layout.addWidget(divider)

        form = QFormLayout()
        form.setHorizontalSpacing(20)
        form.setVerticalSpacing(9)
        form.setLabelAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        card_layout.addLayout(form)
        return card, form

    def _accept_if_valid(self) -> None:
        if not self.output_edit.text().strip():
            QMessageBox.warning(self, "目录无效", "默认保存目录不能为空。")
            self.output_edit.setFocus()
            return
        try:
            validate_proxy_url(self.proxy_edit.text())
        except OptionValidationError as exc:
            QMessageBox.warning(self, "代理设置无效", str(exc))
            self.proxy_edit.setFocus()
            return
        self.accept()

    def values(self) -> dict[str, object]:
        return {
            "output_dir": self.output_edit.text().strip(),
            "fragments": self.fragments_spin.value(),
            "automatic_retries": self.retry_spin.value(),
            "filename_rule": self.filename_combo.currentData(),
            "rate_limit_mbps": self.rate_combo.currentData(),
            "proxy": validate_proxy_url(self.proxy_edit.text()),
            "embed_media_info": self.embed_checkbox.isChecked(),
            "prevent_duplicates": self.duplicates_checkbox.isChecked(),
            "auto_analyze_on_paste": self.auto_analyze_checkbox.isChecked(),
            "prefer_compatible_codec": self.compatible_codec_checkbox.isChecked(),
            "auto_update_ytdlp": self.auto_ytdlp_checkbox.isChecked(),
            "auto_update_app": self.auto_app_checkbox.isChecked(),
            "auto_install_dependencies": self.auto_deps_checkbox.isChecked(),
        }

    def _choose_output_dir(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "选择默认保存目录",
            self.output_edit.text().strip() or str(Path.home()),
        )
        if selected:
            self.output_edit.setText(str(Path(selected).resolve()))

    def _start_proxy_test(self) -> None:
        raw_proxy = self.proxy_edit.text().strip()
        try:
            validate_proxy_url(raw_proxy)
        except OptionValidationError as exc:
            self._on_proxy_test_finished(False, str(exc))
            return
        self.test_proxy_button.setEnabled(False)
        self.test_proxy_button.setText("测试中…")
        self.proxy_status_label.setStyleSheet("color: #6E6E73;")
        self.proxy_status_label.setText("正在检测网络连通性……")
        self.proxy_status_label.show()

        def _worker() -> None:
            ok, msg = check_proxy_connectivity(raw_proxy or None)
            with contextlib.suppress(RuntimeError):
                self.proxy_test_finished.emit(ok, msg)

        Thread(target=_worker, daemon=True).start()

    def _on_proxy_test_finished(self, ok: bool, message: str) -> None:
        self.test_proxy_button.setEnabled(True)
        self.test_proxy_button.setText("测试连接")
        color = "#1D7A39" if ok else "#D70015"
        self.proxy_status_label.setStyleSheet(f"color: {color}; font-weight: 600;")
        self.proxy_status_label.setText(message)
        self.proxy_status_label.show()
