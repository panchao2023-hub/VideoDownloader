from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock, Thread

from PySide6.QtCore import QObject, Signal

from .app_paths import managed_updates_dir
from .network import TransferCancelledError, fetch_url_bytes
from .toolchain import CommandSpec

LATEST_RELEASE_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
USER_AGENT = "VideoDownloader/1.1 (+https://github.com/yt-dlp/yt-dlp)"
MAX_METADATA_BYTES = 2 * 1024 * 1024
MAX_EXECUTABLE_BYTES = 100 * 1024 * 1024
MANIFEST_NAME = "yt-dlp-current.json"


@dataclass(frozen=True, slots=True)
class UpdateResult:
    status: str
    current_version: str = ""
    latest_version: str = ""
    installed_path: Path | None = None
    message: str = ""


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version))


def is_newer_version(latest: str, current: str) -> bool:
    latest_key = version_key(latest)
    current_key = version_key(current)
    return bool(latest_key and (not current_key or latest_key > current_key))


def parse_sha256(checksum_text: str, filename: str = "yt-dlp.exe") -> str:
    for line in checksum_text.splitlines():
        parts = line.strip().split(maxsplit=1)
        if len(parts) != 2:
            continue
        digest, listed_name = parts
        if listed_name.lstrip("*") == filename and re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            return digest.lower()
    raise ValueError(f"官方校验文件中没有找到 {filename} 的 SHA-256。")


def _asset_url(release: dict, name: str) -> str:
    for asset in release.get("assets", []):
        if asset.get("name") == name:
            url = str(asset.get("browser_download_url") or "")
            expected_prefix = "https://github.com/yt-dlp/yt-dlp/releases/download/"
            if not url.startswith(expected_prefix):
                raise ValueError(f"{name} 的下载地址不是 yt-dlp 官方发布地址。")
            return url
    raise ValueError(f"官方发布中缺少 {name}。")


