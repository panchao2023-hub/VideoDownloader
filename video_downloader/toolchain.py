from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from .app_paths import managed_updates_dir

_VERIFIED_MANAGED_CACHE: set[tuple[Path, int, int, str]] = set()


@dataclass(frozen=True, slots=True)
class CommandSpec:
    program: Path
    prefix_args: tuple[str, ...] = ()
    source: str = ""


@dataclass(frozen=True, slots=True)
class Toolchain:
    yt_dlp: CommandSpec | None
    ffmpeg: Path | None
    ffprobe: Path | None
    deno: Path | None
    ffmpeg_source: str = ""
    deno_source: str = ""

    @property
    def ready(self) -> bool:
        return self.yt_dlp is not None

    @property
    def has_ffmpeg(self) -> bool:
        return self.ffmpeg is not None

    @property
    def media_tools_ready(self) -> bool:
        return bool(
            self.ffmpeg
            and self.ffprobe
            and self.ffmpeg.parent == self.ffprobe.parent
        )


def application_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundled_resource_root() -> Path | None:
    raw_root = getattr(sys, "_MEIPASS", None)
    return Path(raw_root).resolve() if raw_root else None


def _first_existing(paths: list[Path]) -> Path | None:
    for path in paths:
        if path.is_file():
            return path.resolve()
    return None


def _from_path(name: str) -> Path | None:
    found = shutil.which(name)
    if not found:
        return None
    try:
        resolved = Path(found).resolve()
    except OSError:
        return None
    return resolved if resolved.is_file() else None


def _sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _verify_cached_binary(executable: Path, expected_hash: str) -> bool:
    expected = expected_hash.lower()
    if len(expected) != 64 or not executable.is_file():
        return False
    stat = executable.stat()
    cache_key = (executable, stat.st_size, stat.st_mtime_ns, expected)
    if cache_key not in _VERIFIED_MANAGED_CACHE:
        actual_hash = _sha256_file(executable).lower()
        if actual_hash != expected:
            return False
        _VERIFIED_MANAGED_CACHE.add(cache_key)
    return True


def _managed_ytdlp(update_dir: Path) -> tuple[Path, str] | None:
    manifest_path = update_dir / "yt-dlp-current.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        filename = str(manifest["filename"])
        version = str(manifest["version"])
        expected_hash = str(manifest["sha256"]).lower()
        if Path(filename).name != filename or not filename.lower().endswith(".exe"):
            return None
        executable = (update_dir / filename).resolve()
        if executable.parent != update_dir.resolve():
            return None
        if not _verify_cached_binary(executable, expected_hash):
            return None
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return executable, version


def _managed_ffmpeg(update_dir: Path) -> tuple[Path, Path, str] | None:
    manifest_path = update_dir / "ffmpeg-current.json"
    ffmpeg_dir = (update_dir / "ffmpeg").resolve()
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        version = str(manifest.get("version") or "latest")
        ffmpeg_hash = str(manifest["ffmpeg_sha256"]).lower()
        ffprobe_hash = str(manifest["ffprobe_sha256"]).lower()
        ffmpeg_exe = (ffmpeg_dir / "ffmpeg.exe").resolve()
        ffprobe_exe = (ffmpeg_dir / "ffprobe.exe").resolve()
        if ffmpeg_exe.parent != ffmpeg_dir or ffprobe_exe.parent != ffmpeg_dir:
            return None
        if not _verify_cached_binary(ffmpeg_exe, ffmpeg_hash):
            return None
        if not _verify_cached_binary(ffprobe_exe, ffprobe_hash):
            return None
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return ffmpeg_exe, ffprobe_exe, version


def _managed_deno(update_dir: Path) -> tuple[Path, str] | None:
    manifest_path = update_dir / "deno-current.json"
    deno_dir = (update_dir / "deno").resolve()
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        version = str(manifest.get("version") or "latest")
        deno_hash = str(manifest["deno_sha256"]).lower()
        deno_exe = (deno_dir / "deno.exe").resolve()
        if deno_exe.parent != deno_dir:
            return None
        if not _verify_cached_binary(deno_exe, deno_hash):
            return None
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return deno_exe, version


