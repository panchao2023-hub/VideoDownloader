import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from collections.abc import Callable

import pytest
from PySide6.QtCore import QMimeData, QPointF, QSettings, Qt, QUrl
from PySide6.QtGui import QColor, QDropEvent, QImage, QPixmap
from PySide6.QtWidgets import QScrollArea

from tests.conftest import ensure_qapp
from video_downloader.app_updater import AppUpdateResult
from video_downloader.dependency_installer import DependencyInstallResult
from video_downloader.douyin_auth import WEBENGINE_AVAILABLE
from video_downloader.main_window import (
    MainWindow,
    extract_dropped_url,
    validate_custom_cookie_file,
)
from video_downloader.models import (
    AnalysisRequest,
    DownloadOptions,
    MediaInfo,
    OptionValidationError,
    PlaylistEntry,
)
from video_downloader.styles import APP_STYLE
from video_downloader.toolchain import CommandSpec, Toolchain


def test_settings_controls_do_not_collapse_at_minimum_window_size(tmp_path) -> None:
    app = ensure_qapp()
    app.setStyleSheet(APP_STYLE)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(tmp_path / "initial downloads"))
    settings.setValue("fragments", 4)
    window = MainWindow(settings=settings)
    window.resize(940, 680)
    window.show()
    app.processEvents()

    controls = (
        window.media_kind_combo,
        window.quality_combo,
        window.output_format_combo,
        window.subtitle_combo,
        window.cookie_combo,
    )

    assert all(control.height() >= 36 for control in controls)
    for control in controls:
        parent = control.parentWidget()
        assert parent is not None
        if control is not window.cookie_combo:
            assert parent.height() >= 66
    cookie_parent = window.cookie_combo.parentWidget()
    assert cookie_parent is not None and cookie_parent.height() >= 36
    assert window.findChild(QScrollArea, "contentScroll") is not None
    right_scroll = window.findChild(QScrollArea, "settingsScroll")
    assert right_scroll is not None
    assert not hasattr(window, "advanced_card")
    assert window.windowTitle() == "视频下载器"
    assert window.output_format_combo.currentData() == "mp4"
    assert window.output_format_combo.currentText() == "MP4（推荐）"
    assert window._filename_rule == "title_id"
    assert window._rate_limit_mbps is None
    assert window._prevent_duplicates is True
    assert window.language_field.isHidden()
    assert window.log_output.isHidden()
    assert window.pick_episodes_button.isHidden()
    window.playlist_checkbox.setChecked(True)
    assert "默认下载全部" in window.playlist_summary_label.text()
    if WEBENGINE_AVAILABLE:
        assert window.cookie_combo.currentData() == "builtin"
        assert window.verify_douyin_button.isEnabled()
        assert window.clear_douyin_button.isEnabled()
        assert window.cookie_combo.width() >= 300
        assert window.verify_douyin_button.text() == "打开验证"
        assert window.clear_douyin_button.text() == "清除数据"
    assert window.auto_update_action.isChecked()
    assert window.auto_install_deps_action.isChecked()
    assert window.auto_update_app_action.isChecked()
    assert window.check_update_action.text() == "立即检查更新"
    assert window.install_deps_action.text() == "立即补齐缺失依赖"
    assert window.check_app_update_action.text() == "检查软件新版本"
    assert window.queue_button.text() == "队列"
    assert window.history_button.text() == "历史"
    assert window.settings_button.text() == "设置"
    assert window.action_card.isVisible()
    assert window.download_button.isVisible()
    assert window.download_button.width() >= 300
    assert window.enqueue_button.width() >= 150
    assert window.batch_add_button.width() >= 150
    assert {shortcut.key().toString() for shortcut in window._shortcuts} == {
        "Ctrl+L",
        "Ctrl+Shift+B",
        "Ctrl+Return",
        "Ctrl+Shift+Return",
    }

    selected = tmp_path / "自定义 下载目录"
    window.output_edit.setText(str(selected))
    assert window._current_output_dir(create=True) == selected.resolve()
    assert selected.is_dir()

    window.close()


def test_fresh_cookie_error_can_select_browser_and_schedule_retry(
    tmp_path,
    monkeypatch,
) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData(None))
    scheduled: list[Callable[[], None]] = []
    monkeypatch.setattr(window, "_prompt_cookie_browser", lambda: "edge")
    monkeypatch.setattr(window, "_schedule_after_task", scheduled.append)

    window._analysis_failed(
        "ERROR: [Douyin] 123: Fresh cookies (not necessarily logged in) are needed"
    )

    assert window.cookie_combo.currentData() == "edge"
    assert window.media_title.text() == "抖音需要浏览器 Cookie"
    assert window.progress_bar.value() == 0
    assert window.progress_bar.format() == "需要浏览器 Cookie"
    assert window.task_status.text() == "将使用 Edge Cookie 自动重试"
    assert scheduled and scheduled[0].__name__ == "_analyze"
    window.close()


