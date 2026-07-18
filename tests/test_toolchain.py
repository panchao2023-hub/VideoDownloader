from pathlib import Path

from video_downloader.toolchain import discover_toolchain


def touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"test executable placeholder")
    return path.resolve()


def test_project_tools_are_discovered_without_using_cwd(tmp_path: Path) -> None:
    yt_dlp = touch(tmp_path / "tools" / "yt-dlp.exe")
    ffmpeg = touch(tmp_path / "tools" / "ffmpeg.exe")
    ffprobe = touch(tmp_path / "tools" / "ffprobe.exe")
    deno = touch(tmp_path / "tools" / "deno.exe")

    tools = discover_toolchain(tmp_path)

    assert tools.yt_dlp is not None
    assert tools.yt_dlp.program == yt_dlp
    assert tools.yt_dlp.source == "项目 tools 目录"
    assert tools.ffmpeg == ffmpeg
    assert tools.ffprobe == ffprobe
    assert tools.deno == deno


def test_frozen_bundle_tools_are_discovered_from_resource_root(tmp_path: Path) -> None:
    app_root = tmp_path / "portable"
    resource_root = app_root / "_internal"
    yt_dlp = touch(resource_root / "tools" / "yt-dlp.exe")
    ffmpeg = touch(resource_root / "tools" / "ffmpeg.exe")
    ffprobe = touch(resource_root / "tools" / "ffprobe.exe")
    deno = touch(resource_root / "tools" / "deno.exe")

    tools = discover_toolchain(app_root, resource_root=resource_root)

    assert tools.yt_dlp is not None
    assert tools.yt_dlp.program == yt_dlp
    assert tools.yt_dlp.source == "安装包内置"
    assert tools.ffmpeg == ffmpeg
    assert tools.ffprobe == ffprobe
    assert tools.deno == deno
