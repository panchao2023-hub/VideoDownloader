from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .history import HistoryEntry, HistoryStore
from .task_queue import DownloadQueue, QueueTask


STATUS_TEXT = {
    "pending": "等待中",
    "running": "下载中",
    "waiting_retry": "等待重试",
    "success": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
}


class BatchAddDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("批量添加下载任务")
        self.resize(680, 460)
        self.setMinimumSize(520, 360)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(11)
        heading = QLabel("每行粘贴一个视频或播放列表链接")
        heading.setObjectName("sectionTitle")
        hint = QLabel("所有链接会使用当前右侧的下载设置，并按顺序加入任务队列。")
        hint.setObjectName("muted")
        root.addWidget(heading)
        root.addWidget(hint)

        self.url_input = QPlainTextEdit()
        self.url_input.setPlaceholderText(
            "https://example.com/video/1\nhttps://example.com/video/2"
        )
        root.addWidget(self.url_input, 1)

        actions = QHBoxLayout()
        paste_button = QPushButton("从剪贴板粘贴")
        paste_button.setObjectName("secondaryButton")
        paste_button.clicked.connect(
            lambda: self.url_input.setPlainText(
                QApplication.clipboard().text().strip()
            )
        )
        actions.addWidget(paste_button)
        actions.addStretch(1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Ok
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("加入队列")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primaryButton")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        actions.addWidget(buttons)
        root.addLayout(actions)

    def urls(self) -> tuple[str, ...]:
        seen: set[str] = set()
        urls: list[str] = []
        for raw_line in self.url_input.toPlainText().splitlines():
            cleaned = raw_line.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                urls.append(cleaned)
        return tuple(urls)

    def _accept_if_valid(self) -> None:
        if not self.urls():
            QMessageBox.warning(self, "没有链接", "请至少输入一个视频页面地址。")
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
        self.resize(860, 560)
        self.setMinimumSize(680, 440)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        header = QHBoxLayout()
        heading = QLabel("下载任务队列")
        heading.setObjectName("sectionTitle")
        self.summary_label = QLabel()
        self.summary_label.setObjectName("muted")
        header.addWidget(heading)
        header.addStretch(1)
        header.addWidget(self.summary_label)
        root.addLayout(header)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("任务", "状态", "进度", "尝试次数"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        actions = QHBoxLayout()
        batch_button = QPushButton("批量添加")
        batch_button.setObjectName("primaryButton")
        start_button = QPushButton("开始队列")
        retry_button = QPushButton("重试")
        remove_button = QPushButton("移除")
        cancel_button = QPushButton("取消当前任务")
        cancel_button.setObjectName("dangerButton")
        clear_button = QPushButton("清理已结束")
        batch_button.clicked.connect(self.batch_requested)
        start_button.clicked.connect(self.start_requested)
        retry_button.clicked.connect(self._retry_selected)
        remove_button.clicked.connect(self._remove_selected)
        cancel_button.clicked.connect(self._cancel_selected)
        clear_button.clicked.connect(self.queue.clear_finished)
        for button in (
            batch_button,
            start_button,
            retry_button,
            remove_button,
            cancel_button,
            clear_button,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        close_button = QPushButton("关闭")
        close_button.clicked.connect(self.accept)
        actions.addWidget(close_button)
        root.addLayout(actions)

        self.queue.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        selected_id = self._selected_task_id()
        tasks = self.queue.tasks
        self.table.setRowCount(len(tasks))
        selected_row = -1
        for row, task in enumerate(tasks):
            title_item = QTableWidgetItem(task.title)
            title_item.setData(Qt.ItemDataRole.UserRole, task.id)
            title_item.setToolTip(task.options.url)
            status_item = QTableWidgetItem(STATUS_TEXT.get(task.status, task.status))
            progress_text = "—" if task.progress is None else f"{task.progress:.1f}%"
            progress_item = QTableWidgetItem(progress_text)
            attempts_item = QTableWidgetItem(str(task.attempts))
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


class HistoryDialog(QDialog):
    redownload_requested = Signal(str)

    def __init__(self, store: HistoryStore, parent=None) -> None:
        super().__init__(parent)
        self.store = store
        self._entries: tuple[HistoryEntry, ...] = ()
        self.setWindowTitle("下载历史")
        self.resize(920, 580)
        self.setMinimumSize(720, 440)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        header = QHBoxLayout()
        heading = QLabel("下载历史")
        heading.setObjectName("sectionTitle")
        privacy = QLabel("仅保存任务结果，不保存 Cookie 或账号信息")
        privacy.setObjectName("muted")
        header.addWidget(heading)
        header.addStretch(1)
        header.addWidget(privacy)
        root.addLayout(header)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索标题、链接或保存目录")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self.refresh)
        root.addWidget(self.search_edit)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("时间", "标题", "结果", "保存位置"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(self._open_selected_location)
        root.addWidget(self.table, 1)

        actions = QHBoxLayout()
        redownload_button = QPushButton("重新下载")
        redownload_button.setObjectName("primaryButton")
        open_button = QPushButton("打开位置")
        remove_button = QPushButton("删除记录")
        clear_button = QPushButton("清空历史")
        clear_button.setObjectName("dangerButton")
        redownload_button.clicked.connect(self._redownload_selected)
        open_button.clicked.connect(self._open_selected_location)
        remove_button.clicked.connect(self._remove_selected)
        clear_button.clicked.connect(self._clear_history)
        actions.addWidget(redownload_button)
        actions.addWidget(open_button)
        actions.addWidget(remove_button)
        actions.addWidget(clear_button)
        actions.addStretch(1)
        close_button = QPushButton("关闭")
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
            title_item = QTableWidgetItem(entry.title)
            title_item.setToolTip(entry.url)
            status_item = QTableWidgetItem(STATUS_TEXT.get(entry.status, entry.status))
            if entry.error:
                status_item.setToolTip(entry.error)
            directory_item = QTableWidgetItem(entry.output_dir)
            directory_item.setToolTip(entry.output_dir)
            for column, item in enumerate(
                (time_item, title_item, status_item, directory_item)
            ):
                self.table.setItem(row, column, item)
            if entry.id == selected_id:
                selected_row = row
        if selected_row >= 0:
            self.table.selectRow(selected_row)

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

    def _open_selected_location(self, *_args) -> None:
        entry = self._selected_entry()
        if not entry:
            return
        candidates = [Path(path) for path in entry.output_files]
        existing = next((path for path in candidates if path.exists()), None)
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
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("软件设置")
        self.resize(620, 560)
        self.setMinimumWidth(540)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 20)
        root.setSpacing(12)
        heading = QLabel("软件设置")
        heading.setObjectName("sectionTitle")
        hint = QLabel("集中管理默认下载参数、任务重试和更新策略。")
        hint.setObjectName("muted")
        root.addWidget(heading)
        root.addWidget(hint)

        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        output_row = QHBoxLayout()
        self.output_edit = QLineEdit(output_dir)
        self.output_edit.setClearButtonEnabled(True)
        browse_button = QPushButton("浏览")
        browse_button.clicked.connect(self._choose_output_dir)
        output_row.addWidget(self.output_edit, 1)
        output_row.addWidget(browse_button)
        form.addRow("默认保存目录", output_row)

        self.fragments_spin = QSpinBox()
        self.fragments_spin.setRange(1, 8)
        self.fragments_spin.setValue(fragments)
        self.fragments_spin.setSuffix(" 个分片")
        form.addRow("分片并发", self.fragments_spin)

        self.retry_spin = QSpinBox()
        self.retry_spin.setRange(0, 3)
        self.retry_spin.setValue(automatic_retries)
        self.retry_spin.setSuffix(" 次")
        self.retry_spin.setToolTip("只对超时、限流和临时网络错误自动重试")
        form.addRow("自动重试", self.retry_spin)

        self.filename_combo = QComboBox()
        self.filename_combo.addItem("标题 + 视频 ID（推荐）", "title_id")
        self.filename_combo.addItem("仅标题", "title")
        self.filename_combo.addItem("作者 + 标题 + 视频 ID", "uploader_title")
        filename_index = self.filename_combo.findData(filename_rule)
        if filename_index >= 0:
            self.filename_combo.setCurrentIndex(filename_index)
        form.addRow("文件名规则", self.filename_combo)

        self.rate_combo = QComboBox()
        self.rate_combo.addItem("不限速", None)
        for rate in (1, 2, 5, 10, 20):
            self.rate_combo.addItem(f"{rate} MB/s", rate)
        rate_index = self.rate_combo.findData(rate_limit_mbps)
        if rate_index >= 0:
            self.rate_combo.setCurrentIndex(rate_index)
        form.addRow("默认限速", self.rate_combo)

        self.embed_checkbox = QCheckBox("默认嵌入封面与媒体信息")
        self.embed_checkbox.setChecked(embed_media_info)
        form.addRow("文件信息", self.embed_checkbox)

        self.duplicates_checkbox = QCheckBox("使用下载记录跳过重复内容")
        self.duplicates_checkbox.setChecked(prevent_duplicates)
        form.addRow("重复任务", self.duplicates_checkbox)

        self.auto_ytdlp_checkbox = QCheckBox("自动安装 yt-dlp 官方更新")
        self.auto_ytdlp_checkbox.setChecked(auto_update_ytdlp)
        form.addRow("yt-dlp 更新", self.auto_ytdlp_checkbox)

        self.auto_app_checkbox = QCheckBox("自动检查软件新版本（安装前询问）")
        self.auto_app_checkbox.setChecked(auto_update_app)
        form.addRow("软件更新", self.auto_app_checkbox)
        root.addLayout(form)

        privacy = QLabel(
            "设置保存在当前 Windows 用户目录；软件不会把 Cookie 或账号信息写入历史记录。"
        )
        privacy.setObjectName("muted")
        privacy.setWordWrap(True)
        root.addWidget(privacy)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Save
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存设置")
        buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName("primaryButton")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def values(self) -> dict[str, object]:
        return {
            "output_dir": self.output_edit.text().strip(),
            "fragments": self.fragments_spin.value(),
            "automatic_retries": self.retry_spin.value(),
            "filename_rule": self.filename_combo.currentData(),
            "rate_limit_mbps": self.rate_combo.currentData(),
            "embed_media_info": self.embed_checkbox.isChecked(),
            "prevent_duplicates": self.duplicates_checkbox.isChecked(),
            "auto_update_ytdlp": self.auto_ytdlp_checkbox.isChecked(),
            "auto_update_app": self.auto_app_checkbox.isChecked(),
        }

    def _choose_output_dir(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "选择默认保存目录",
            self.output_edit.text().strip() or str(Path.home()),
        )
        if selected:
            self.output_edit.setText(str(Path(selected).resolve()))