def test_selected_browser_cookie_failure_does_not_loop_retry(
    tmp_path,
    monkeypatch,
) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData("chrome"))
    shown: list[str] = []
    scheduled: list[Callable[[], None]] = []
    monkeypatch.setattr(window, "_show_cookie_help", shown.append)
    monkeypatch.setattr(window, "_schedule_after_task", scheduled.append)

    window._analysis_failed(
        "ERROR: [Douyin] 123: Fresh cookies (not necessarily logged in) are needed"
    )

    assert shown == ["Chrome"]
    assert scheduled and scheduled[0].__name__ == "_focus_cookie_combo"
    assert all(callback.__name__ != "_analyze" for callback in scheduled)
    window.close()


def test_cookie_retry_callback_runs_after_current_runner_finishes(
    tmp_path,
    monkeypatch,
) -> None:
    app = ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData(None))
    callback_busy_states: list[bool] = []
    monkeypatch.setattr(window, "_prompt_cookie_browser", lambda: "firefox")

    window.runner._finalized = False
    window._handle_fresh_cookie_error(
        lambda: callback_busy_states.append(window.runner.busy)
    )
    assert not callback_busy_states

    window.runner._finish()
    app.processEvents()

    assert callback_busy_states == [False]
    assert window.cookie_combo.currentData() == "firefox"
    window.close()


def test_download_cookie_error_schedules_download_retry(
    tmp_path,
    monkeypatch,
) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData(None))
    scheduled: list[Callable[[], None]] = []
    monkeypatch.setattr(window, "_prompt_cookie_browser", lambda: "chrome")
    monkeypatch.setattr(window, "_schedule_after_task", scheduled.append)

    window._download_failed(
        "ERROR: [Douyin] 123: Fresh cookies (not necessarily logged in) are needed"
    )

    assert window.cookie_combo.currentData() == "chrome"
    assert window.progress_bar.format() == "需要浏览器 Cookie"
    assert scheduled and scheduled[0].__name__ == "_download"
    window.close()


def test_builtin_cookie_error_stops_retry_loop_and_marks_session_expired(
    tmp_path,
    monkeypatch,
) -> None:
    if not WEBENGINE_AVAILABLE:
        return
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    scheduled: list[Callable[[], None]] = []
    shown_retries: list[Callable[[], None]] = []
    monkeypatch.setattr(window, "_schedule_after_task", scheduled.append)
    monkeypatch.setattr(
        window,
        "_show_builtin_cookie_expired_dialog",
        shown_retries.append,
    )

    window._analysis_failed(
        "ERROR: [Douyin] 123: Fresh cookies (not necessarily logged in) are needed"
    )

    assert window.cookie_combo.currentData() == "builtin"
    assert window.progress_bar.format() == "需要浏览器 Cookie"
    assert window._douyin_auth_state == "expired"
    assert "已失效" in window.cookie_combo.currentText()
    assert len(scheduled) == 1
    assert not shown_retries
    scheduled[0]()
    assert shown_retries == [window._analyze]
    window.close()


def test_builtin_cookie_is_only_marked_verified_after_ytdlp_success(tmp_path) -> None:
    if not WEBENGINE_AVAILABLE:
        return
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData("builtin"))

    window._set_douyin_auth_state("session_ready", 12)
    assert "待校验" in window.cookie_combo.currentText()
    assert "等待 yt-dlp 校验" in window.auth_status_label.text()

    window.url_edit.setText("https://www.douyin.com/video/123")
    window._analysis_succeeded(
        MediaInfo(
            title="抖音测试视频",
            uploader="测试作者",
            duration=10,
            webpage_url="https://www.douyin.com/video/123",
            thumbnail_url=None,
            available_heights=(1080,),
            extractor="Douyin",
        )
    )

    assert window._douyin_auth_state == "verified"
    assert "验证成功" in window.cookie_combo.currentText()
    assert "yt-dlp 已确认验证成功" in window.auth_status_label.text()
    window.close()


