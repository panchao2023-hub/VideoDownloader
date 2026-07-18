from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from threading import Thread
from typing import Callable
from urllib.request import Request, urlopen

from PySide6.QtCore import QObject, Signal

from .app_paths import managed_updates_dir
from .toolchain import CommandSpec


LATEST_RELEASE_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
USER_AGENT = "VideoDownloader/1.0 (+https://github.com/yt-dlp/yt-dlp)"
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


def _fetch_bytes(url: str, limit: int) -> bytes:
    request = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urlopen(request, timeout=25) as response:
        final_url = response.geturl()
        if not final_url.lower().startswith("https://"):
            raise ValueError("更新下载被重定向到了非 HTTPS 地址。")
        payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("更新文件大小超过安全限制。")
    return payload


def _command_version(command: CommandSpec | None) -> str:
    if not command:
        return ""
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(
        [str(command.program), *command.prefix_args, "--version"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=20,
        check=False,
        creationflags=creation_flags,
    )
    if completed.returncode != 0:
        return ""
    return completed.stdout.decode("utf-8", errors="replace").strip().splitlines()[0]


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
            # An executable may still be in use; retry naturally after a future update.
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
        manifest_path = update_dir / MANIFEST_NAME
        manifest_temp = update_dir / f"{MANIFEST_NAME}.tmp"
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
        raise
    return destination


def perform_update_check(
    command: CommandSpec | None,
    fetch: Callable[[str, int], bytes] = _fetch_bytes,
) -> UpdateResult:
    current_version = _command_version(command)
    release_payload = fetch(LATEST_RELEASE_API, MAX_METADATA_BYTES)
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

    checksum_url = _asset_url(release, "SHA2-256SUMS")
    executable_url = _asset_url(release, "yt-dlp.exe")
    checksum_text = fetch(checksum_url, MAX_METADATA_BYTES).decode("utf-8")
    expected_sha256 = parse_sha256(checksum_text)
    executable = fetch(executable_url, MAX_EXECUTABLE_BYTES)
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
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    def check(self, command: CommandSpec | None) -> bool:
        if self._running:
            return False
        self._running = True
        self.started.emit()
        Thread(target=self._run, args=(command,), daemon=True).start()
        return True

    def _run(self, command: CommandSpec | None) -> None:
        try:
            result = perform_update_check(command)
        except Exception as exc:  # network and update errors are reported to the UI
            result = UpdateResult(status="error", message=str(exc))
        self._running = False
        try:
            self.finished.emit(result)
        except RuntimeError:
            # The application may have closed while the network request was running.
            pass