def discover_toolchain(
    root: Path | None = None,
    resource_root: Path | None = None,
    managed_root: Path | None = None,
) -> Toolchain:
    explicit_root = root is not None
    root = (root or application_root()).resolve()
    resource_root = (
        resource_root.resolve()
        if resource_root
        else bundled_resource_root()
    )
    tools_dirs = [root / "tools"]
    if resource_root and resource_root != root:
        tools_dirs.append(resource_root / "tools")

    if managed_root is None and not explicit_root:
        managed_root = managed_updates_dir()
    resolved_managed = managed_root.resolve() if managed_root else None
    managed_ytdlp = _managed_ytdlp(resolved_managed) if resolved_managed else None
    managed_ffmpeg = _managed_ffmpeg(resolved_managed) if resolved_managed else None
    managed_deno = _managed_deno(resolved_managed) if resolved_managed else None

    bundled_ytdlp = _first_existing(
        [
            candidate
            for tools_dir in tools_dirs
            for candidate in (tools_dir / "yt-dlp.exe", tools_dir / "yt-dlp")
        ]
    )
    path_ytdlp = _from_path("yt-dlp")

    try:
        module_available = (
            not getattr(sys, "frozen", False)
            and importlib.util.find_spec("yt_dlp") is not None
        )
    except (ImportError, ValueError):
        module_available = False

    if managed_ytdlp:
        managed_executable, managed_version = managed_ytdlp
        yt_dlp = CommandSpec(
            managed_executable,
            source=f"自动更新 {managed_version}",
        )
    elif bundled_ytdlp:
        source = "项目 tools 目录" if bundled_ytdlp.parent == root / "tools" else "安装包内置"
        yt_dlp = CommandSpec(bundled_ytdlp, source=source)
    elif module_available:
        yt_dlp = CommandSpec(
            Path(sys.executable).resolve(),
            ("-m", "yt_dlp"),
            "当前 Python 环境",
        )
    elif path_ytdlp:
        yt_dlp = CommandSpec(path_ytdlp, source="系统 PATH")
    else:
        yt_dlp = None

    bundled_ffmpeg = _first_existing(
        [
            candidate
            for tools_dir in tools_dirs
            for candidate in (tools_dir / "ffmpeg.exe", tools_dir / "ffmpeg")
        ]
    )
    bundled_ffprobe = _first_existing(
        [
            candidate
            for tools_dir in tools_dirs
            for candidate in (tools_dir / "ffprobe.exe", tools_dir / "ffprobe")
        ]
    )
    path_ffmpeg = _from_path("ffmpeg")
    path_ffprobe = _from_path("ffprobe")

    ffmpeg: Path | None = None
    ffprobe: Path | None = None
    ffmpeg_source = ""
    if (
        bundled_ffmpeg
        and bundled_ffprobe
        and bundled_ffmpeg.parent == bundled_ffprobe.parent
    ):
        ffmpeg = bundled_ffmpeg
        ffprobe = bundled_ffprobe
        ffmpeg_source = (
            "项目 tools 目录" if bundled_ffmpeg.parent == root / "tools" else "安装包内置"
        )
    elif managed_ffmpeg:
        ffmpeg, ffprobe, ffmpeg_version = managed_ffmpeg
        ffmpeg_source = (
            f"自动补充 {ffmpeg_version}"
            if ffmpeg_version and ffmpeg_version != "latest"
            else "自动补充"
        )
    elif path_ffmpeg and path_ffprobe and path_ffmpeg.parent == path_ffprobe.parent:
        ffmpeg = path_ffmpeg
        ffprobe = path_ffprobe
        ffmpeg_source = "系统 PATH"
    else:
        ffmpeg = bundled_ffmpeg or path_ffmpeg
        ffprobe = bundled_ffprobe or path_ffprobe
        if ffmpeg:
            ffmpeg_source = (
                "项目 tools 目录"
                if bundled_ffmpeg and ffmpeg == bundled_ffmpeg and ffmpeg.parent == root / "tools"
                else ("安装包内置" if bundled_ffmpeg and ffmpeg == bundled_ffmpeg else "系统 PATH")
            )

    bundled_deno = _first_existing(
        [
            candidate
            for tools_dir in tools_dirs
            for candidate in (tools_dir / "deno.exe", tools_dir / "deno")
        ]
    )
    path_deno = _from_path("deno")
    deno_source = ""
    if bundled_deno:
        deno: Path | None = bundled_deno
        deno_source = (
            "项目 tools 目录" if bundled_deno.parent == root / "tools" else "安装包内置"
        )
    elif managed_deno:
        deno, deno_version = managed_deno
        deno_source = f"自动补充 {deno_version}" if deno_version else "自动补充"
    elif path_deno:
        deno = path_deno
        deno_source = "系统 PATH"
    else:
        deno = None

    return Toolchain(
        yt_dlp=yt_dlp,
        ffmpeg=ffmpeg,
        ffprobe=ffprobe,
        deno=deno,
        ffmpeg_source=ffmpeg_source,
        deno_source=deno_source,
    )