def test_douyin_restart_command_preserves_url_and_waits_for_current_process(
    tmp_path,
) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    window.url_edit.setText("https://www.douyin.com/video/456")

    program, arguments, working_directory = window._build_douyin_restart_command()

    assert Path(program) == Path(sys.executable).resolve()
    assert "--restart-after-pid" in arguments
    assert str(os.getpid()) in arguments
    assert "--verify-douyin" in arguments
    assert arguments[-2:] == ["--url", "https://www.douyin.com/video/456"]
    assert Path(working_directory).resolve() == Path(__file__).resolve().parents[1]
    window.close()


def test_playlist_analysis_sets_actual_count_and_full_default_range(tmp_path) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("playlist_start", 2)
    settings.setValue("playlist_end", 3)
    window = MainWindow(settings=settings)
    window.playlist_checkbox.blockSignals(True)
    window.playlist_checkbox.setChecked(True)
    window.playlist_checkbox.blockSignals(False)

    window._analysis_succeeded(
        MediaInfo(
            title="播放列表中的第一个视频",
            uploader="示例作者",
            duration=60,
            webpage_url="https://example.com/playlist",
            thumbnail_url=None,
            available_heights=(),
            extractor="Generic",
            is_playlist=True,
            playlist_count=6,
            playlist_entries=(
                PlaylistEntry(index=1, title="第1讲 入门", duration=60),
                PlaylistEntry(index=2, title="第2讲 进阶", duration=120),
            ),
        )
    )

    assert window.playlist_start_spin.minimum() == 1
    assert window.playlist_start_spin.maximum() == 6
    assert window.playlist_start_spin.value() == 1
    assert window.playlist_end_spin.minimum() == 1
    assert window.playlist_end_spin.maximum() == 6
    assert window.playlist_end_spin.value() == 6
    assert not window.pick_episodes_button.isHidden()
    assert "共 6 集" in window.playlist_summary_label.text()
    assert "共 6 个视频" in window.media_meta.text()
    window.playlist_start_spin.setValue(4)
    assert window.playlist_end_spin.minimum() == 4
    window.close()


def test_current_url_can_be_added_to_persistent_queue(tmp_path, monkeypatch) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(tmp_path / "downloads"))
    window = MainWindow(settings=settings)
    window.url_edit.setText("https://example.com/video/123")
    starts: list[bool] = []
    monkeypatch.setattr(window, "_start_next_queue", lambda: starts.append(True))

    window._enqueue_current()

    assert len(window.download_queue.tasks) == 1
    task = window.download_queue.tasks[0]
    assert task.options.url == "https://example.com/video/123"
    assert task.options.output_format == "mp4"
    assert task.cookie_source == window._selected_cookie_source()
    assert starts == [True]
    assert window.queue_button.text() == "队列 1"
    window.close()


def test_next_queue_task_prepares_cookie_at_run_time(tmp_path, monkeypatch) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(tmp_path / "downloads"))
    window = MainWindow(settings=settings)
    options = window._collect_download_options("https://example.com/video/456")
    task = window.download_queue.add(
        options,
        cookie_source="edge",
        title="队列测试",
    )
    prepared: list[tuple[str, str | None]] = []
    started: list[tuple[DownloadOptions, str, str | None]] = []

    def fake_prepare(url: str, source: str | None) -> tuple[str | None, Path | None]:
        prepared.append((url, source))
        return "edge", None

    monkeypatch.setattr(window, "_prepare_cookie_source", fake_prepare)
    monkeypatch.setattr(
        window,
        "_start_download",
        lambda options, *, title, queue_task_id: started.append(
            (options, title, queue_task_id)
        ),
    )

    window._start_next_queue()

    assert prepared == [(task.options.url, "edge")]
    assert started[0][0].cookie_browser == "edge"
    assert started[0][1:] == ("队列测试", task.id)
    running_task = window.download_queue.get(task.id)
    assert running_task is not None and running_task.status == "running"
    window.close()


