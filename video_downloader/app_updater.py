from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import subprocess
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any
from urllib.request import Request

from PySide6.QtCore import QObject, Signal

from .app_paths import user_data_root
from .models import validate_proxy_url
from .network import (
    TransferCancelledError,
    build_url_opener,
    fetch_url_bytes,
    is_socks_proxy,
)
from .updater import is_newer_version, parse_sha256

LATEST_RELEASE_API = (
    "https://api.github.com/repos/panchao2023-hub/VideoDownloader/releases/latest"
)
RELEASE_DOWNLOAD_PREFIX = (
    "https://github.com/panchao2023-hub/VideoDownloader/releases/download/"
)
USER_AGENT = "VideoDownloader/1.1"
MAX_METADATA_BYTES = 2 * 1024 * 1024
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
CHECKSUM_ASSET_NAMES = ("SHA256SUMS", "SHA256SUMS.txt", "SHA2-256SUMS")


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


def _fetch_metadata(
    url: str,
    limit: int = MAX_METADATA_BYTES,
    *,
    proxy: str | None = None,
    cancel_event: Event | None = None,
) -> bytes:
    try:
        return fetch_url_bytes(
            url,
            limit,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": USER_AGENT,
                "X-GitHub-Api-Version": "2022-11-28",
            },
            proxy=proxy,
            timeout=25,
            require_https=True,
            cancel_event=cancel_event,
        )
    except ValueError as exc:
        if "响应数据大小超过安全限制" in str(exc):
            raise ValueError("软件更新元数据超过安全大小限制。") from exc
        raise


def _parse_checksum_fallback(checksum_text: str, filename: str) -> str:
    try:
        return parse_sha256(checksum_text, filename=filename)
    except ValueError:
        token = checksum_text.strip().split()[0] if checksum_text.strip() else ""
        if re.fullmatch(r"[0-9a-fA-F]{64}", token):
            return token.lower()
        raise


def _find_checksum_asset_url(
    release: dict,
    latest_version: str,
    expected_archive_name: str,
) -> str | None:
    candidate_names = (*CHECKSUM_ASSET_NAMES, f"{expected_archive_name}.sha256")
    for item in release.get("assets") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if name in candidate_names:
            url = str(item.get("browser_download_url") or "")
            expected_url = f"{RELEASE_DOWNLOAD_PREFIX}v{latest_version}/{name}"
            if url == expected_url:
                return url
    return None


def parse_release(
    release: dict,
    current_version: str,
    *,
    fallback_sha256: str = "",
) -> AppUpdateResult:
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
        candidate = fallback_sha256.strip().lower()
        if re.fullmatch(r"[0-9a-f]{64}", candidate):
            expected_sha256 = candidate
        else:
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
    fetch: Callable[[str, int], bytes] | None = None,
    *,
    proxy: str | None = None,
    cancel_event: Event | None = None,
) -> AppUpdateResult:
    fetch_fn = fetch or (
        lambda url, limit: _fetch_metadata(
            url,
            limit,
            proxy=proxy,
            cancel_event=cancel_event,
        )
    )
    release = json.loads(fetch_fn(LATEST_RELEASE_API, MAX_METADATA_BYTES).decode("utf-8"))
    if not isinstance(release, dict):
        raise ValueError("GitHub Release 返回的数据格式无效。")

    raw_tag = str(release.get("tag_name") or "")
    fallback_sha256 = ""
    if re.fullmatch(r"v?\d+\.\d+\.\d+", raw_tag):
        latest_version = raw_tag.removeprefix("v")
        if is_newer_version(latest_version, current_version):
            expected_name = f"VideoDownloader-v{latest_version}-win-x64.zip"
            asset = next(
                (
                    item
                    for item in release.get("assets") or []
                    if isinstance(item, dict) and item.get("name") == expected_name
                ),
                None,
            )
            digest = str((asset or {}).get("digest") or "").removeprefix("sha256:").lower()
            if asset and not re.fullmatch(r"[0-9a-f]{64}", digest):
                checksum_url = _find_checksum_asset_url(
                    release,
                    latest_version,
                    expected_name,
                )
                if checksum_url:
                    checksum_text = fetch_fn(checksum_url, MAX_METADATA_BYTES).decode(
                        "utf-8",
                        errors="replace",
                    )
                    fallback_sha256 = _parse_checksum_fallback(
                        checksum_text,
                        expected_name,
                    )

    return parse_release(release, current_version, fallback_sha256=fallback_sha256)


