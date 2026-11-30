from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import re
import tempfile
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any
from urllib.request import Request

from PySide6.QtCore import QObject, Signal

from .app_paths import managed_updates_dir
from .models import validate_proxy_url
from .network import (
    TransferCancelledError,
    build_url_opener,
    fetch_url_bytes,
    is_socks_proxy,
)
from .toolchain import Toolchain
from .updater import parse_sha256, perform_update_check

FFMPEG_RELEASE_API = "https://api.github.com/repos/yt-dlp/FFmpeg-Builds/releases/latest"
FFMPEG_DOWNLOAD_PREFIX = "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/"
DENO_RELEASE_API = "https://api.github.com/repos/denoland/deno/releases/latest"
DENO_DOWNLOAD_PREFIX = "https://github.com/denoland/deno/releases/download/"

USER_AGENT = "VideoDownloader/1.2"
MAX_METADATA_BYTES = 2 * 1024 * 1024
MAX_FFMPEG_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_FFMPEG_BINARY_BYTES = 350 * 1024 * 1024
MAX_DENO_ARCHIVE_BYTES = 200 * 1024 * 1024
MAX_DENO_BINARY_BYTES = 250 * 1024 * 1024

FFMPEG_MANIFEST_NAME = "ffmpeg-current.json"
DENO_MANIFEST_NAME = "deno-current.json"

COMPONENT_LABELS: dict[str, str] = {
    "yt-dlp": "yt-dlp",
    "ffmpeg": "FFmpeg",
    "deno": "Deno",
}

ProgressCallback = Callable[[str, int, int, int, int], None]
StreamDownloader = Callable[
    [str, Path, int, Callable[[int, int], None] | None, str | None, Event | None],
    str,
]


@dataclass(frozen=True, slots=True)
class ReleaseArchiveSpec:
    version: str
    asset_name: str
    asset_url: str
    expected_sha256: str


@dataclass(frozen=True, slots=True)
class DependencyInstallResult:
    status: str
    installed: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()
    message: str = ""


def dependency_display_name(component: str) -> str:
    return COMPONENT_LABELS.get(component, component)


def missing_dependencies(toolchain: Toolchain) -> tuple[str, ...]:
    missing: list[str] = []
    if not toolchain.ready:
        missing.append("yt-dlp")
    if not toolchain.media_tools_ready:
        missing.append("ffmpeg")
    if toolchain.deno is None:
        missing.append("deno")
    return tuple(missing)


def _windows_arch_key(machine: str | None = None) -> str:
    raw = (machine or platform.machine() or "").strip().lower()
    if raw in {"arm64", "aarch64"}:
        return "arm64"
    return "x64"


def expected_ffmpeg_asset_name(machine: str | None = None) -> str:
    if _windows_arch_key(machine) == "arm64":
        return "ffmpeg-master-latest-winarm64-gpl.zip"
    return "ffmpeg-master-latest-win64-gpl.zip"


def expected_deno_asset_name(machine: str | None = None) -> str:
    if _windows_arch_key(machine) == "arm64":
        return "deno-aarch64-pc-windows-msvc.zip"
    return "deno-x86_64-pc-windows-msvc.zip"


def parse_flexible_sha256(checksum_text: str, filename: str) -> str:
    """Parse SHA-256 from GNU coreutils sums, PowerShell Get-FileHash output, or bare hex."""

    with contextlib.suppress(ValueError):
        return parse_sha256(checksum_text, filename=filename)

    hash_match = re.search(
        r"(?im)^\s*Hash\s*:\s*([0-9a-fA-F]{64})\s*$",
        checksum_text,
    )
    if hash_match:
        return hash_match.group(1).lower()

    tokens = checksum_text.strip().split()
    if len(tokens) == 1 and re.fullmatch(r"[0-9a-fA-F]{64}", tokens[0]):
        return tokens[0].lower()

    raise ValueError(f"官方校验文件中没有找到 {filename} 的有效 SHA-256。")