def test_download_does_not_block_analysis_or_enqueue(tmp_path, monkeypatch) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(tmp_path / "downloads"))
    window = MainWindow(settings=settings)
    toolchain = Toolchain(
        yt_dlp=CommandSpec(program=Path(sys.executable), prefix_args=("-m", "yt_dlp")),
        ffmpeg=tmp_path / "ffmpeg.exe",
        ffprobe=tmp_path / "ffprobe.exe",
        deno=None,
    )
    window.toolchain = toolchain
    window.runner.toolchain = toolchain
    window.analysis_runner.toolchain = toolchain

    analyzed_requests: list[AnalysisRequest] = []
    monkeypatch.setattr(window.analysis_runner, "analyze", analyzed_requests.append)

    # Simulate an active download in progress
    window.runner._finalized = False
    window._on_download_busy_changed(True)
    window.progress_bar.setRange(0, 1000)
    window.progress_bar.setValue(450)
    window.progress_bar.setFormat("45.0%")
    window.task_status.setText("45.0%　|　2.0 MB/s")

    assert window.url_edit.isEnabled()
    assert window.paste_button.isEnabled()
    assert window.analyze_button.isEnabled()
    assert window.enqueue_button.isEnabled()
    assert window.batch_add_button.isEnabled()
    assert all(card.isEnabled() for card in window.option_cards)
    assert not window.download_button.isEnabled()
    assert window.cancel_button.isEnabled()

    # Analyze a second video while downloading
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData(None))
    window.url_edit.setText("https://example.com/video/next")
    window._analyze()
    assert len(analyzed_requests) == 1
    assert window.progress_bar.value() == 450
    assert window.progress_bar.format() == "45.0%"

    window._analysis_succeeded(
        MediaInfo(
            title="边下边解析的新视频",
            uploader="作者",
            duration=30,
            webpage_url="https://example.com/video/next",
            thumbnail_url=None,
            available_heights=(1080,),
            extractor="Generic",
        )
    )
    assert window.media_title.text() == "边下边解析的新视频"
    assert window.progress_bar.value() == 450

    # Enqueue the newly analyzed video while the first download is still running
    window._enqueue_current()
    assert len(window.download_queue.tasks) == 1
    assert window.download_queue.tasks[0].title == "边下边解析的新视频"
    assert window._queue_active is True

    window.runner._finalized = True
    window.close()


def test_title_resolved_updates_queue_and_history_and_skip_reuses_files(
    tmp_path,
) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    output_dir = tmp_path / "downloads"
    settings.setValue("output_dir", str(output_dir))
    window = MainWindow(settings=settings)

    url = "https://example.com/video/real-title"
    options = window._collect_download_options(url)
    task = window.download_queue.add(options, cookie_source=None, title=url)
    window.download_queue.mark_running(task.id)

    window._active_output_dir = output_dir
    window._active_download_options = options
    window._active_download_title = url
    window._active_queue_task_id = task.id

    window.runner.title_resolved.emit("真实解析标题")
    updated_task = window.download_queue.get(task.id)
    assert updated_task is not None and updated_task.title == "真实解析标题"

    saved_file = str((output_dir / "真实解析标题.mp4").resolve())
    window._download_succeeded((saved_file,))
    entries = window.history_store.list()
    assert len(entries) == 1
    assert entries[0].title == "真实解析标题"
    assert entries[0].output_files == (saved_file,)

    # Second run skipped by archive without prior analysis should reuse file path & title
    window._active_output_dir = output_dir
    window._active_download_options = options
    window._active_download_title = url
    window._last_output_files.clear()
    window._download_skipped("内容已在下载记录中，本次已跳过")

    latest = window.history_store.list()[0]
    assert latest.title == "真实解析标题"
    assert latest.output_files == (saved_file,)
    window.close()


def test_restored_unfinished_queue_is_not_triggered_by_analysis(
    tmp_path,
    monkeypatch,
) -> None:
    app = ensure_qapp()
    settings_path = tmp_path / "settings.ini"
    queue_path = tmp_path / "queue.json"
    output_dir = tmp_path / "downloads"

    # Seed an unfinished task from a previous session
    from video_downloader.task_queue import DownloadQueue

    seeded_queue = DownloadQueue(queue_path)
    seeded_queue.add(
        DownloadOptions(url="https://example.com/old-pending", output_dir=output_dir),
        cookie_source=None,
        title="旧队列任务",
    )

    settings = QSettings(str(settings_path), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(output_dir))
    window = MainWindow(settings=settings, queue_path=queue_path)
    assert window.download_queue.pending_count == 1
    assert window._queue_active is False

    started_downloads: list[str | None] = []
    monkeypatch.setattr(
        window,
        "_start_download",
        lambda options, *, title, queue_task_id: started_downloads.append(queue_task_id),
    )
    monkeypatch.setattr(window, "_prompt_unfinished_queue", lambda _count: "later")

    window._check_unfinished_queue_on_startup()
    assert window._queue_active is False
    assert started_downloads == []

    # Completing analysis must NOT start the old queue
    window.analysis_runner._finalized = False
    window.analysis_runner._finish()
    app.processEvents()
    assert started_downloads == []
    assert window.download_queue.next_pending() is not None
    window.close()


