from __future__ import annotations

import json
import time
import zipfile
from email.message import Message
from threading import Event

import pytest

from tests.conftest import ensure_qapp
from video_downloader import app_updater
from video_downloader.app_updater import (
    LATEST_RELEASE_API,
    AppUpdater,
    AppUpdateResult,
    download_verified_archive,
    parse_release,
    perform_app_update_check,
    validate_portable_archive,
)
from video_downloader.network import TransferCancelledError


def release_payload(version: str = "1.1.0") -> dict:
    filename = f"VideoDownloader-v{version}-win-x64.zip"
    return {
        "tag_name": f"v{version}",
        "html_url": (
            "https://github.com/panchao2023-hub/VideoDownloader/releases/"
            f"tag/v{version}"
        ),
        "assets": [
            {
                "name": filename,
                "browser_download_url": (
                    "https://github.com/panchao2023-hub/VideoDownloader/releases/"
                    f"download/v{version}/{filename}"
                ),
                "size": 123456,
                "digest": "sha256:" + "a" * 64,
            }
        ],
    }


def test_app_update_check_selects_versioned_verified_asset() -> None:
    payload = release_payload()
    calls = []

    def fetch(url: str, _limit: int) -> bytes:
        calls.append(url)
        return json.dumps(payload).encode("utf-8")

    result = perform_app_update_check("1.0.0", fetch=fetch)

    assert calls == [LATEST_RELEASE_API]
    assert result.status == "update_available"
    assert result.latest_version == "1.1.0"
    assert result.expected_sha256 == "a" * 64
    assert result.asset_name == "VideoDownloader-v1.1.0-win-x64.zip"


def test_current_app_release_does_not_require_asset() -> None:
    payload = release_payload("1.0.0")
    payload["assets"] = []
    result = parse_release(payload, "1.0.0")
    assert result.status == "up_to_date"


def test_app_update_rejects_ambiguous_tag_and_mismatched_asset_url() -> None:
    ambiguous = release_payload()
    ambiguous["tag_name"] = "vv1.1.0"
    with pytest.raises(ValueError, match="版本号无效"):
        parse_release(ambiguous, "1.0.0")

    mismatched = release_payload()
    mismatched["assets"][0]["browser_download_url"] = (
        "https://github.com/panchao2023-hub/VideoDownloader/releases/"
        "download/v1.0.0/VideoDownloader-v1.1.0-win-x64.zip"
    )
    with pytest.raises(ValueError, match="Release 下载地址"):
        parse_release(mismatched, "1.0.0")


def test_portable_archive_rejects_path_traversal(tmp_path) -> None:
    valid = tmp_path / "valid.zip"
    with zipfile.ZipFile(valid, "w") as package:
        package.writestr("VideoDownloader/VideoDownloader.exe", b"MZ")
        package.writestr("VideoDownloader/_internal/runtime.dll", b"dll")
    validate_portable_archive(valid)

    unsafe = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(unsafe, "w") as package:
        package.writestr("VideoDownloader/VideoDownloader.exe", b"MZ")
        package.writestr("VideoDownloader/../../outside.txt", b"bad")
    with pytest.raises(ValueError, match="不安全"):
        validate_portable_archive(unsafe)


def test_portable_archive_requires_runtime_directory(tmp_path) -> None:
    incomplete = tmp_path / "incomplete.zip"
    with zipfile.ZipFile(incomplete, "w") as package:
        package.writestr("VideoDownloader/VideoDownloader.exe", b"MZ")
    with pytest.raises(ValueError, match="运行时目录"):
        validate_portable_archive(incomplete)


def test_app_update_check_falls_back_to_sha256sums_asset() -> None:
    version = "1.2.0"
    archive_name = f"VideoDownloader-v{version}-win-x64.zip"
    sums_url = (
        f"https://github.com/panchao2023-hub/VideoDownloader/releases/"
        f"download/v{version}/SHA256SUMS"
    )
    digest = "c" * 64
    payload = release_payload(version)
    payload["assets"][0]["digest"] = None
    payload["assets"].append(
        {
            "name": "SHA256SUMS",
            "browser_download_url": sums_url,
            "size": 96,
        }
    )

    calls: list[str] = []

    def fetch(url: str, _limit: int) -> bytes:
        calls.append(url)
        if url == LATEST_RELEASE_API:
            return json.dumps(payload).encode("utf-8")
        if url == sums_url:
            return f"{digest}  {archive_name}\n".encode("ascii")
        raise AssertionError(url)

    result = perform_app_update_check("1.1.1", fetch=fetch)
    assert calls == [LATEST_RELEASE_API, sums_url]
    assert result.status == "update_available"
    assert result.expected_sha256 == digest

    # Missing both digest and SHA256SUMS must fail closed
    missing_both = release_payload(version)
    missing_both["assets"][0]["digest"] = ""
    with pytest.raises(ValueError, match="SHA-256"):
        perform_app_update_check(
            "1.1.1",
            fetch=lambda _url, _limit: json.dumps(missing_both).encode("utf-8"),
        )