def _fetch_metadata(
    url: str,
    limit: int = MAX_METADATA_BYTES,
    *,
    proxy: str | None = None,
    cancel_event: Event | None = None,
) -> bytes:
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


def _resolve_release_archive(
    release: dict[str, Any],
    *,
    asset_name: str,
    download_prefix: str,
    max_bytes: int,
    checksum_candidates: tuple[str, ...],
    fetch_fn: Callable[[str, int], bytes],
) -> ReleaseArchiveSpec:
    raw_tag = str(release.get("tag_name") or "").strip()
    if not raw_tag:
        raise ValueError("官方发布信息中缺少版本号。")
    version = raw_tag.removeprefix("v") or raw_tag

    assets = [item for item in (release.get("assets") or []) if isinstance(item, dict)]
    target = next((item for item in assets if item.get("name") == asset_name), None)
    if target is None:
        raise ValueError(f"官方发布中没有找到 {asset_name}。")

    asset_url = str(target.get("browser_download_url") or "")
    if not asset_url.startswith(download_prefix):
        raise ValueError(f"{asset_name} 的下载地址不是受信任的官方发布地址。")

    size = int(target.get("size") or 0)
    if size < 0 or size > max_bytes:
        raise ValueError(f"{asset_name} 文件大小超过安全限制。")

    digest = str(target.get("digest") or "").removeprefix("sha256:").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        checksum_asset = next(
            (item for item in assets if str(item.get("name") or "") in checksum_candidates),
            None,
        )
        if checksum_asset is None:
            raise ValueError(f"官方发布缺少 {asset_name} 的 SHA-256 校验信息。")
        checksum_url = str(checksum_asset.get("browser_download_url") or "")
        if not checksum_url.startswith(download_prefix):
            raise ValueError("校验文件下载地址不是受信任的官方发布地址。")
        checksum_text = fetch_fn(checksum_url, MAX_METADATA_BYTES).decode(
            "utf-8",
            errors="replace",
        )
        digest = parse_flexible_sha256(checksum_text, asset_name)

    return ReleaseArchiveSpec(
        version=version,
        asset_name=asset_name,
        asset_url=asset_url,
        expected_sha256=digest,
    )


def stream_download_to_file(
    url: str,
    destination: Path,
    max_bytes: int,
    progress: Callable[[int, int], None] | None = None,
    proxy: str | None = None,
    cancel_event: Event | None = None,
) -> str:
    """Stream an HTTPS archive directly to disk while computing its SHA-256."""

    if cancel_event and cancel_event.is_set():
        raise TransferCancelledError("已取消依赖补充下载。")

    destination.parent.mkdir(parents=True, exist_ok=True)
    validated_proxy = validate_proxy_url(proxy)
    digest = hashlib.sha256()
    downloaded = 0
    last_emit = 0.0

    def _write_chunk(chunk: bytes, total: int, output: Any) -> None:
        nonlocal downloaded, last_emit
        downloaded += len(chunk)
        if downloaded > max_bytes:
            raise ValueError("依赖压缩包大小超过安全限制。")
        digest.update(chunk)
        output.write(chunk)
        if progress:
            now = time.monotonic()
            if now - last_emit >= 0.08 or (total > 0 and downloaded >= total):
                last_emit = now
                progress(downloaded, total)

    try:
        if validated_proxy is not None and is_socks_proxy(validated_proxy):
            try:
                from curl_cffi import requests as curl_requests
            except ImportError as exc:
                raise ValueError(
                    "当前环境缺少 curl_cffi，无法通过 SOCKS5 代理下载依赖；请改用 HTTP 代理。"
                ) from exc

            proxies: Any = {"http": validated_proxy, "https": validated_proxy}
            with (
                curl_requests.Session(proxies=proxies) as session,
                destination.open("wb") as output,
            ):
                response = session.get(
                    url,
                    headers={"User-Agent": USER_AGENT},
                    timeout=60,
                    stream=True,
                    allow_redirects=True,
                )
                response.raise_for_status()
                final_url = str(getattr(response, "url", url) or url)
                if not final_url.lower().startswith("https://"):
                    raise ValueError("依赖下载被重定向到了非 HTTPS 地址。")
                total = int(response.headers.get("Content-Length") or 0)
                if total > max_bytes:
                    raise ValueError("依赖压缩包大小超过安全限制。")
                for chunk in response.iter_content(chunk_size=256 * 1024):
                    if cancel_event and cancel_event.is_set():
                        raise TransferCancelledError("已取消依赖补充下载。")
                    if not chunk:
                        continue
                    _write_chunk(chunk, total, output)
                output.flush()
                os.fsync(output.fileno())
        else:
            opener = build_url_opener(validated_proxy)
            request = Request(url, headers={"User-Agent": USER_AGENT})
            with opener.open(request, timeout=60) as response, destination.open("wb") as output:
                final_url = str(response.geturl() or url)
                if not final_url.lower().startswith("https://"):
                    raise ValueError("依赖下载被重定向到了非 HTTPS 地址。")
                total = int(response.headers.get("Content-Length") or 0)
                if total > max_bytes:
                    raise ValueError("依赖压缩包大小超过安全限制。")
                while True:
                    if cancel_event and cancel_event.is_set():
                        raise TransferCancelledError("已取消依赖补充下载。")
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    _write_chunk(chunk, total, output)
                output.flush()
                os.fsync(output.fileno())
    except BaseException:
        destination.unlink(missing_ok=True)
        raise

    return digest.hexdigest().lower()


