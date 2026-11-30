from __future__ import annotations

import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path
from threading import Event

import pytest

from video_downloader.dependency_installer import (
    DENO_RELEASE_API,
    FFMPEG_RELEASE_API,
    install_verified_deno_archive,
    install_verified_ffmpeg_archive,
    missing_dependencies,
    parse_flexible_sha256,
    perform_dependency_install,
)
from video_downloader.toolchain import CommandSpec, Toolchain, discover_toolchain


def _build_zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buffer.getvalue()


def test_parse_flexible_sha256_supports_gnu_powershell_and_bare_formats() -> None:
    expected = "ab" * 32
    gnu_text = f"{'cd' * 32}  other.zip\n{expected} *deno-x86_64-pc-windows-msvc.zip\n"
    ps_text = (
        "\r\nAlgorithm : SHA256\r\n"
        f"Hash      : {expected.upper()}\r\n"
        "Path      : C:\\a\\deno\\target\\release\\deno-x86_64-pc-windows-msvc.zip\r\n"
    )
    assert (
        parse_flexible_sha256(gnu_text, "deno-x86_64-pc-windows-msvc.zip") == expected
    )
    assert (
        parse_flexible_sha256(ps_text, "deno-x86_64-pc-windows-msvc.zip") == expected
    )
    assert parse_flexible_sha256(f"  {expected} \n", "any.zip") == expected


def test_missing_dependencies_reports_exact_missing_components(tmp_path: Path) -> None:
    empty = Toolchain(yt_dlp=None, ffmpeg=None, ffprobe=None, deno=None)
    assert missing_dependencies(empty) == ("yt-dlp", "ffmpeg", "deno")

    yt_only = Toolchain(
        yt_dlp=CommandSpec(Path(sys.executable), ("-m", "yt_dlp")),
        ffmpeg=tmp_path / "dir_a" / "ffmpeg.exe",
        ffprobe=tmp_path / "dir_b" / "ffprobe.exe",
        deno=None,
    )
    assert missing_dependencies(yt_only) == ("ffmpeg", "deno")

    complete = Toolchain(
        yt_dlp=CommandSpec(Path(sys.executable), ("-m", "yt_dlp")),
        ffmpeg=tmp_path / "ffmpeg.exe",
        ffprobe=tmp_path / "ffprobe.exe",
        deno=tmp_path / "deno.exe",
    )
    assert missing_dependencies(complete) == ()


def test_verified_ffmpeg_and_deno_install_and_toolchain_discovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("video_downloader.toolchain._from_path", lambda _name: None)
    ffmpeg_bytes = b"MZ-static-ffmpeg-binary"
    ffprobe_bytes = b"MZ-static-ffprobe-binary"
    deno_bytes = b"MZ-deno-runtime-binary"

    ffmpeg_zip = _build_zip(
        {
            "ffmpeg-master-latest-win64-gpl/bin/ffmpeg.exe": ffmpeg_bytes,
            "ffmpeg-master-latest-win64-gpl/bin/ffprobe.exe": ffprobe_bytes,
        }
    )
    ffmpeg_zip_sha = hashlib.sha256(ffmpeg_zip).hexdigest()

    deno_zip = _build_zip({"deno.exe": deno_bytes})
    deno_zip_sha = hashlib.sha256(deno_zip).hexdigest()

    ffmpeg_release = {
        "tag_name": "latest",
        "assets": [
            {
                "name": "ffmpeg-master-latest-win64-gpl.zip",
                "size": len(ffmpeg_zip),
                "digest": f"sha256:{ffmpeg_zip_sha}",
                "browser_download_url": (
                    "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/"
                    "latest/ffmpeg-master-latest-win64-gpl.zip"
                ),
            }
        ],
    }
    deno_release = {
        "tag_name": "v2.9.8",
        "assets": [
            {
                "name": "deno-x86_64-pc-windows-msvc.zip",
                "size": len(deno_zip),
                "browser_download_url": (
                    "https://github.com/denoland/deno/releases/download/"
                    "v2.9.8/deno-x86_64-pc-windows-msvc.zip"
                ),
            },
            {
                "name": "deno-x86_64-pc-windows-msvc.zip.sha256sum",
                "size": 177,
                "browser_download_url": (
                    "https://github.com/denoland/deno/releases/download/"
                    "v2.9.8/deno-x86_64-pc-windows-msvc.zip.sha256sum"
                ),
            },
        ],
    }

    def fake_fetch(url: str, _limit: int) -> bytes:
        if url == FFMPEG_RELEASE_API:
            return json.dumps(ffmpeg_release).encode("utf-8")
        if url == DENO_RELEASE_API:
            return json.dumps(deno_release).encode("utf-8")
        if url.endswith(".sha256sum"):
            return f"Algorithm : SHA256\r\nHash : {deno_zip_sha.upper()}\r\n".encode(
                "ascii"
            )
        raise AssertionError(url)

    def fake_stream(
        url: str,
        destination: Path,
        _max_bytes: int,
        progress,
        _proxy: str | None,
        _cancel: Event | None,
    ) -> str:
        payload = ffmpeg_zip if "FFmpeg-Builds" in url else deno_zip
        destination.write_bytes(payload)
        if progress:
            progress(len(payload), len(payload))
        return hashlib.sha256(payload).hexdigest()

    update_dir = tmp_path / "updates"
    initial_toolchain = Toolchain(
        yt_dlp=CommandSpec(Path(sys.executable), ("-m", "yt_dlp")),
        ffmpeg=None,
        ffprobe=None,
        deno=None,
    )
    installed_events: list[str] = []

    result = perform_dependency_install(
        initial_toolchain,
        fetch=fake_fetch,
        stream_download=fake_stream,
        on_component_installed=installed_events.append,
        update_dir=update_dir,
        machine="AMD64",
    )

    assert result.status == "installed"
    assert result.installed == ("ffmpeg", "deno")
    assert installed_events == ["ffmpeg", "deno"]
    assert list(update_dir.glob("*.tmp")) == []

    discovered = discover_toolchain(tmp_path / "app", managed_root=update_dir)
    assert discovered.media_tools_ready is True
    assert discovered.ffmpeg is not None and discovered.ffmpeg.read_bytes() == ffmpeg_bytes
    assert (
        discovered.ffprobe is not None
        and discovered.ffprobe.read_bytes() == ffprobe_bytes
    )
    assert discovered.deno is not None and discovered.deno.read_bytes() == deno_bytes
    assert discovered.ffmpeg_source == "自动补充"
    assert discovered.deno_source == "自动补充 2.9.8"

    # Tampering with managed deno binary invalidates discovery
    discovered.deno.write_bytes(b"corrupted")
    rechecked = discover_toolchain(tmp_path / "app", managed_root=update_dir)
    assert rechecked.media_tools_ready is True
    assert rechecked.deno is None


