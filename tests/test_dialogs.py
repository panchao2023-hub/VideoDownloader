import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QMessageBox

from tests.conftest import ensure_qapp
from video_downloader import dialogs as dialogs_module
from video_downloader.dialogs import (
    BatchAddDialog,
    EpisodePickerDialog,
    HistoryDialog,
    QueueDialog,
    SettingsDialog,
    format_playlist_items,
)
from video_downloader.history import HistoryStore
from video_downloader.models import DownloadOptions, PlaylistEntry
from video_downloader.task_queue import DownloadQueue


def test_batch_dialog_deduplicates_nonempty_lines() -> None:
    ensure_qapp()
    dialog = BatchAddDialog()
    dialog.url_input.setPlainText(
        "https://example.com/1\n\n https://example.com/2 \n"
        "https://example.com/1\n"
        "复制打开抖音看看作品 https://v.douyin.com/abc123/ 精彩内容"
    )
    assert dialog.urls() == (
        "https://example.com/1",
        "https://example.com/2",
        "https://v.douyin.com/abc123/",
    )
    assert "3" in dialog.count_badge.text()
    dialog.close()


def test_settings_dialog_returns_centralized_download_defaults_and_proxy(
    tmp_path: Path,
    monkeypatch,
) -> None:
    ensure_qapp()
    dialog = SettingsDialog(
        output_dir=str(tmp_path),
        fragments=4,
        automatic_retries=2,
        filename_rule="uploader_title",
        rate_limit_mbps=5,
        embed_media_info=True,
        prevent_duplicates=True,
        auto_update_ytdlp=True,
        auto_update_app=True,
        proxy="http://127.0.0.1:7890/",
    )

    values = dialog.values()

    assert values["output_dir"] == str(tmp_path)
    assert values["automatic_retries"] == 2
    assert values["filename_rule"] == "uploader_title"
    assert values["rate_limit_mbps"] == 5
    assert values["proxy"] == "http://127.0.0.1:7890"
    assert values["auto_update_app"] is True
    assert values["auto_install_dependencies"] is True

    warnings: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _parent, _title, text: warnings.append(text),
    )
    dialog.proxy_edit.setText("ftp://invalid-proxy")
    dialog._accept_if_valid()
    assert warnings and "代理地址" in warnings[0]
    dialog.close()


def test_queue_dialog_updates_progress_and_title_cells_without_full_rebuild(
    tmp_path: Path,
    monkeypatch,
) -> None:
    app = ensure_qapp()
    queue = DownloadQueue(tmp_path / "queue.json")
    first = queue.add(
        DownloadOptions(url="https://example.com/1", output_dir=tmp_path),
        cookie_source=None,
        title="初始标题 1",
    )
    queue.add(
        DownloadOptions(url="https://example.com/2", output_dir=tmp_path),
        cookie_source=None,
        title="初始标题 2",
    )
    queue.mark_running(first.id)

    dialog = QueueDialog(queue)
    second_row_item = dialog.table.item(1, 0)
    full_refreshes: list[int] = []
    monkeypatch.setattr(dialog, "refresh", lambda: full_refreshes.append(1))

    queue.update_progress(first.id, 62.5)
    queue.update_title(first.id, "解析后的新标题")
    app.processEvents()

    assert full_refreshes == []
    progress_cell = dialog.table.item(0, 2)
    title_cell = dialog.table.item(0, 0)
    assert progress_cell is not None and progress_cell.text() == "62.5%"
    assert title_cell is not None and title_cell.text() == "解析后的新标题"
    assert dialog.table.item(1, 0) is second_row_item
    dialog.close()


def test_history_dialog_debounces_search_and_highlights_file_in_explorer(
    tmp_path: Path,
    monkeypatch,
) -> None:
    ensure_qapp()
    store = HistoryStore(tmp_path / "history.sqlite3")
    saved_video = tmp_path / "测试 视频 (1).mp4"
    saved_video.write_bytes(b"video")
    store.add(
        url="https://example.com/v1",
        title="示例视频 Alpha",
        status="success",
        output_dir=tmp_path,
        output_files=(str(saved_video),),
    )
    store.add(
        url="https://example.com/v2",
        title="另一个视频 Beta",
        status="success",
        output_dir=tmp_path,
    )

    dialog = HistoryDialog(store)
    assert dialog._search_timer.interval() == 150

    queries: list[str] = []
    original_list = store.list

    def tracked_list(search: str = "", limit: int = 500):
        queries.append(search)
        return original_list(search, limit)

    monkeypatch.setattr(store, "list", tracked_list)

    dialog.search_edit.setText("A")
    dialog.search_edit.setText("Al")
    dialog.search_edit.setText("Alpha")
    assert queries == []
    assert dialog._search_timer.isActive()

    dialog._flush_search()
    assert queries == ["Alpha"]
    assert dialog.table.rowCount() == 1

    launched_commands: list[str] = []
    monkeypatch.setattr(dialogs_module.os, "name", "nt")
    monkeypatch.setattr(
        dialogs_module.subprocess,
        "Popen",
        lambda cmd, **_kwargs: launched_commands.append(str(cmd)),
    )
    dialog.table.selectRow(0)
    dialog._open_selected_location()

    assert len(launched_commands) == 1
    assert "explorer" in launched_commands[0].lower()
    assert f'/select,"{saved_video.resolve()}"' in launched_commands[0]
    dialog.close()


def test_episode_picker_dialog_formats_subset_selection_and_filters() -> None:
    ensure_qapp()
    assert format_playlist_items([1, 2, 3, 5, 8, 9]) == "1-3,5,8-9"
    entries = [
        PlaylistEntry(index=1, title="第1集 安装环境", duration=95),
        PlaylistEntry(index=2, title="第2集 基础语法", duration=180),
        PlaylistEntry(index=3, title="第3集 实战项目", duration=300),
    ]
    picker = EpisodePickerDialog(entries, playlist_title="Python 教程")
    assert picker.selected_items_spec() is None  # All selected by default

    picker.first_only_button.click()
    assert picker.selected_items_spec() == "1"
    picker.invert_button.click()
    assert picker.selected_items_spec() == "2-3"

    picker.search_edit.setText("实战")
    assert picker.table.isRowHidden(0)
    assert not picker.table.isRowHidden(2)
    picker.close()