def _validate_zip_paths(package: zipfile.ZipFile) -> None:
    for info in package.infolist():
        normalized = info.filename.replace("\\", "/")
        path = Path(normalized)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("依赖压缩包包含不安全的文件路径。")


def _find_zip_member(
    package: zipfile.ZipFile,
    target_filename: str,
    *,
    prefer_bin_dir: bool = False,
) -> zipfile.ZipInfo:
    target_lower = target_filename.lower()
    candidates: list[zipfile.ZipInfo] = []
    for info in package.infolist():
        if info.is_dir():
            continue
        normalized = info.filename.replace("\\", "/")
        if Path(normalized).name.lower() == target_lower:
            candidates.append(info)
    if not candidates:
        raise ValueError(f"官方压缩包中没有找到 {target_filename}。")
    if prefer_bin_dir:
        for info in candidates:
            parts = [p.lower() for p in info.filename.replace("\\", "/").split("/")]
            if len(parts) >= 2 and parts[-2] == "bin":
                return info
    return candidates[0]


def _extract_member_atomically(
    package: zipfile.ZipFile,
    member: zipfile.ZipInfo,
    destination: Path,
    *,
    max_bytes: int,
    cancel_event: Event | None = None,
) -> str:
    if member.file_size <= 0 or member.file_size > max_bytes:
        raise ValueError(f"{destination.name} 解压体积无效或超过安全限制。")

    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, raw_temp = tempfile.mkstemp(
        prefix=f"{destination.stem}-",
        suffix=".tmp",
        dir=destination.parent,
    )
    temp_path = Path(raw_temp)
    digest = hashlib.sha256()
    written = 0
    try:
        with package.open(member, "r") as src, os.fdopen(descriptor, "wb") as out:
            while True:
                if cancel_event and cancel_event.is_set():
                    raise TransferCancelledError("已取消依赖补充安装。")
                chunk = src.read(256 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise ValueError(f"{destination.name} 解压体积超过安全限制。")
                digest.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp_path, destination)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    return digest.hexdigest().lower()


def _write_manifest_atomically(manifest_path: Path, data: dict[str, Any]) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    temp_manifest = manifest_path.with_name(f"{manifest_path.name}.tmp")
    try:
        temp_manifest.write_text(
            json.dumps(data, ensure_ascii=True, indent=2),
            encoding="utf-8",
        )
        os.replace(temp_manifest, manifest_path)
    except BaseException:
        temp_manifest.unlink(missing_ok=True)
        raise


