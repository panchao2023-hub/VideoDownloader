from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from threading import Event

import pytest

from video_downloader import updater
from video_downloader.network import TransferCancelledError
from video_downloader.toolchain import CommandSpec, discover_toolchain
from video_downloader.updater import (
    LATEST_RELEASE_API,
    install_verified_update,
    is_newer_version,
    parse_sha256,
    perform_update_check,
)


def test_date_versions_are_compared_numerically() -> None:
    assert is_newer_version("2026.07.04", "2026.06.30")
    assert not is_newer_version("2026.07.04", "2026.07.04")
    assert not is_newer_version("2025.12.31", "2026.01.01")


def test_checksum_parser_requires_exact_windows_asset() -> None:
    digest = "a" * 64
    text = f"{'b' * 64}  yt-dlp\n{digest}  yt-dlp.exe\n"

    assert parse_sha256(text) == digest


def test_verified_update_is_installed_and_discovered(tmp_path, monkeypatch) -> None:
    payload = b"MZ-safe-yt-dlp-test"
    digest = hashlib.sha256(payload).hexdigest()
    release = {
        "tag_name": "2026.08.01",
        "assets": [
            {
                "name": "SHA2-256SUMS",
                "browser_download_url": (
                    "https://github.com/yt-dlp/yt-dlp/releases/download/"
                    "2026.08.01/SHA2-256SUMS"
                ),
            },
            {
                "name": "yt-dlp.exe",
                "browser_download_url": (
                    "https://github.com/yt-dlp/yt-dlp/releases/download/"
                    "2026.08.01/yt-dlp.exe"
                ),
            },
        ],
    }
    update_dir = tmp_path / "updates"
    monkeypatch.setattr(updater, "managed_updates_dir", lambda: update_dir)

    def fake_fetch(url: str, _limit: int) -> bytes:
        if url == LATEST_RELEASE_API:
            return json.dumps(release).encode("utf-8")
        if url.endswith("SHA2-256SUMS"):
            return f"{digest}  yt-dlp.exe\n".encode("ascii")
        if url.endswith("yt-dlp.exe"):
            return payload
        raise AssertionError(url)

    result = perform_update_check(None, fetch=fake_fetch)

    assert result.status == "updated"
    assert result.latest_version == "2026.08.01"
    assert result.installed_path is not None
    assert result.installed_path.read_bytes() == payload
    manifest = json.loads((update_dir / "yt-dlp-current.json").read_text("utf-8"))
    assert manifest["sha256"] == digest

    tools = discover_toolchain(tmp_path / "app", managed_root=update_dir)
    assert tools.yt_dlp is not None
    assert tools.yt_dlp.program == result.installed_path
    assert tools.yt_dlp.source == "自动更新 2026.08.01"


def test_corrupted_managed_update_is_ignored(tmp_path) -> None:
    app_root = tmp_path / "app"
    bundled = app_root / "tools" / "yt-dlp.exe"
    bundled.parent.mkdir(parents=True)
    bundled.write_bytes(b"bundled")

    update_dir = tmp_path / "updates"
    update_dir.mkdir()
    update_file = update_dir / "yt-dlp-2026.08.01.exe"
    update_file.write_bytes(b"tampered")
    (update_dir / "yt-dlp-current.json").write_text(
        json.dumps(
            {
                "version": "2026.08.01",
                "filename": update_file.name,
                "sha256": "0" * 64,
            }
        ),
        encoding="utf-8",
    )

    tools = discover_toolchain(app_root, managed_root=update_dir)

    assert tools.yt_dlp is not None
    assert tools.yt_dlp.program == bundled.resolve()


def test_current_release_does_not_download_assets() -> None:
    release = {"tag_name": "2026.07.04", "assets": []}
    command = CommandSpec(
        Path(sys.executable),
        ("-c", "print('2026.07.04')"),
        "test",
    )
    calls = []

    def fake_fetch(url: str, _limit: int) -> bytes:
        calls.append(url)
        return json.dumps(release).encode("utf-8")

    result = perform_update_check(command, fetch=fake_fetch)

    assert result.status == "up_to_date"
    assert calls == [LATEST_RELEASE_API]


def test_managed_updates_keep_current_and_previous_versions(
    tmp_path,
    monkeypatch,
) -> None:
    update_dir = tmp_path / "updates"
    monkeypatch.setattr(updater, "managed_updates_dir", lambda: update_dir)

    for version in ("2026.08.01", "2026.08.15", "2026.09.01"):
        payload = f"MZ-{version}".encode("ascii")
        install_verified_update(version, payload, hashlib.sha256(payload).hexdigest())

    installed = sorted(path.name for path in update_dir.glob("yt-dlp-*.exe"))
    assert installed == [
        "yt-dlp-2026.08.15.exe",
        "yt-dlp-2026.09.01.exe",
    ]


def test_ytdlp_update_check_honors_cancellation_before_install(tmp_path) -> None:
    cancel_event = Event()
    release = {
        "tag_name": "2026.09.01",
        "assets": [
            {
                "name": "SHA2-256SUMS",
                "browser_download_url": (
                    "https://github.com/yt-dlp/yt-dlp/releases/download/"
                    "2026.09.01/SHA2-256SUMS"
                ),
            },
            {
                "name": "yt-dlp.exe",
                "browser_download_url": (
                    "https://github.com/yt-dlp/yt-dlp/releases/download/"
                    "2026.09.01/yt-dlp.exe"
                ),
            },
        ],
    }

    def cancelling_fetch(url: str, _limit: int) -> bytes:
        if url == LATEST_RELEASE_API:
            cancel_event.set()
            return json.dumps(release).encode("utf-8")
        raise AssertionError(f"Should not fetch {url} after cancellation")

    with pytest.raises(TransferCancelledError):
        perform_update_check(None, fetch=cancelling_fetch, cancel_event=cancel_event)
    assert not (tmp_path / "updates").exists()
