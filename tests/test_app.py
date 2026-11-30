import gc
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from app import bind_auto_download, build_argument_parser
from video_downloader.app_paths import is_running_from_unextracted_archive
from video_downloader.main_window import MainWindow
from video_downloader.models import MediaInfo


def test_startup_arguments_accept_explicit_cookie_and_auto_download() -> None:
    options = build_argument_parser().parse_args(
        [
            "--url",
            "https://www.douyin.com/video/123",
            "--cookie-browser",
            "chrome",
            "--auto-download",
        ]
    )

    assert options.url == "https://www.douyin.com/video/123"
    assert options.cookie_browser == "chrome"
    assert options.auto_download is True


def test_startup_arguments_do_not_read_browser_cookie_by_default() -> None:
    options = build_argument_parser().parse_args([])

    assert options.cookie_browser is None
    assert options.auto_download is False
    assert options.restart_after_pid == 0
    assert options.verify_douyin is False


def test_internal_restart_arguments_are_accepted() -> None:
    options = build_argument_parser().parse_args(
        ["--restart-after-pid", "1234", "--verify-douyin"]
    )

    assert options.restart_after_pid == 1234
    assert options.verify_douyin is True


def test_auto_download_signal_is_single_shot_on_analysis_runner(
    tmp_path,
    monkeypatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    triggered: list[int] = []
    monkeypatch.setattr(window, "_download", lambda: triggered.append(1))

    bind_auto_download(window)
    gc.collect()

    sample = MediaInfo(
        title="测试自动下载",
        uploader="作者",
        duration=12,
        webpage_url="https://example.com/video/1",
        thumbnail_url=None,
        available_heights=(1080,),
        extractor="Generic",
    )
    window.analysis_runner.analysis_succeeded.emit(sample)
    app.processEvents()
    window.analysis_runner.analysis_succeeded.emit(sample)
    app.processEvents()

    assert len(triggered) == 1
    window.close()


def test_detects_unextracted_archive_temp_paths(tmp_path) -> None:
    assert is_running_from_unextracted_archive(frozen=False) is False

    # Missing _internal directory in frozen mode triggers guard
    bare_exe = tmp_path / "VideoDownloader" / "VideoDownloader.exe"
    bare_exe.parent.mkdir(parents=True)
    bare_exe.write_bytes(b"exe")
    assert is_running_from_unextracted_archive(bare_exe, frozen=True, temp_root=tmp_path) is True

    # Extracted normally outside temp archive folders passes cleanly
    normal_dir = tmp_path / "Desktop" / "VideoDownloader"
    (normal_dir / "_internal").mkdir(parents=True)
    normal_exe = normal_dir / "VideoDownloader.exe"
    normal_exe.write_bytes(b"exe")
    assert (
        is_running_from_unextracted_archive(
            normal_exe,
            frozen=True,
            temp_root=tmp_path / "Temp",
        )
        is False
    )

    # Running inside Explorer/WinRAR/7-Zip temp preview folder triggers guard
    temp_root = tmp_path / "Temp"
    zip_temp_dir = temp_root / "Temp1_VideoDownloader-v1.1.1-win-x64.zip" / "VideoDownloader"
    (zip_temp_dir / "_internal").mkdir(parents=True)
    zip_exe = zip_temp_dir / "VideoDownloader.exe"
    zip_exe.write_bytes(b"exe")
    assert (
        is_running_from_unextracted_archive(
            zip_exe,
            frozen=True,
            temp_root=temp_root,
        )
        is True
    )