def install_verified_ffmpeg_archive(
    archive_path: Path,
    *,
    version: str,
    expected_archive_sha256: str,
    actual_archive_sha256: str | None = None,
    update_dir: Path | None = None,
    cancel_event: Event | None = None,
) -> tuple[Path, Path]:
    computed_sha = actual_archive_sha256
    if computed_sha is None:
        with archive_path.open("rb") as handle:
            computed_sha = hashlib.file_digest(handle, "sha256").hexdigest().lower()
    if computed_sha.lower() != expected_archive_sha256.lower():
        raise ValueError("FFmpeg 压缩包 SHA-256 校验失败，已拒绝安装。")

    base_dir = update_dir if update_dir is not None else managed_updates_dir()
    ffmpeg_dir = base_dir / "ffmpeg"
    ffmpeg_target = ffmpeg_dir / "ffmpeg.exe"
    ffprobe_target = ffmpeg_dir / "ffprobe.exe"

    with zipfile.ZipFile(archive_path) as package:
        _validate_zip_paths(package)
        ffmpeg_member = _find_zip_member(package, "ffmpeg.exe", prefer_bin_dir=True)
        ffprobe_member = _find_zip_member(package, "ffprobe.exe", prefer_bin_dir=True)
        ffmpeg_sha = _extract_member_atomically(
            package,
            ffmpeg_member,
            ffmpeg_target,
            max_bytes=MAX_FFMPEG_BINARY_BYTES,
            cancel_event=cancel_event,
        )
        ffprobe_sha = _extract_member_atomically(
            package,
            ffprobe_member,
            ffprobe_target,
            max_bytes=MAX_FFMPEG_BINARY_BYTES,
            cancel_event=cancel_event,
        )

    _write_manifest_atomically(
        base_dir / FFMPEG_MANIFEST_NAME,
        {
            "version": version,
            "ffmpeg_sha256": ffmpeg_sha,
            "ffprobe_sha256": ffprobe_sha,
            "archive_sha256": computed_sha.lower(),
            "source": "https://github.com/yt-dlp/FFmpeg-Builds/releases/latest",
        },
    )
    return ffmpeg_target, ffprobe_target


def install_verified_deno_archive(
    archive_path: Path,
    *,
    version: str,
    expected_archive_sha256: str,
    actual_archive_sha256: str | None = None,
    update_dir: Path | None = None,
    cancel_event: Event | None = None,
) -> Path:
    computed_sha = actual_archive_sha256
    if computed_sha is None:
        with archive_path.open("rb") as handle:
            computed_sha = hashlib.file_digest(handle, "sha256").hexdigest().lower()
    if computed_sha.lower() != expected_archive_sha256.lower():
        raise ValueError("Deno 压缩包 SHA-256 校验失败，已拒绝安装。")

    base_dir = update_dir if update_dir is not None else managed_updates_dir()
    deno_target = base_dir / "deno" / "deno.exe"

    with zipfile.ZipFile(archive_path) as package:
        _validate_zip_paths(package)
        deno_member = _find_zip_member(package, "deno.exe")
        deno_sha = _extract_member_atomically(
            package,
            deno_member,
            deno_target,
            max_bytes=MAX_DENO_BINARY_BYTES,
            cancel_event=cancel_event,
        )

    _write_manifest_atomically(
        base_dir / DENO_MANIFEST_NAME,
        {
            "version": version,
            "deno_sha256": deno_sha,
            "archive_sha256": computed_sha.lower(),
            "source": "https://github.com/denoland/deno/releases/latest",
        },
    )
    return deno_target


