from __future__ import annotations

import argparse
import os
import sys
import time

from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from video_downloader import __version__
from video_downloader.app_paths import (
    asset_path,
    is_running_from_unextracted_archive,
)
from video_downloader.main_window import MainWindow
from video_downloader.settings_store import (
    SETTINGS_APPLICATION,
    SETTINGS_ORGANIZATION,
)
from video_downloader.styles import APP_STYLE


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="视频下载器")
    parser.add_argument("--url", help="启动后预填的视频页面地址")
    parser.add_argument(
        "--cookie-browser",
        choices=("chrome", "edge", "firefox"),
        help="经用户授权后读取的浏览器 Cookie 来源",
    )
    parser.add_argument(
        "--auto-download",
        action="store_true",
        help="自动分析，并在分析成功后开始下载",
    )
    parser.add_argument(
        "--restart-after-pid",
        type=int,
        default=0,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--verify-douyin",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    return parser


def wait_for_process_exit(pid: int, timeout_ms: int = 20_000) -> None:
    """Wait for the old app process before reopening its WebEngine profile."""

    if pid <= 0 or pid == os.getpid():
        return
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        synchronize = 0x00100000
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = (
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        )
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.OpenProcess(synchronize, False, pid)
        if handle:
            try:
                kernel32.WaitForSingleObject(handle, max(0, timeout_ms))
            finally:
                kernel32.CloseHandle(handle)
        return

    deadline = time.monotonic() + max(0, timeout_ms) / 1000
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.05)


def bind_auto_download(window: MainWindow) -> None:
    """Trigger download once after the initial startup analysis succeeds."""

    def _trigger_once(_info: object) -> None:
        QTimer.singleShot(0, window._download)

    window.analysis_runner.analysis_succeeded.connect(
        _trigger_once,
        Qt.ConnectionType.SingleShotConnection,
    )


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    options, qt_args = build_argument_parser().parse_known_args(raw_args)
    wait_for_process_exit(options.restart_after_pid)
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication([sys.argv[0], *qt_args])
    # Keep the internal application name ASCII-safe for Qt WebEngine data paths.
    # The user-facing window title remains Chinese.
    app.setApplicationName(SETTINGS_APPLICATION)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(SETTINGS_ORGANIZATION)
    app.setStyle("Fusion")
    default_font = QFont("Microsoft YaHei UI", 10)
    default_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(default_font)
    app.setWindowIcon(QIcon(str(asset_path("app-icon.ico"))))
    app.setStyleSheet(APP_STYLE)

    if is_running_from_unextracted_archive():
        QMessageBox.warning(
            None,
            "请先完整解压后再运行",
            "检测到您可能直接在压缩包窗口内双击打开了软件，或缺少必要的运行目录。\n\n"
            "请先将整个 VideoDownloader 压缩包完整解压到桌面或普通文件夹后，"
            "再双击里面的 VideoDownloader.exe 启动。",
        )
        return 1

    window = MainWindow()
    if options.url:
        window.url_edit.setText(options.url)
    if options.cookie_browser:
        cookie_index = window.cookie_combo.findData(options.cookie_browser)
        if cookie_index >= 0:
            window.cookie_combo.setCurrentIndex(cookie_index)
    if options.auto_download or options.verify_douyin:
        window.suppress_startup_queue_prompt()
    if options.auto_download:
        bind_auto_download(window)
    window.show()
    if options.verify_douyin:
        QTimer.singleShot(250, window._open_douyin_auth)
    if options.auto_download:
        QTimer.singleShot(0, window._analyze)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
