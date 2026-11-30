from pathlib import Path

import pytest

from video_downloader.models import (
    AnalysisRequest,
    DownloadOptions,
    OptionValidationError,
    validate_proxy_url,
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


@pytest.mark.parametrize(
    ("raw_proxy", "expected"),
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("direct", "direct"),
        (" DIRECT ", "direct"),
        ("http://127.0.0.1:7890/", "http://127.0.0.1:7890"),
        ("https://proxy.example.com:8443", "https://proxy.example.com:8443"),
        ("socks5://127.0.0.1:1080", "socks5://127.0.0.1:1080"),
        ("socks5h://[::1]:1080/", "socks5h://[::1]:1080"),
    ],
)
def test_validate_proxy_url_accepts_supported_schemes(
    raw_proxy: str | None,
    expected: str | None,
) -> None:
    assert validate_proxy_url(raw_proxy) == expected


@pytest.mark.parametrize(
    "bad_proxy",
    [
        "ftp://127.0.0.1:21",
        "socks4://127.0.0.1:1080",
        "http://user:pass@127.0.0.1:7890",
        "http://127.0.0.1:7890/pac",
        "http://127.0.0.1:7890?token=1",
        "http://127.0.0.1:99999",
        "http://127.0.0.1:7890 --evil",
        "127.0.0.1:7890",
    ],
)
def test_validate_proxy_url_rejects_unsafe_or_malformed_values(bad_proxy: str) -> None:
    with pytest.raises(OptionValidationError):
        validate_proxy_url(bad_proxy)


def test_download_options_requires_ffmpeg_matrix(tmp_path: Path) -> None:
    plain_auto = DownloadOptions(
        url="https://example.com/v",
        output_dir=tmp_path,
        media_kind="video",
        output_format="auto",
        subtitle_mode="none",
        embed_thumbnail=False,
        embed_metadata=False,
    )
    assert plain_auto.requires_ffmpeg is False

    assert DownloadOptions(
        url="https://example.com/v",
        output_dir=tmp_path,
        output_format="mp4",
    ).requires_ffmpeg is True
    assert DownloadOptions(
        url="https://example.com/v",
        output_dir=tmp_path,
        media_kind="audio",
        output_format="mp3",
    ).requires_ffmpeg is True
    assert DownloadOptions(
        url="https://example.com/v",
        output_dir=tmp_path,
        output_format="auto",
        subtitle_mode="manual",
    ).requires_ffmpeg is True
    assert DownloadOptions(
        url="https://example.com/v",
        output_dir=tmp_path,
        output_format="auto",
        embed_metadata=True,
    ).requires_ffmpeg is True