def _install_single_component(
    component: str,
    *,
    step_index: int,
    step_total: int,
    update_dir: Path,
    fetch_fn: Callable[[str, int], bytes],
    stream_fn: StreamDownloader,
    progress: ProgressCallback | None,
    proxy: str | None,
    cancel_event: Event | None,
    machine: str | None = None,
) -> None:
    if cancel_event and cancel_event.is_set():
        raise TransferCancelledError("已取消依赖补充。")

    if progress:
        progress(component, step_index, step_total, 0, 0)

    if component == "yt-dlp":
        yt_result = perform_update_check(
            None,
            fetch=fetch_fn,
            proxy=proxy,
            cancel_event=cancel_event,
        )
        if yt_result.status not in {"updated", "up_to_date"}:
            raise ValueError(yt_result.message or "yt-dlp 自动安装失败。")
        return

    if component == "ffmpeg":
        release = json.loads(fetch_fn(FFMPEG_RELEASE_API, MAX_METADATA_BYTES).decode("utf-8"))
        if not isinstance(release, dict):
            raise ValueError("FFmpeg 官方发布元数据格式无效。")
        asset_name = expected_ffmpeg_asset_name(machine)
        spec = _resolve_release_archive(
            release,
            asset_name=asset_name,
            download_prefix=FFMPEG_DOWNLOAD_PREFIX,
            max_bytes=MAX_FFMPEG_ARCHIVE_BYTES,
            checksum_candidates=("checksums.sha256", "SHA256SUMS", f"{asset_name}.sha256"),
            fetch_fn=fetch_fn,
        )
        update_dir.mkdir(parents=True, exist_ok=True)
        fd, raw_archive = tempfile.mkstemp(
            prefix="ffmpeg-package-",
            suffix=".zip.tmp",
            dir=update_dir,
        )
        os.close(fd)
        temp_archive = Path(raw_archive)
        try:
            actual_sha = stream_fn(
                spec.asset_url,
                temp_archive,
                MAX_FFMPEG_ARCHIVE_BYTES,
                (
                    lambda dl, total: progress(component, step_index, step_total, dl, total)
                )
                if progress
                else None,
                proxy,
                cancel_event,
            )
            install_verified_ffmpeg_archive(
                temp_archive,
                version=spec.version,
                expected_archive_sha256=spec.expected_sha256,
                actual_archive_sha256=actual_sha,
                update_dir=update_dir,
                cancel_event=cancel_event,
            )
        finally:
            temp_archive.unlink(missing_ok=True)
        return

    if component == "deno":
        release = json.loads(fetch_fn(DENO_RELEASE_API, MAX_METADATA_BYTES).decode("utf-8"))
        if not isinstance(release, dict):
            raise ValueError("Deno 官方发布元数据格式无效。")
        asset_name = expected_deno_asset_name(machine)
        spec = _resolve_release_archive(
            release,
            asset_name=asset_name,
            download_prefix=DENO_DOWNLOAD_PREFIX,
            max_bytes=MAX_DENO_ARCHIVE_BYTES,
            checksum_candidates=(
                f"{asset_name}.sha256sum",
                f"{asset_name}.sha256",
                "SHA256SUMS",
            ),
            fetch_fn=fetch_fn,
        )
        update_dir.mkdir(parents=True, exist_ok=True)
        fd, raw_archive = tempfile.mkstemp(
            prefix="deno-package-",
            suffix=".zip.tmp",
            dir=update_dir,
        )
        os.close(fd)
        temp_archive = Path(raw_archive)
        try:
            actual_sha = stream_fn(
                spec.asset_url,
                temp_archive,
                MAX_DENO_ARCHIVE_BYTES,
                (
                    lambda dl, total: progress(component, step_index, step_total, dl, total)
                )
                if progress
                else None,
                proxy,
                cancel_event,
            )
            install_verified_deno_archive(
                temp_archive,
                version=spec.version,
                expected_archive_sha256=spec.expected_sha256,
                actual_archive_sha256=actual_sha,
                update_dir=update_dir,
                cancel_event=cancel_event,
            )
        finally:
            temp_archive.unlink(missing_ok=True)
        return

    raise ValueError(f"未知的依赖组件：{component}")