def test_ffmpeg_is_only_required_when_options_need_it(tmp_path, monkeypatch) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(tmp_path / "downloads"))
    window = MainWindow(settings=settings)
    no_ffmpeg_toolchain = Toolchain(
        yt_dlp=CommandSpec(program=Path(sys.executable), prefix_args=("-m", "yt_dlp")),
        ffmpeg=None,
        ffprobe=None,
        deno=None,
    )
    window.toolchain = no_ffmpeg_toolchain
    window.runner.toolchain = no_ffmpeg_toolchain

    launched: list[DownloadOptions] = []
    monkeypatch.setattr(window.runner, "download", launched.append)

    mp4_options = window._collect_download_options("https://example.com/video/mp4")
    assert mp4_options.requires_ffmpeg is True
    with pytest.raises(OptionValidationError, match="FFmpeg"):
        window._start_download(mp4_options, title="MP4", queue_task_id=None)
    assert launched == []

    window.output_format_combo.setCurrentIndex(
        window.output_format_combo.findData("auto")
    )
    window.subtitle_combo.setCurrentIndex(window.subtitle_combo.findData("none"))
    window._embed_media_info = False
    auto_options = window._collect_download_options("https://example.com/video/auto")
    assert auto_options.requires_ffmpeg is False

    window._start_download(auto_options, title="Auto", queue_task_id=None)
    assert len(launched) == 1
    assert launched[0].output_format == "auto"
    window.close()


def test_custom_cookie_file_option_and_validation(tmp_path) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)

    file_index = window.cookie_combo.findData("file")
    assert file_index >= 0
    assert "cookies.txt" in window.cookie_combo.itemText(file_index)

    cookie_path = tmp_path / "my_cookies.txt"
    cookie_path.write_text(
        "# Netscape HTTP Cookie File\n.example.com\tTRUE\t/\tTRUE\t0\tsid\tabc\n",
        encoding="utf-8",
    )
    assert validate_custom_cookie_file(cookie_path) == cookie_path.resolve()

    binary_path = tmp_path / "bad.bin"
    binary_path.write_bytes(b"\x00\x01\x02")
    with pytest.raises(OptionValidationError, match="二进制"):
        validate_custom_cookie_file(binary_path)

    window._custom_cookie_file = str(cookie_path)
    window.cookie_combo.setCurrentIndex(file_index)
    assert not window.choose_cookie_file_button.isHidden()
    assert window.verify_douyin_button.isHidden()
    assert "my_cookies.txt" in window.cookie_combo.itemText(file_index)
    browser, prepared_file = window._prepare_cookie_source("https://example.com/video")
    assert browser is None
    assert prepared_file == cookie_path.resolve()
    window.close()


def test_app_update_download_can_be_cancelled_from_main_window(
    tmp_path,
    monkeypatch,
) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    cancelled: list[bool] = []
    monkeypatch.setattr(window.app_updater, "cancel", lambda: cancelled.append(True))

    window._app_download_started()
    assert window.cancel_button.isEnabled()
    assert window.cancel_button.text() == "取消更新"
    assert not window.download_button.isEnabled()
    assert not window.enqueue_button.isEnabled()

    window.cancel_button.click()
    assert cancelled == [True]

    window._app_download_finished(
        AppUpdateResult(status="cancelled", message="已取消软件更新下载。")
    )
    assert window.cancel_button.text() == "取消任务"
    assert not window.cancel_button.isEnabled()
    assert window.progress_bar.format() == "已取消更新"
    assert window.enqueue_button.isEnabled()
    window.close()


