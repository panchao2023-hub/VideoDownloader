import json
import zipfile

import pytest

from video_downloader.app_updater import (
    LATEST_RELEASE_API,
    parse_release,
    perform_app_update_check,
    validate_portable_archive,
)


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
