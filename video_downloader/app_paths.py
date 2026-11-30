from __future__ import annotations

import os
import sys
from pathlib import Path

try:
    from PySide6.QtCore import QStandardPaths
except ImportError:  # pragma: no cover - fallback when Qt is unavailable
    QStandardPaths = None  # type: ignore[assignment,misc]


def _default_generic_data_root() -> str:
    if QStandardPaths is not None:
        location = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.GenericDataLocation
        )
        if location:
            return location
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            return local_app_data
    return str(Path.home() / ".video-downloader")


def user_data_root() -> Path:
    return (
        Path(_default_generic_data_root())
        / "LocalVideoTools"
        / "VideoDownloader"
    )


def managed_updates_dir() -> Path:
    return user_data_root() / "updates"


def temp_cookies_dir() -> Path:
    return user_data_root() / "temp_cookies"


def queue_state_path() -> Path:
    return user_data_root() / "queue.json"


def history_database_path() -> Path:
    return user_data_root() / "history.sqlite3"


def download_archive_path() -> Path:
    return user_data_root() / "download-archive.txt"


_ARCHIVE_TEMP_MARKERS = (
    "temp1_",
    "temp2_",
    "temp3_",
    "7zo",
    "7ze",
    "rar$",
    "bandizip",
    "peazip",
    "wz",
)


def is_running_from_unextracted_archive(
    executable: Path | None = None,
    *,
    frozen: bool | None = None,
    temp_root: Path | None = None,
) -> bool:
    """Detect whether the portable EXE was launched directly inside an archive viewer's temp folder."""

    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if not is_frozen:
        return False
    exe_path = (executable or Path(sys.executable)).expanduser().resolve()
    app_dir = exe_path.parent
    if not (app_dir / "_internal").is_dir():
        return True

    raw_temp = (
        str(temp_root)
        if temp_root is not None
        else (os.environ.get("TEMP") or os.environ.get("TMP") or "")
    ).strip()
    if not raw_temp:
        return False
    try:
        resolved_temp = Path(raw_temp).expanduser().resolve()
    except OSError:
        return False
    if not exe_path.is_relative_to(resolved_temp):
        return False

    rel_parts = [part.lower() for part in exe_path.relative_to(resolved_temp).parts[:-1]]
    return any(
        part.endswith((".zip", ".rar", ".7z"))
        or any(part.startswith(marker) for marker in _ARCHIVE_TEMP_MARKERS)
        for part in rel_parts
    )


def asset_path(filename: str) -> Path:
    """Resolve a bundled asset in source runs and PyInstaller builds."""

    bundle_root = getattr(sys, "_MEIPASS", None)
    base = Path(bundle_root) if bundle_root else Path(__file__).resolve().parent.parent
    return base / "assets" / filename