def test_preview_card_displays_specs_thumbnail_and_accepts_dropped_urls(
    tmp_path,
    monkeypatch,
) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    loaded_thumbs: list[tuple[str | None, str | None]] = []

    def fake_load(url: str | None, *, proxy: str | None = None) -> int:
        loaded_thumbs.append((url, proxy))
        return 1

    monkeypatch.setattr(window.thumbnail_loader, "load", fake_load)
    window._proxy = "http://127.0.0.1:7890"

    window._analysis_succeeded(
        MediaInfo(
            title="增强预览视频",
            uploader="测试UP主",
            duration=125,
            webpage_url="https://example.com/watch?v=preview",
            thumbnail_url="https://example.com/thumb.jpg",
            available_heights=(2160, 1080),
            extractor="YouTube",
            max_fps=60,
            video_codec="AV1",
            filesize_approx=50 * 1024 * 1024,
        )
    )

    meta_text = window.media_meta.text()
    assert "60 FPS" in meta_text
    assert "AV1" in meta_text
    assert "50.0 MB" in meta_text
    assert not window.media_specs_widget.isHidden()
    assert loaded_thumbs == [("https://example.com/thumb.jpg", "http://127.0.0.1:7890")]

    image = QImage(320, 180, QImage.Format.Format_RGBA8888)
    image.fill(QColor(25, 110, 210))
    window._on_thumbnail_loaded("https://example.com/thumb.jpg", QPixmap.fromImage(image))
    pixmap = window.media_thumbnail.pixmap()
    assert pixmap is not None and not pixmap.isNull()
    assert (pixmap.width(), pixmap.height()) == (160, 90)

    # Verify drag-and-drop URL extraction & dropEvent handling
    share_mime = QMimeData()
    share_mime.setText("7.43 复制打开抖音看看作品 https://v.douyin.com/iYtest123/ 精彩内容")
    assert extract_dropped_url(share_mime) == "https://v.douyin.com/iYtest123/"

    local_file_mime = QMimeData()
    local_file_mime.setUrls([QUrl.fromLocalFile(str(tmp_path / "local.mp4"))])
    assert extract_dropped_url(local_file_mime) is None

    url_mime = QMimeData()
    url_mime.setUrls([QUrl("https://www.youtube.com/watch?v=dragged")])
    drop_event = QDropEvent(
        QPointF(20.0, 20.0),
        Qt.DropAction.CopyAction,
        url_mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    window.dropEvent(drop_event)
    assert window.url_edit.text() == "https://www.youtube.com/watch?v=dragged"
    window.close()


def test_proxy_passthrough_and_queue_handoff_after_active_download(
    tmp_path,
    monkeypatch,
) -> None:
    app = ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(tmp_path / "downloads"))
    settings.setValue("proxy", "http://127.0.0.1:7890")
    window = MainWindow(settings=settings)
    toolchain = Toolchain(
        yt_dlp=CommandSpec(program=Path(sys.executable), prefix_args=("-m", "yt_dlp")),
        ffmpeg=tmp_path / "ffmpeg.exe",
        ffprobe=tmp_path / "ffprobe.exe",
        deno=None,
    )
    window.toolchain = toolchain
    window.runner.toolchain = toolchain
    window.analysis_runner.toolchain = toolchain

    assert window._proxy == "http://127.0.0.1:7890"

    ytdlp_proxies: list[str | None] = []
    app_proxies: list[str | None] = []

    def fake_ytdlp_check(_cmd: object, *, proxy: str | None = None) -> bool:
        ytdlp_proxies.append(proxy)
        return True

    def fake_app_check(*, proxy: str | None = None) -> bool:
        app_proxies.append(proxy)
        return True

    monkeypatch.setattr(window.ytdlp_updater, "check", fake_ytdlp_check)
    monkeypatch.setattr(window.app_updater, "check", fake_app_check)
    window._check_ytdlp_update(manual=True)
    window._check_app_update(manual=True)
    assert ytdlp_proxies == ["http://127.0.0.1:7890"]
    assert app_proxies == ["http://127.0.0.1:7890"]

    launched_downloads: list[DownloadOptions] = []
    monkeypatch.setattr(window.runner, "download", launched_downloads.append)
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData(None))

    # Simulate an active manual download, then enqueue a new URL mid-download
    window.runner._finalized = False
    window._on_download_busy_changed(True)
    window.url_edit.setText("https://example.com/queued-during-download")
    window._enqueue_current()
    assert len(launched_downloads) == 0

    # Finishing the active download should automatically hand off to the queued task
    window.runner._finish()
    app.processEvents()

    assert window.runner._finalized is True or len(launched_downloads) == 1
    assert len(launched_downloads) == 1
    assert launched_downloads[0].url == "https://example.com/queued-during-download"
    assert launched_downloads[0].proxy == "http://127.0.0.1:7890"
    window.close()