def perform_dependency_install(
    toolchain: Toolchain,
    *,
    fetch: Callable[[str, int], bytes] | None = None,
    stream_download: StreamDownloader | None = None,
    progress: ProgressCallback | None = None,
    on_component_installed: Callable[[str], None] | None = None,
    update_dir: Path | None = None,
    proxy: str | None = None,
    cancel_event: Event | None = None,
    machine: str | None = None,
) -> DependencyInstallResult:
    targets = missing_dependencies(toolchain)
    if not targets:
        return DependencyInstallResult(
            status="up_to_date",
            message="当前 yt-dlp、FFmpeg 与 Deno 均已就绪，无需补充。",
        )

    target_dir = update_dir if update_dir is not None else managed_updates_dir()
    fetch_fn = fetch or (
        lambda url, limit: _fetch_metadata(
            url,
            limit,
            proxy=proxy,
            cancel_event=cancel_event,
        )
    )
    stream_fn = stream_download or stream_download_to_file

    installed: list[str] = []
    errors: list[tuple[str, str]] = []
    total = len(targets)

    for index, component in enumerate(targets, start=1):
        try:
            _install_single_component(
                component,
                step_index=index,
                step_total=total,
                update_dir=target_dir,
                fetch_fn=fetch_fn,
                stream_fn=stream_fn,
                progress=progress,
                proxy=proxy,
                cancel_event=cancel_event,
                machine=machine,
            )
            installed.append(component)
            if on_component_installed is not None:
                on_component_installed(component)
        except TransferCancelledError as exc:
            installed_labels = "、".join(dependency_display_name(c) for c in installed)
            msg = (
                f"已补充 {installed_labels}；其余依赖已取消下载。"
                if installed_labels
                else (str(exc) or "已取消依赖补充。")
            )
            return DependencyInstallResult(
                status="cancelled",
                installed=tuple(installed),
                message=msg,
            )
        except Exception as exc:
            errors.append((component, str(exc)))

    installed_names = "、".join(dependency_display_name(c) for c in installed)
    if not errors:
        return DependencyInstallResult(
            status="installed",
            installed=tuple(installed),
            message=f"缺失依赖已自动补齐：{installed_names}。",
        )

    failed_components = tuple(comp for comp, _ in errors)
    error_details = "；".join(
        f"{dependency_display_name(comp)}（{detail}）" for comp, detail in errors
    )
    if installed:
        return DependencyInstallResult(
            status="partial",
            installed=tuple(installed),
            failed=failed_components,
            message=f"已补充 {installed_names}；部分组件失败：{error_details}",
        )
    return DependencyInstallResult(
        status="error",
        failed=failed_components,
        message=f"依赖自动补充失败：{error_details}",
    )


class DependencyInstaller(QObject):
    started = Signal(object)
    progress = Signal(str, int, int, object, object)
    component_installed = Signal(str)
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

    def install_missing(
        self,
        toolchain: Toolchain,
        *,
        proxy: str | None = None,
    ) -> bool:
        targets = missing_dependencies(toolchain)
        with self._lock:
            if self._running:
                return False
            self._running = True
            cancel_event = Event()
            self._cancel_event = cancel_event
        self.started.emit(targets)
        Thread(
            target=self._run,
            args=(toolchain, proxy, cancel_event),
            daemon=True,
        ).start()
        return True

    def _run(
        self,
        toolchain: Toolchain,
        proxy: str | None,
        cancel_event: Event,
    ) -> None:
        result = perform_dependency_install(
            toolchain,
            progress=self._safe_emit_progress,
            on_component_installed=self._safe_emit_component,
            proxy=proxy,
            cancel_event=cancel_event,
        )
        with self._lock:
            self._running = False
            if self._cancel_event is cancel_event:
                self._cancel_event = None
        with contextlib.suppress(RuntimeError):
            self.finished.emit(result)

    def _safe_emit_progress(
        self,
        component: str,
        step_index: int,
        step_total: int,
        downloaded: int,
        total: int,
    ) -> None:
        with contextlib.suppress(RuntimeError):
            self.progress.emit(component, step_index, step_total, downloaded, total)

    def _safe_emit_component(self, component: str) -> None:
        with contextlib.suppress(RuntimeError):
            self.component_installed.emit(component)
