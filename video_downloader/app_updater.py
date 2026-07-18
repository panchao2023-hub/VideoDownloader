from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from threading import Thread
from typing import Callable
from urllib.request import Request, urlopen
import zipfile

from PySide6.QtCore import QObject, Signal

from .app_paths import user_data_root
from .updater import is_newer_version


LATEST_RELEASE_API = (
    "https://api.github.com/repos/panchao2023-hub/VideoDownloader/releases/latest"
)
RELEASE_DOWNLOAD_PREFIX = (
    "https://github.com/panchao2023-hub/VideoDownloader/releases/download/"
)
USER_AGENT = "VideoDownloader/1.1"
MAX_METADATA_BYTES = 2 * 1024 * 1024
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class AppUpdateResult:
    status: str
    current_version: str = ""
    latest_version: str = ""
    release_url: str = ""
    asset_url: str = ""
    asset_name: str = ""
    expected_sha256: str = ""
    downloaded_path: Path | None = None
    message: str = ""


def _fetch_metadata(url: str, limit: int = MAX_METADATA_BYTES) -> bytes:
    request = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urlopen(request, timeout=25) as response:
        payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("软件更新元数据超过安全大小限制。")
    return payload


def parse_release(release: dict, current_version: str) -> AppUpdateResult:
    raw_tag = str(release.get("tag_name") or "")
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", raw_tag):
        raise ValueError("GitHub Release 中的软件版本号无效。")
    latest_version = raw_tag.removeprefix("v")
    release_url = str(release.get("html_url") or "")
    if not release_url.startswith(
        "https://github.com/panchao2023-hub/VideoDownloader/releases/"
    ):
        raise ValueError("软件更新页面不是项目的 GitHub Release 地址。")
    if not is_newer_version(latest_version, current_version):
        return AppUpdateResult(
            status="up_to_date",
            current_version=current_version,
            latest_version=latest_version,
            release_url=release_url,
            message=f"当前软件 {current_version} 已是最新版本。",
        )

    expected_name = f"VideoDownloader-v{latest_version}-win-x64.zip"
    asset = next(
        (
            item
            for item in release.get("assets") or []
            if isinstance(item, dict) and item.get("name") == expected_name
        ),
        None,
    )
    if not asset:
        raise ValueError(f"Release 中没有找到 {expected_name}。")
    asset_url = str(asset.get("browser_download_url") or "")
    expected_asset_url = (
        f"{RELEASE_DOWNLOAD_PREFIX}v{latest_version}/{expected_name}"
    )
    if asset_url != expected_asset_url:
        raise ValueError("软件更新包不是项目的 GitHub Release 下载地址。")
    digest = str(asset.get("digest") or "")
    expected_sha256 = digest.removeprefix("sha256:").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("Release 更新包缺少有效的 SHA-256 校验值。")
    size = int(asset.get("size") or 0)
    if size <= 0 or size > MAX_ARCHIVE_BYTES:
        raise ValueError("软件更新包大小无效或超过安全限制。")
    return AppUpdateResult(
        status="update_available",
        current_version=current_version,
        latest_version=latest_version,
        release_url=release_url,
        asset_url=asset_url,
        asset_name=expected_name,
        expected_sha256=expected_sha256,
        message=f"发现软件新版本 {latest_version}。",
    )


def perform_app_update_check(
    current_version: str,
    fetch: Callable[[str, int], bytes] = _fetch_metadata,
) -> AppUpdateResult:
    release = json.loads(fetch(LATEST_RELEASE_API, MAX_METADATA_BYTES).decode("utf-8"))
    if not isinstance(release, dict):
        raise ValueError("GitHub Release 返回的数据格式无效。")
    return parse_release(release, current_version)