def test_smart_share_url_paste_subtitle_toggle_and_log_controls(
    tmp_path,
    monkeypatch,
) -> None:
    app = ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(tmp_path / "downloads"))
    window = MainWindow(settings=settings)

    # Subtitle language combo disables when subtitle_mode == 'none' and enables otherwise
    assert window.subtitle_combo.currentData() == "none"
    assert not window.language_combo.isEnabled()
    window.subtitle_combo.setCurrentIndex(window.subtitle_combo.findData("manual"))
    assert window.language_combo.isEnabled()

    # Smart clipboard paste extracts clean URL from social share copy
    app.clipboard().setText("4.89 复制打开抖音看看 https://v.douyin.com/iShare99/ 精彩视频！")
    window._paste_url()
    assert window.url_edit.text() == "https://v.douyin.com/iShare99/"

    # Direct input containing share text is also cleaned on resolution
    window.url_edit.setText("【合集】教程分享 https://www.bilibili.com/video/BV1test/")
    assert window._resolve_input_url() == "https://www.bilibili.com/video/BV1test/"
    assert window.url_edit.text() == "https://www.bilibili.com/video/BV1test/"

    # Log copy and clear buttons
    window._append_log("第一行日志")
    window._append_log("第二行日志")
    window.copy_log_button.click()
    assert "第一行日志" in app.clipboard().text()
    window.clear_log_button.click()
    assert window.log_output.toPlainText() == ""

    # Open folder button highlights newly downloaded file when available
    out_dir = (tmp_path / "downloads").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    saved_mp4 = out_dir / "demo.mp4"
    saved_mp4.write_bytes(b"video")
    window.output_edit.setText(str(out_dir))
    window._last_output_files = [saved_mp4]
    revealed: list[Path] = []

    def fake_reveal(path: Path) -> bool:
        revealed.append(path)
        return True

    monkeypatch.setattr(
        "video_downloader.main_window.reveal_file_in_explorer",
        fake_reveal,
    )
    window._open_output_dir()
    assert revealed == [saved_mp4]
    window.close()


def test_auto_analyze_on_paste_dynamic_quality_sizes_and_bilibili_hd_tip(
    tmp_path,
    monkeypatch,
) -> None:
    app = ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(tmp_path / "downloads"))
    window = MainWindow(settings=settings)
    toolchain = Toolchain(
        yt_dlp=CommandSpec(program=Path(sys.executable), prefix_args=("-m", "yt_dlp")),
        ffmpeg=tmp_path / "ffmpeg.exe",
        ffprobe=tmp_path / "ffprobe.exe",
        deno=None,
    )
    window.toolchain = toolchain
    window.analysis_runner.toolchain = toolchain
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData(None))
    analyzed: list[AnalysisRequest] = []
    monkeypatch.setattr(window.analysis_runner, "analyze", analyzed.append)

    window.show()
    app.processEvents()

    app.clipboard().setText("【B站课程】https://www.bilibili.com/video/BV1demo123/")
    window._paste_url()
    app.processEvents()
    assert len(analyzed) == 1
    assert analyzed[0].url == "https://www.bilibili.com/video/BV1demo123/"

    # Bilibili <=480p without cookies displays friendly scan-to-unlock-HD tip
    window._analysis_succeeded(
        MediaInfo(
            title="B站测试视频",
            uploader="UP主",
            duration=180,
            webpage_url="https://www.bilibili.com/video/BV1demo123/",
            thumbnail_url=None,
            available_heights=(480, 360),
            height_sizes=((480, 20 * 1024 * 1024), (360, 10 * 1024 * 1024)),
            filesize_approx=20 * 1024 * 1024,
            extractor="BiliBili",
        )
    )
    assert "扫码即可解锁 1080P/4K 高清" in window.task_status.text()
    assert window.quality_combo.count() == 3
    assert "20.0 MB" in window.quality_combo.itemText(1)
    assert window.quality_combo.itemData(1) == 480

    # Collapsible log drawer toggles visibility cleanly
    assert window.log_output.isHidden()
    window.toggle_log_button.click()
    assert not window.log_output.isHidden()
    assert not window.copy_log_button.isHidden()
    window.close()


