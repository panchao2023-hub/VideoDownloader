from __future__ import annotations

import argparse
import sys

from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from video_downloader.app_paths import asset_path
from video_downloader import __version__
from video_downloader.main_window import MainWindow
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
    return parser


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    options, qt_args = build_argument_parser().parse_known_args(raw_args)
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication([sys.argv[0], *qt_args])
    # Keep the internal application name ASCII-safe for Qt WebEngine data paths.
    # The user-facing window title remains Chinese.
    app.setApplicationName("VideoDownloader")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("LocalVideoTools")
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setWindowIcon(QIcon(str(asset_path("app-icon.ico"))))
    app.setStyleSheet(APP_STYLE)

    window = MainWindow()
    if options.url:
        window.url_edit.setText(options.url)
    if options.cookie_browser:
        cookie_index = window.cookie_combo.findData(options.cookie_browser)
        if cookie_index >= 0:
            window.cookie_combo.setCurrentIndex(cookie_index)
    if options.auto_download:
        window.runner.analysis_succeeded.connect(
            lambda _info: QTimer.singleShot(0, window._download)
        )
    window.show()
    if options.auto_download:
        QTimer.singleShot(0, window._analyze)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
