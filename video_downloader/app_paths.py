from __future__ import annotations

from pathlib import Path
import sys

from PySide6.QtCore import QStandardPaths


def user_data_root() -> Path:
    data_root = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.GenericDataLocation
    )
    return (
        Path(data_root or str(Path.home() / ".video-downloader"))
        / "LocalVideoTools"
        / "VideoDownloader"
    )


def managed_updates_dir() -> Path:
    return user_data_root() / "updates"


def queue_state_path() -> Path:
    return user_data_root() / "queue.json"


def history_database_path() -> Path:
    return user_data_root() / "history.sqlite3"


def asset_path(filename: str) -> Path:
    """Resolve a bundled asset in source runs and future PyInstaller builds."""

    bundle_root = getattr(sys, "_MEIPASS", None)
    base = Path(bundle_root) if bundle_root else Path(__file__).resolve().parent.parent
    return base / "assets" / filename
