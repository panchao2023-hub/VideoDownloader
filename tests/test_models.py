from pathlib import Path

import pytest

from video_downloader.models import (
    AnalysisRequest,
    DownloadOptions,
    OptionValidationError,
    validate_web_url,
)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/watch?v=1&token=a%20b",
        " http://127.0.0.1:8080/video ",
        "HTTPS://例子.测试/视频",
        "https://[::1]/video",
    ],
)
def test_validate_web_url_accepts_http_urls(url: str) -> None:
    assert validate_web_url(url) == url.strip()


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "file:///C:/video.mp4",
        "javascript:alert(1)",
        "https:///missing-host",
        "https://user:secret@example.com/video",
        "https://example.com:99999/video",
        "https://example.com/video\n--exec",
        r"C:\videos\file.mp4",
    ],
)
def test_validate_web_url_rejects_unsafe_or_invalid_values(url: str) -> None:
    with pytest.raises(OptionValidationError):
        validate_web_url(url)


def test_download_options_keep_unicode_and_spaces_as_path(tmp_path: Path) -> None:
    output = tmp_path / "中文 目录"
    options = DownloadOptions(
        url="https://example.com/watch?v=1&token=a%20b",
        output_dir=output,
    ).validated()

    assert options.output_dir == output.resolve()
    assert options.url.endswith("token=a%20b")


def test_cookie_file_must_exist_and_cannot_mix_with_browser(tmp_path: Path) -> None:
    missing = tmp_path / "missing.txt"
    with pytest.raises(OptionValidationError):
        AnalysisRequest(
            url="https://www.douyin.com/video/123",
            cookie_file=missing,
        ).validated()

    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    with pytest.raises(OptionValidationError):
        AnalysisRequest(
            url="https://www.douyin.com/video/123",
            cookie_browser="firefox",
            cookie_file=cookie_file,
        ).validated()