def _fetch_bytes(
    url: str,
    limit: int,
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
        message = str(exc)
        if "响应数据大小超过安全限制" in message:
            raise ValueError("更新文件大小超过安全限制。") from exc
        if "非 HTTPS" in message:
            raise ValueError("更新下载被重定向到了非 HTTPS 地址。") from exc
        raise


def _command_version(command: CommandSpec | None) -> str:
    if not command:
        return ""
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(
        [str(command.program), *command.prefix_args, "--version"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=20,
        check=False,
        creationflags=creation_flags,
    )
    if completed.returncode != 0:
        return ""
    lines = completed.stdout.decode("utf-8", errors="replace").strip().splitlines()
    return lines[0] if lines else ""


def _current_managed_filename(update_dir: Path) -> str | None:
    manifest_path = update_dir / MANIFEST_NAME
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    filename = str(manifest.get("filename") or "")
    if Path(filename).name != filename or not re.fullmatch(r"yt-dlp-[^\\/]+\.exe", filename):
        return None
    return filename


def _cleanup_old_updates(update_dir: Path, keep_names: set[str]) -> None:
    """Keep the active yt-dlp executable and one rollback version."""

    resolved_dir = update_dir.resolve()
    for candidate in update_dir.glob("yt-dlp-*.exe"):
        try:
            resolved_candidate = candidate.resolve()
            if resolved_candidate.parent != resolved_dir or candidate.name in keep_names:
                continue
            candidate.unlink(missing_ok=True)
        except OSError:
            continue


def install_verified_update(version: str, payload: bytes, expected_sha256: str) -> Path:
    actual_sha256 = hashlib.sha256(payload).hexdigest()
    if actual_sha256.lower() != expected_sha256.lower():
        raise ValueError("yt-dlp 更新文件的 SHA-256 校验失败，已拒绝安装。")

    safe_version = re.sub(r"[^0-9A-Za-z._-]", "-", version).strip(".-")
    if not safe_version:
        raise ValueError("yt-dlp 版本号无效。")

    update_dir = managed_updates_dir()
    update_dir.mkdir(parents=True, exist_ok=True)
    previous_filename = _current_managed_filename(update_dir)
    destination = update_dir / f"yt-dlp-{safe_version}.exe"
    descriptor, raw_temp_path = tempfile.mkstemp(
        prefix="yt-dlp-update-",
        suffix=".tmp",
        dir=update_dir,
    )
    temp_path = Path(raw_temp_path)
    manifest_path = update_dir / MANIFEST_NAME
    manifest_temp = update_dir / f"{MANIFEST_NAME}.tmp"
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_path, destination)

        manifest = {
            "version": version,
            "filename": destination.name,
            "sha256": actual_sha256,
            "source": "https://github.com/yt-dlp/yt-dlp/releases/latest",
        }
        manifest_temp.write_text(
            json.dumps(manifest, ensure_ascii=True, indent=2),
            encoding="utf-8",
        )
        os.replace(manifest_temp, manifest_path)
        keep_names = {destination.name}
        if previous_filename:
            keep_names.add(previous_filename)
        _cleanup_old_updates(update_dir, keep_names)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        manifest_temp.unlink(missing_ok=True)
        raise
    return destination


def perform_update_check(
    command: CommandSpec | None,
    fetch: Callable[[str, int], bytes] | None = None,
    *,
    proxy: str | None = None,
    cancel_event: Event | None = None,
) -> UpdateResult:
    fetch_fn = fetch or (
        lambda url, limit: _fetch_bytes(
            url,
            limit,
            proxy=proxy,
            cancel_event=cancel_event,
        )
    )
    if cancel_event and cancel_event.is_set():
        raise TransferCancelledError("已取消更新检查。")

    current_version = _command_version(command)
    release_payload = fetch_fn(LATEST_RELEASE_API, MAX_METADATA_BYTES)
    release = json.loads(release_payload.decode("utf-8"))
    latest_version = str(release.get("tag_name") or "").lstrip("v")
    if not latest_version:
        raise ValueError("yt-dlp 官方发布信息中缺少版本号。")
    if not is_newer_version(latest_version, current_version):
        return UpdateResult(
            status="up_to_date",
            current_version=current_version,
            latest_version=latest_version,
            message=f"当前 yt-dlp {current_version or latest_version} 已是最新版本。",
        )

    if cancel_event and cancel_event.is_set():
        raise TransferCancelledError("已取消更新检查。")

    checksum_url = _asset_url(release, "SHA2-256SUMS")
    executable_url = _asset_url(release, "yt-dlp.exe")
    checksum_text = fetch_fn(checksum_url, MAX_METADATA_BYTES).decode("utf-8")
    expected_sha256 = parse_sha256(checksum_text)
    executable = fetch_fn(executable_url, MAX_EXECUTABLE_BYTES)
    if cancel_event and cancel_event.is_set():
        raise TransferCancelledError("已取消更新安装。")
    installed_path = install_verified_update(
        latest_version,
        executable,
        expected_sha256,
    )
    return UpdateResult(
        status="updated",
        current_version=current_version,
        latest_version=latest_version,
        installed_path=installed_path,
        message=f"yt-dlp 已更新到 {latest_version}。",
    )


class YtDlpUpdater(QObject):
    started = Signal()
    finished = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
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

    def check(self, command: CommandSpec | None, *, proxy: str | None = None) -> bool:
        with self._lock:
            if self._running:
                return False
            self._running = True
            cancel_event = Event()
            self._cancel_event = cancel_event
        self.started.emit()
        Thread(
            target=self._run,
            args=(command, proxy, cancel_event),
            daemon=True,
        ).start()
        return True

    def _run(
        self,
        command: CommandSpec | None,
        proxy: str | None,
        cancel_event: Event,
    ) -> None:
        try:
            result = perform_update_check(
                command,
                proxy=proxy,
                cancel_event=cancel_event,
            )
        except TransferCancelledError as exc:
            result = UpdateResult(status="cancelled", message=str(exc))
        except Exception as exc:
            result = UpdateResult(status="error", message=str(exc))
        with self._lock:
            self._running = False
            if self._cancel_event is cancel_event:
                self._cancel_event = None
        with contextlib.suppress(RuntimeError):
            self.finished.emit(result)