def test_archive_checksum_mismatch_and_unsafe_zip_paths_are_rejected(
    tmp_path: Path,
) -> None:
    good_zip = tmp_path / "deno.zip"
    good_zip.write_bytes(_build_zip({"deno.exe": b"MZ-deno"}))

    with pytest.raises(ValueError, match="SHA-256"):
        install_verified_deno_archive(
            good_zip,
            version="2.9.8",
            expected_archive_sha256="0" * 64,
            update_dir=tmp_path / "updates",
        )

    unsafe_zip = tmp_path / "unsafe.zip"
    unsafe_bytes = _build_zip(
        {
            "../evil.exe": b"bad",
            "bin/ffmpeg.exe": b"MZ-1",
            "bin/ffprobe.exe": b"MZ-2",
        }
    )
    unsafe_zip.write_bytes(unsafe_bytes)
    with pytest.raises(ValueError, match="不安全的文件路径"):
        install_verified_ffmpeg_archive(
            unsafe_zip,
            version="latest",
            expected_archive_sha256=hashlib.sha256(unsafe_bytes).hexdigest(),
            update_dir=tmp_path / "updates",
        )


def test_partial_success_and_cancellation_preserve_earlier_components(
    tmp_path: Path,
) -> None:
    ffmpeg_zip = _build_zip(
        {
            "pkg/bin/ffmpeg.exe": b"MZ-ffmpeg",
            "pkg/bin/ffprobe.exe": b"MZ-ffprobe",
        }
    )
    ffmpeg_sha = hashlib.sha256(ffmpeg_zip).hexdigest()
    ffmpeg_release = {
        "tag_name": "latest",
        "assets": [
            {
                "name": "ffmpeg-master-latest-win64-gpl.zip",
                "size": len(ffmpeg_zip),
                "digest": f"sha256:{ffmpeg_sha}",
                "browser_download_url": (
                    "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/"
                    "latest/ffmpeg-master-latest-win64-gpl.zip"
                ),
            }
        ],
    }

    cancel_event = Event()

    def fetch_then_cancel(url: str, _limit: int) -> bytes:
        if url == FFMPEG_RELEASE_API:
            return json.dumps(ffmpeg_release).encode("utf-8")
        if url == DENO_RELEASE_API:
            cancel_event.set()
            raise RuntimeError("unreachable")
        raise AssertionError(url)

    def stream_ffmpeg(
        _url: str,
        destination: Path,
        _max_bytes: int,
        _progress,
        _proxy: str | None,
        _cancel: Event | None,
    ) -> str:
        destination.write_bytes(ffmpeg_zip)
        return ffmpeg_sha

    toolchain = Toolchain(
        yt_dlp=CommandSpec(Path(sys.executable), ("-m", "yt_dlp")),
        ffmpeg=None,
        ffprobe=None,
        deno=None,
    )
    update_dir = tmp_path / "updates"
    partial_result = perform_dependency_install(
        toolchain,
        fetch=fetch_then_cancel,
        stream_download=stream_ffmpeg,
        update_dir=update_dir,
        machine="AMD64",
    )
    assert partial_result.status == "partial"
    assert partial_result.installed == ("ffmpeg",)
    assert partial_result.failed == ("deno",)

    # Pre-cancelled run exits immediately
    cancelled = perform_dependency_install(
        toolchain,
        update_dir=update_dir,
        cancel_event=cancel_event,
    )
    assert cancelled.status == "cancelled"