def test_download_verified_archive_cancellation_cleans_temp_file_and_emits_cancelled(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = ensure_qapp()
    monkeypatch.setattr(app_updater, "user_data_root", lambda: tmp_path)

    class _SlowArchiveResponse:
        def __init__(self, cancel_event: Event) -> None:
            self._cancel = cancel_event
            self._chunks = [b"PK\x03\x04" + b"a" * 1024, b"b" * 1024]
            self.headers = Message()
            self.headers["Content-Length"] = "2052"

        def geturl(self) -> str:
            return (
                "https://github.com/panchao2023-hub/VideoDownloader/releases/"
                "download/v1.2.0/VideoDownloader-v1.2.0-win-x64.zip"
            )

        def read(self, _size: int = -1) -> bytes:
            if not self._chunks:
                return b""
            chunk = self._chunks.pop(0)
            self._cancel.set()
            return chunk

        def __enter__(self) -> _SlowArchiveResponse:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    class _Opener:
        def __init__(self, cancel_event: Event) -> None:
            self._cancel = cancel_event

        def open(self, _req: object, timeout: float = 60.0) -> _SlowArchiveResponse:
            _ = timeout
            return _SlowArchiveResponse(self._cancel)

    cancel_event = Event()
    monkeypatch.setattr(
        app_updater,
        "build_url_opener",
        lambda _proxy=None: _Opener(cancel_event),
    )

    update_info = AppUpdateResult(
        status="update_available",
        current_version="1.1.1",
        latest_version="1.2.0",
        release_url="https://github.com/panchao2023-hub/VideoDownloader/releases/tag/v1.2.0",
        asset_url=(
            "https://github.com/panchao2023-hub/VideoDownloader/releases/"
            "download/v1.2.0/VideoDownloader-v1.2.0-win-x64.zip"
        ),
        asset_name="VideoDownloader-v1.2.0-win-x64.zip",
        expected_sha256="d" * 64,
    )

    with pytest.raises(TransferCancelledError):
        download_verified_archive(update_info, cancel_event=cancel_event)

    update_dir = tmp_path / "updates" / "app"
    assert list(update_dir.glob("*.tmp")) == []

    # Verify QObject AppUpdater emits status="cancelled" when cancelled
    updater_obj = AppUpdater("1.1.1")
    finished_results: list[AppUpdateResult] = []
    updater_obj.download_finished.connect(finished_results.append)

    def blocking_download(
        _res: AppUpdateResult,
        *,
        progress=None,
        proxy: str | None = None,
        cancel_event: Event | None = None,
    ):
        _ = (progress, proxy)
        assert cancel_event is not None
        deadline = time.monotonic() + 2.0
        while not cancel_event.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        raise TransferCancelledError("已取消软件更新下载。")

    monkeypatch.setattr(app_updater, "download_verified_archive", blocking_download)
    assert updater_obj.download(update_info, proxy="http://127.0.0.1:7890")
    updater_obj.cancel()

    deadline = time.monotonic() + 2.0
    while updater_obj.running and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()

    assert len(finished_results) == 1
    assert finished_results[0].status == "cancelled"


def test_download_verified_archive_supports_socks5_proxy(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib
    import io
    import types

    monkeypatch.setattr(app_updater, "user_data_root", lambda: tmp_path)

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as package:
        package.writestr("VideoDownloader/VideoDownloader.exe", b"MZ-exe")
        package.writestr("VideoDownloader/_internal/runtime.dll", b"dll")
    archive_bytes = zip_buf.getvalue()
    expected_hash = hashlib.sha256(archive_bytes).hexdigest()

    recorded_proxies: list[dict[str, str]] = []

    class _FakeCurlResponse:
        def __init__(self) -> None:
            self.url = (
                "https://github.com/panchao2023-hub/VideoDownloader/releases/"
                "download/v1.3.0/VideoDownloader-v1.3.0-win-x64.zip"
            )
            self.headers = {"Content-Length": str(len(archive_bytes))}

        def raise_for_status(self) -> None:
            return None

        def iter_content(self, chunk_size: int = 262144):
            for offset in range(0, len(archive_bytes), chunk_size):
                yield archive_bytes[offset : offset + chunk_size]

    class _FakeCurlSession:
        def __init__(self, proxies: dict[str, str]) -> None:
            recorded_proxies.append(proxies)

        def __enter__(self) -> _FakeCurlSession:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def get(self, *_args: object, **_kwargs: object) -> _FakeCurlResponse:
            return _FakeCurlResponse()

    fake_curl_module = types.ModuleType("curl_cffi")
    fake_requests = types.SimpleNamespace(Session=_FakeCurlSession)
    fake_curl_module.requests = fake_requests  # type: ignore[attr-defined]
    monkeypatch.setitem(__import__("sys").modules, "curl_cffi", fake_curl_module)

    update_info = AppUpdateResult(
        status="update_available",
        current_version="1.1.1",
        latest_version="1.3.0",
        release_url="https://github.com/panchao2023-hub/VideoDownloader/releases/tag/v1.3.0",
        asset_url=(
            "https://github.com/panchao2023-hub/VideoDownloader/releases/"
            "download/v1.3.0/VideoDownloader-v1.3.0-win-x64.zip"
        ),
        asset_name="VideoDownloader-v1.3.0-win-x64.zip",
        expected_sha256=expected_hash,
    )

    progress_steps: list[tuple[int, int]] = []
    saved = download_verified_archive(
        update_info,
        proxy="socks5h://127.0.0.1:1080/",
        progress=lambda done, total: progress_steps.append((done, total)),
    )

    assert saved.is_file()
    assert saved.read_bytes() == archive_bytes
    assert recorded_proxies == [
        {"http": "socks5h://127.0.0.1:1080", "https": "socks5h://127.0.0.1:1080"}
    ]
    assert progress_steps and progress_steps[-1] == (len(archive_bytes), len(archive_bytes))