def download_verified_archive(
    result: AppUpdateResult,
    *,
    progress: Callable[[int, int], None] | None = None,
    proxy: str | None = None,
    cancel_event: Event | None = None,
) -> Path:
    if result.status != "update_available" or not result.asset_url:
        raise ValueError("没有可下载的软件更新。")
    if cancel_event and cancel_event.is_set():
        raise TransferCancelledError("已取消软件更新下载。")

    update_dir = user_data_root() / "updates" / "app"
    update_dir.mkdir(parents=True, exist_ok=True)
    destination = update_dir / result.asset_name
    temporary = update_dir / f"{result.asset_name}.tmp"
    digest = hashlib.sha256()
    downloaded = 0
    last_emit = 0.0
    validated_proxy = validate_proxy_url(proxy)

    def _write_chunk(chunk: bytes, total: int, output) -> None:
        nonlocal downloaded, last_emit
        downloaded += len(chunk)
        if downloaded > MAX_ARCHIVE_BYTES:
            raise ValueError("软件更新包超过安全大小限制。")
        digest.update(chunk)
        output.write(chunk)
        if progress:
            now = time.monotonic()
            if now - last_emit >= 0.1 or (total > 0 and downloaded >= total):
                last_emit = now
                progress(downloaded, total)

    try:
        if validated_proxy is not None and is_socks_proxy(validated_proxy):
            try:
                from curl_cffi import requests as curl_requests
            except ImportError as exc:
                raise ValueError(
                    "当前环境缺少 curl_cffi，无法通过 SOCKS5 代理下载软件更新；请改用 HTTP 代理。"
                ) from exc

            proxies: Any = {"http": validated_proxy, "https": validated_proxy}
            with (
                curl_requests.Session(proxies=proxies) as session,
                temporary.open("wb") as output,
            ):
                response = session.get(
                    result.asset_url,
                    headers={"User-Agent": USER_AGENT},
                    timeout=60,
                    stream=True,
                    allow_redirects=True,
                )
                response.raise_for_status()
                final_url = str(getattr(response, "url", result.asset_url) or result.asset_url)
                if not final_url.lower().startswith("https://"):
                    raise ValueError("软件更新下载被重定向到非 HTTPS 地址。")
                total = int(response.headers.get("Content-Length") or 0)
                if total > MAX_ARCHIVE_BYTES:
                    raise ValueError("软件更新包超过安全大小限制。")
                for chunk in response.iter_content(chunk_size=256 * 1024):
                    if cancel_event and cancel_event.is_set():
                        raise TransferCancelledError("已取消软件更新下载。")
                    if not chunk:
                        continue
                    _write_chunk(chunk, total, output)
                output.flush()
                os.fsync(output.fileno())
        else:
            opener = build_url_opener(validated_proxy)
            request = Request(result.asset_url, headers={"User-Agent": USER_AGENT})
            with opener.open(request, timeout=60) as response, temporary.open("wb") as output:
                final_url = str(response.geturl() or result.asset_url)
                if not final_url.lower().startswith("https://"):
                    raise ValueError("软件更新下载被重定向到非 HTTPS 地址。")
                total = int(response.headers.get("Content-Length") or 0)
                if total > MAX_ARCHIVE_BYTES:
                    raise ValueError("软件更新包超过安全大小限制。")
                while True:
                    if cancel_event and cancel_event.is_set():
                        raise TransferCancelledError("已取消软件更新下载。")
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    _write_chunk(chunk, total, output)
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
    log_path = update_dir / "update.log"

    def quoted(path: Path) -> str:
        return str(path).replace("'", "''")

    backup_name = f".{target.name}-backup-v{current_version}"
    current_pid = os.getpid()
    script = f"""$ErrorActionPreference = 'Stop'
$archive = '{quoted(archive.resolve())}'
$target = '{quoted(target)}'
$logFile = '{quoted(log_path.resolve())}'
$parent = Split-Path -Parent $target
$stage = Join-Path $parent '.VideoDownloader-update-stage'
$backup = Join-Path $parent '{backup_name}'

function Write-UpdateLog([string]$Message) {{
    $stamp = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    Add-Content -LiteralPath $logFile -Value "[$stamp] $Message" -Encoding UTF8
}}

try {{
    Write-UpdateLog "Waiting for PID {current_pid} to exit..."
    Wait-Process -Id {current_pid} -Timeout 180 -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    if (Test-Path -LiteralPath $stage) {{ Remove-Item -LiteralPath $stage -Recurse -Force }}
    Write-UpdateLog "Extracting archive: $archive"
    Expand-Archive -LiteralPath $archive -DestinationPath $stage -Force
    $source = Join-Path $stage 'VideoDownloader'
    if (-not (Test-Path -LiteralPath (Join-Path $source 'VideoDownloader.exe') -PathType Leaf)) {{
        throw 'The extracted update does not contain VideoDownloader.exe.'
    }}
    if (Test-Path -LiteralPath $backup) {{ Remove-Item -LiteralPath $backup -Recurse -Force }}

    $moved = $false
    for ($attempt = 1; $attempt -le 6; $attempt++) {{
        try {{
            Move-Item -LiteralPath $target -Destination $backup
            $moved = $true
            break
        }} catch {{
            Write-UpdateLog "Move attempt $attempt failed: $($_.Exception.Message)"
            Start-Sleep -Milliseconds 1500
        }}
    }}
    if (-not $moved) {{
        throw 'Unable to replace target directory because files are still in use.'
    }}

    try {{
        Move-Item -LiteralPath $source -Destination $target
    }} catch {{
        if (-not (Test-Path -LiteralPath $target) -and (Test-Path -LiteralPath $backup)) {{
            Move-Item -LiteralPath $backup -Destination $target
        }}
        throw
    }}
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    Write-UpdateLog "Update applied successfully. Launching new executable."
    Start-Process -FilePath (Join-Path $target 'VideoDownloader.exe') -ArgumentList @('--restart-after-pid', $PID)
}} catch {{
    Write-UpdateLog "Update failed: $($_.Exception.Message)"
    try {{
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show(
            "软件自动替换更新失败：$($_.Exception.Message)`n详情见日志：$logFile",
            '视频下载器更新失败',
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Warning
        ) | Out-Null
    }} catch {{}}
    exit 1
}}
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
        self._lock = Lock()
        self._running = False
        self._cancel_event: Event | None = None

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    def cancel(self) -> None:
        with self._lock:
            if self._cancel_event is not None:
                self._cancel_event.set()

    def check(self, *, proxy: str | None = None) -> bool:
        with self._lock:
            if self._running:
                return False
            self._running = True
            cancel_event = Event()
            self._cancel_event = cancel_event
        self.check_started.emit()
        Thread(
            target=self._run_check,
            args=(proxy, cancel_event),
            daemon=True,
        ).start()
        return True

    def download(self, result: AppUpdateResult, *, proxy: str | None = None) -> bool:
        with self._lock:
            if self._running:
                return False
            self._running = True
            cancel_event = Event()
            self._cancel_event = cancel_event
        self.download_started.emit()
        Thread(
            target=self._run_download,
            args=(result, proxy, cancel_event),
            daemon=True,
        ).start()
        return True

    def _run_check(self, proxy: str | None, cancel_event: Event) -> None:
        try:
            result = perform_app_update_check(
                self.current_version,
                proxy=proxy,
                cancel_event=cancel_event,
            )
        except TransferCancelledError as exc:
            result = AppUpdateResult(status="cancelled", message=str(exc))
        except Exception as exc:
            result = AppUpdateResult(status="error", message=str(exc))
        with self._lock:
            self._running = False
            if self._cancel_event is cancel_event:
                self._cancel_event = None
        with contextlib.suppress(RuntimeError):
            self.check_finished.emit(result)

    def _run_download(
        self,
        result: AppUpdateResult,
        proxy: str | None,
        cancel_event: Event,
    ) -> None:
        try:
            path = download_verified_archive(
                result,
                progress=lambda downloaded, total: self._safe_emit_progress(
                    downloaded, total
                ),
                proxy=proxy,
                cancel_event=cancel_event,
            )
            finished = replace(
                result,
                status="downloaded",
                downloaded_path=path,
                message=f"软件更新 {result.latest_version} 已下载并通过校验。",
            )
        except TransferCancelledError as exc:
            finished = AppUpdateResult(status="cancelled", message=str(exc))
        except Exception as exc:
            finished = AppUpdateResult(status="error", message=str(exc))
        with self._lock:
            self._running = False
            if self._cancel_event is cancel_event:
                self._cancel_event = None
        with contextlib.suppress(RuntimeError):
            self.download_finished.emit(finished)

    def _safe_emit_progress(self, downloaded: int, total: int) -> None:
        with contextlib.suppress(RuntimeError):
            self.download_progress.emit(downloaded, total)