def test_smart_duplicate_bypass_and_force_redownload_button(
    tmp_path,
    monkeypatch,
) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    out_dir = tmp_path / "downloads"
    out_dir.mkdir()
    settings.setValue("output_dir", str(out_dir))
    window = MainWindow(settings=settings)
    toolchain = Toolchain(
        yt_dlp=CommandSpec(program=Path(sys.executable), prefix_args=("-m", "yt_dlp")),
        ffmpeg=tmp_path / "ffmpeg.exe",
        ffprobe=tmp_path / "ffprobe.exe",
        deno=None,
    )
    window.toolchain = toolchain
    window.runner.toolchain = toolchain
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData(None))

    url = "https://example.com/video/dup-check"
    video_file = out_dir / "saved.mp4"
    video_file.write_bytes(b"mp4data")
    window.history_store.add(
        url=url,
        title="已保存视频",
        status="success",
        output_dir=out_dir,
        output_files=(str(video_file),),
        media_kind="video",
        output_format="mp4",
    )

    # Normal video download while file exists keeps prevent_duplicates=True
    normal_opts = window._collect_download_options(url)
    assert normal_opts.prevent_duplicates is True
    assert normal_opts.archive_file == window._archive_path

    # Switching to audio mode bypasses duplicate skip when only video was saved
    window.media_kind_combo.setCurrentIndex(window.media_kind_combo.findData("audio"))
    audio_opts = window._collect_download_options(url)
    assert audio_opts.prevent_duplicates is False
    window.media_kind_combo.setCurrentIndex(window.media_kind_combo.findData("video"))

    # Deleting the local file automatically bypasses duplicate archive
    video_file.unlink()
    deleted_opts = window._collect_download_options(url)
    assert deleted_opts.prevent_duplicates is False

    # Restoring file and triggering history redownload bypasses duplicate archive once
    video_file.write_bytes(b"mp4data")
    window._load_history_url(url)
    redownload_opts = window._collect_download_options(url)
    assert redownload_opts.prevent_duplicates is False

    # When skipped, both Play and Force-Redownload buttons appear and work
    launched: list[DownloadOptions] = []
    monkeypatch.setattr(window.runner, "download", launched.append)
    window.url_edit.setText(url)
    window._active_output_dir = out_dir
    window._active_download_options = normal_opts
    window._active_download_title = "已保存视频"
    window._download_skipped("内容已在下载记录中，本次已跳过")

    assert not window.play_file_button.isHidden()
    assert not window.force_redownload_button.isHidden()
    window.force_redownload_button.click()
    assert len(launched) == 1
    assert launched[0].prevent_duplicates is False
    window.close()


def test_dependency_auto_install_progress_cancellation_and_badge_refresh(
    tmp_path,
    monkeypatch,
) -> None:
    ensure_qapp()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(tmp_path / "downloads"))
    settings.setValue("proxy", "http://127.0.0.1:7890")
    window = MainWindow(settings=settings)

    incomplete = Toolchain(
        yt_dlp=CommandSpec(program=Path(sys.executable), prefix_args=("-m", "yt_dlp")),
        ffmpeg=None,
        ffprobe=None,
        deno=None,
    )
    complete = Toolchain(
        yt_dlp=CommandSpec(program=Path(sys.executable), prefix_args=("-m", "yt_dlp")),
        ffmpeg=tmp_path / "ffmpeg.exe",
        ffprobe=tmp_path / "ffprobe.exe",
        deno=tmp_path / "deno.exe",
        ffmpeg_source="自动补充",
        deno_source="自动补充 2.9.8",
    )
    monkeypatch.setattr("video_downloader.main_window.discover_toolchain", lambda: incomplete)
    window._apply_updated_toolchain()
    assert window.dependency_label.text() == "依赖缺失"

    used_proxies: list[str | None] = []

    def fake_install_missing(_tc: Toolchain, *, proxy: str | None = None) -> bool:
        used_proxies.append(proxy)
        return True

    monkeypatch.setattr(
        window.dependency_installer,
        "install_missing",
        fake_install_missing,
    )
    window._check_dependencies(manual=False)
    assert used_proxies == ["http://127.0.0.1:7890"]

    cancelled: list[bool] = []
    monkeypatch.setattr(
        window.dependency_installer,
        "cancel",
        lambda: cancelled.append(True),
    )

    window._dependency_install_started(("ffmpeg", "deno"))
    assert window.update_menu_button.text() == "补齐中…"
    assert window.cancel_button.isEnabled()
    assert window.cancel_button.text() == "取消补齐"

    window._dependency_install_progress("ffmpeg", 1, 2, 50 * 1024 * 1024, 100 * 1024 * 1024)
    assert window.progress_bar.value() == 500
    assert "FFmpeg" in window.progress_bar.format()

    window.cancel_button.click()
    assert cancelled == [True]

    monkeypatch.setattr("video_downloader.main_window.discover_toolchain", lambda: complete)
    window._dependency_install_finished(
        DependencyInstallResult(
            status="installed",
            installed=("ffmpeg", "deno"),
            message="缺失依赖已自动补齐：FFmpeg、Deno。",
        )
    )
    assert window.dependency_label.text() == "环境就绪"
    assert window.cancel_button.text() == "取消任务"
    assert not window.cancel_button.isEnabled()
    window.close()

