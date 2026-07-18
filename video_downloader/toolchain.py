from __future__ import annotations

from dataclasses import dataclass
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys

from .app_paths import managed_updates_dir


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

    @property
    def ready(self) -> bool:
        return self.yt_dlp is not None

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
    return Path(found).resolve() if found else None


def _managed_ytdlp(update_dir: Path) -> tuple[Path, str] | None:
    manifest_path = update_dir / "yt-dlp-current.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        filename = str(manifest["filename"])
        version = str(manifest["version"])
        expected_hash = str(manifest["sha256"]).lower()
        if Path(filename).name != filename or not filename.lower().endswith(".exe"):
            return None
        if len(expected_hash) != 64:
            return None
        executable = (update_dir / filename).resolve()
        if executable.parent != update_dir.resolve() or not executable.is_file():
            return None
        actual_hash = hashlib.sha256(executable.read_bytes()).hexdigest()
        if actual_hash != expected_hash:
            return None
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return executable, version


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
    managed_ytdlp = _managed_ytdlp(managed_root.resolve()) if managed_root else None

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

    ffmpeg = _first_existing(
        [
            candidate
            for tools_dir in tools_dirs
            for candidate in (tools_dir / "ffmpeg.exe", tools_dir / "ffmpeg")
        ]
    )
    ffmpeg = ffmpeg or _from_path("ffmpeg")

    ffprobe = _first_existing(
        [
            candidate
            for tools_dir in tools_dirs
            for candidate in (tools_dir / "ffprobe.exe", tools_dir / "ffprobe")
        ]
    )
    ffprobe = ffprobe or _from_path("ffprobe")

    deno = _first_existing(
        [
            candidate
            for tools_dir in tools_dirs
            for candidate in (tools_dir / "deno.exe", tools_dir / "deno")
        ]
    )
    deno = deno or _from_path("deno")

    return Toolchain(yt_dlp=yt_dlp, ffmpeg=ffmpeg, ffprobe=ffprobe, deno=deno)
