import os
from pathlib import Path
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QScrollArea

from video_downloader.main_window import MainWindow
from video_downloader.douyin_auth import WEBENGINE_AVAILABLE
from video_downloader.models import MediaInfo
from video_downloader.styles import APP_STYLE


def test_settings_controls_do_not_collapse_at_minimum_window_size(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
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
        window.language_combo,
        window.cookie_combo,
        window.fragment_spin,
        window.playlist_checkbox,
        window.filename_combo,
        window.rate_limit_combo,
        window.embed_media_info_checkbox,
        window.prevent_duplicates_checkbox,
    )

    assert all(control.height() >= 36 for control in controls)
    assert all(
        control.parentWidget().height() >= 66
        for control in controls
        if control is not window.cookie_combo
    )
    assert window.cookie_combo.parentWidget().height() >= 36
    assert window.findChild(QScrollArea, "contentScroll") is not None
    assert window.findChild(QScrollArea, "settingsScroll") is not None
    assert window.windowTitle() == "视频下载器"
    assert window.output_format_combo.currentData() == "mp4"
    assert window.output_format_combo.currentText() == "MP4（推荐）"
    assert window.filename_combo.currentData() == "title_id"
    assert window.rate_limit_combo.currentData() is None
    assert window.prevent_duplicates_checkbox.isChecked()
    assert not window.playlist_range_widget.isEnabled()
    window.playlist_checkbox.setChecked(True)
    assert window.playlist_range_widget.isEnabled()
    assert window.playlist_start_spin.width() >= 150
    assert window.playlist_end_spin.width() >= 150
    if WEBENGINE_AVAILABLE:
        assert window.cookie_combo.currentData() == "builtin"
        assert window.verify_douyin_button.isEnabled()
        assert window.clear_douyin_button.isEnabled()
        assert window.cookie_combo.width() >= 300
        assert window.verify_douyin_button.text() == "打开验证"
        assert window.clear_douyin_button.text() == "清除数据"
    assert window.auto_update_action.isChecked()
    assert window.auto_update_app_action.isChecked()
    assert window.check_update_action.text() == "立即检查更新"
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
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData(None))
    scheduled = []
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
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData("chrome"))
    shown = []
    scheduled = []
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
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData(None))
    callback_busy_states = []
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
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    window.cookie_combo.setCurrentIndex(window.cookie_combo.findData(None))
    scheduled = []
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
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    scheduled = []
    shown_retries = []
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
    app = QApplication.instance() or QApplication([])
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
    app = QApplication.instance() or QApplication([])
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
    app = QApplication.instance() or QApplication([])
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
        )
    )

    assert window.playlist_start_spin.minimum() == 1
    assert window.playlist_start_spin.maximum() == 6
    assert window.playlist_start_spin.value() == 1
    assert window.playlist_end_spin.minimum() == 1
    assert window.playlist_end_spin.maximum() == 6
    assert window.playlist_end_spin.value() == 6
    assert window.playlist_range_widget.isEnabled()
    assert window.playlist_range_label.text() == "列表范围 · 共 6 个"
    assert "共 6 个视频" in window.media_meta.text()
    window.playlist_start_spin.setValue(4)
    assert window.playlist_end_spin.minimum() == 4
    window.close()


def test_current_url_can_be_added_to_persistent_queue(tmp_path, monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(tmp_path / "downloads"))
    window = MainWindow(settings=settings)
    window.url_edit.setText("https://example.com/video/123")
    starts = []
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
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("output_dir", str(tmp_path / "downloads"))
    window = MainWindow(settings=settings)
    options = window._collect_download_options("https://example.com/video/456")
    task = window.download_queue.add(
        options,
        cookie_source="edge",
        title="队列测试",
    )
    prepared = []
    started = []
    monkeypatch.setattr(
        window,
        "_prepare_cookie_source",
        lambda url, source: prepared.append((url, source)) or ("edge", None),
    )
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
    assert window.download_queue.get(task.id).status == "running"
    window.close()