def download_verified_archive(
    result: AppUpdateResult,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    if result.status != "update_available" or not result.asset_url:
        raise ValueError("没有可下载的软件更新。")
    update_dir = user_data_root() / "updates" / "app"
    update_dir.mkdir(parents=True, exist_ok=True)
    destination = update_dir / result.asset_name
    temporary = update_dir / f"{result.asset_name}.tmp"
    request = Request(result.asset_url, headers={"User-Agent": USER_AGENT})
    digest = hashlib.sha256()
    downloaded = 0
    try:
        with urlopen(request, timeout=60) as response, temporary.open("wb") as output:
            final_url = response.geturl()
            if not final_url.lower().startswith("https://"):
                raise ValueError("软件更新下载被重定向到非 HTTPS 地址。")
            total = int(response.headers.get("Content-Length") or 0)
            if total > MAX_ARCHIVE_BYTES:
                raise ValueError("软件更新包超过安全大小限制。")
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                downloaded += len(chunk)
                if downloaded > MAX_ARCHIVE_BYTES:
                    raise ValueError("软件更新包超过安全大小限制。")
                digest.update(chunk)
                output.write(chunk)
                if progress:
                    progress(downloaded, total)
            output.flush()
            os.fsync(output.fileno())
        if digest.hexdigest().lower() != result.expected_sha256.lower():
            raise ValueError("软件更新包 SHA-256 校验失败，已拒绝安装。")
        validate_portable_archive(temporary)
        os.replace(temporary, destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return destination


def validate_portable_archive(archive: Path) -> None:
    with zipfile.ZipFile(archive) as package:
        names = [name.replace("\\", "/") for name in package.namelist()]
        for name in names:
            path = Path(name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("更新包包含不安全的文件路径。")
            if path.parts and path.parts[0] != "VideoDownloader":
                raise ValueError("更新包目录结构无效。")
        if "VideoDownloader/VideoDownloader.exe" not in names:
            raise ValueError("更新包中缺少 VideoDownloader.exe。")
        if not any(name.startswith("VideoDownloader/_internal/") for name in names):
            raise ValueError("更新包中缺少应用运行时目录。")


def launch_portable_update(
    archive: Path,
    executable: Path,
    current_version: str,
) -> Path:
    executable = executable.resolve()
    target = executable.parent
    if (
        not executable.is_file()
        or executable.name.casefold() != "videodownloader.exe"
        or target.name.casefold() != "videodownloader"
        or not (target / "_internal").is_dir()
        or target.parent == target
    ):
        raise ValueError("当前便携版程序目录无效。")
    validate_portable_archive(archive)
    update_dir = user_data_root() / "updates" / "app"
    update_dir.mkdir(parents=True, exist_ok=True)
    script_path = update_dir / "apply-update.ps1"

    def quoted(path: Path) -> str:
        return str(path).replace("'", "''")

    backup_name = f".{target.name}-backup-v{current_version}"
    script = f"""$ErrorActionPreference = 'Stop'
$archive = '{quoted(archive.resolve())}'
$target = '{quoted(target)}'
$parent = Split-Path -Parent $target
$stage = Join-Path $parent '.VideoDownloader-update-stage'
$backup = Join-Path $parent '{backup_name}'
Wait-Process -Id {os.getpid()} -Timeout 180 -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
if (Test-Path -LiteralPath $stage) {{ Remove-Item -LiteralPath $stage -Recurse -Force }}
Expand-Archive -LiteralPath $archive -DestinationPath $stage -Force
$source = Join-Path $stage 'VideoDownloader'
if (-not (Test-Path -LiteralPath (Join-Path $source 'VideoDownloader.exe') -PathType Leaf)) {{
    throw 'The extracted update does not contain VideoDownloader.exe.'
}}
if (Test-Path -LiteralPath $backup) {{ Remove-Item -LiteralPath $backup -Recurse -Force }}
Move-Item -LiteralPath $target -Destination $backup
try {{
    Move-Item -LiteralPath $source -Destination $target
}} catch {{
    if (-not (Test-Path -LiteralPath $target) -and (Test-Path -LiteralPath $backup)) {{
        Move-Item -LiteralPath $backup -Destination $target
    }}
    throw
}}
Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
Start-Process -FilePath (Join-Path $target 'VideoDownloader.exe')
"""
    script_path.write_text(script, encoding="utf-8-sig")
    subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return script_path


class AppUpdater(QObject):
    check_started = Signal()
    check_finished = Signal(object)
    download_started = Signal()
    download_progress = Signal(object, object)
    download_finished = Signal(object)

    def __init__(self, current_version: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.current_version = current_version
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    def check(self) -> bool:
        if self._running:
            return False
        self._running = True
        self.check_started.emit()
        Thread(target=self._run_check, daemon=True).start()
        return True

    def download(self, result: AppUpdateResult) -> bool:
        if self._running:
            return False
        self._running = True
        self.download_started.emit()
        Thread(target=self._run_download, args=(result,), daemon=True).start()
        return True

    def _run_check(self) -> None:
        try:
            result = perform_app_update_check(self.current_version)
        except Exception as exc:
            result = AppUpdateResult(status="error", message=str(exc))
        self._running = False
        try:
            self.check_finished.emit(result)
        except RuntimeError:
            pass

    def _run_download(self, result: AppUpdateResult) -> None:
        try:
            path = download_verified_archive(
                result,
                progress=lambda downloaded, total: self.download_progress.emit(
                    downloaded, total
                ),
            )
            finished = replace(
                result,
                status="downloaded",
                downloaded_path=path,
                message=f"软件更新 {result.latest_version} 已下载并通过校验。",
            )
        except Exception as exc:
            finished = AppUpdateResult(status="error", message=str(exc))
        self._running = False
        try:
            self.download_finished.emit(finished)
        except RuntimeError:
            pass
