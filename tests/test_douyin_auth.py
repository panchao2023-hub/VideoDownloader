from __future__ import annotations

import time

from video_downloader.douyin_auth import (
    BrowserCookie,
    codec_compatibility_notice,
    is_bilibili_url,
    is_douyin_url,
    match_builtin_site,
    purge_profile_data_if_requested,
    request_profile_data_purge,
    write_netscape_cookie_file,
)


def test_h264_compatibility_notice_only_appears_for_unsupported_codec() -> None:
    assert "不影响 Cookie 验证和下载" in codec_compatibility_notice("")
    assert "不影响 Cookie 验证和下载" in codec_compatibility_notice(None)
    assert codec_compatibility_notice("maybe") == ""
    assert codec_compatibility_notice("probably") == ""


def test_douyin_url_detection_does_not_accept_lookalike_hosts() -> None:
    assert is_douyin_url("https://www.douyin.com/video/123")
    assert is_douyin_url("https://v.douyin.com/abc/")
    assert not is_douyin_url("https://douyin.com.example.org/video/123")
    assert not is_douyin_url("https://example.org/?next=https://douyin.com")


def test_cookie_export_contains_only_valid_douyin_records() -> None:
    cookies = [
        BrowserCookie(
            domain=".douyin.com",
            path="/",
            name=b"ttwid",
            value=b"safe-value",
            secure=True,
            http_only=True,
            expires=int(time.time()) + 3600,
        ),
        BrowserCookie(
            domain=".example.com",
            path="/",
            name=b"private",
            value=b"must-not-leak",
            secure=True,
            http_only=False,
            expires=0,
        ),
        BrowserCookie(
            domain=".douyin.com",
            path="/",
            name=b"expired",
            value=b"old",
            secure=False,
            http_only=False,
            expires=1,
        ),
    ]

    path = write_netscape_cookie_file(cookies)
    assert path is not None
    try:
        content = path.read_bytes()
        assert b"#HttpOnly_.douyin.com\tTRUE\t/\tTRUE" in content
        assert b"ttwid\tsafe-value" in content
        assert b"must-not-leak" not in content
        assert b"expired" not in content
    finally:
        path.unlink(missing_ok=True)


def test_cookie_export_returns_none_without_douyin_cookie() -> None:
    assert write_netscape_cookie_file([]) is None


def test_requested_profile_purge_removes_only_webengine_data(tmp_path) -> None:
    profile_root = tmp_path / "douyin"
    profile_dir = profile_root / "profile"
    cache_dir = profile_root / "cache"
    unrelated = profile_root / "keep-me.txt"
    profile_dir.mkdir(parents=True)
    cache_dir.mkdir()
    (profile_dir / "Local Storage").mkdir()
    (profile_dir / "Local Storage" / "data").write_text("private", encoding="utf-8")
    (cache_dir / "cache.bin").write_bytes(b"cache")
    unrelated.write_text("keep", encoding="utf-8")

    marker = request_profile_data_purge(profile_root)

    assert marker.is_file()
    assert purge_profile_data_if_requested(profile_root)
    assert not profile_dir.exists()
    assert not cache_dir.exists()
    assert not marker.exists()
    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert not purge_profile_data_if_requested(profile_root)


def test_multi_site_matching_and_domain_isolated_cookie_export() -> None:
    bili_site = match_builtin_site("https://www.bilibili.com/video/BV1xx411c7mD")
    assert bili_site is not None and bili_site.key == "bilibili"
    assert bili_site.requires_initial_cookie is False
    assert is_bilibili_url("https://b23.tv/abc")
    assert match_builtin_site("https://www.xiaohongshu.com/explore/123") is not None
    assert match_builtin_site("https://www.youtube.com/watch?v=123") is not None
    assert match_builtin_site("https://example.org/video") is None

    cookies = [
        BrowserCookie(
            domain=".bilibili.com",
            path="/",
            name=b"SESSDATA",
            value=b"bili-secret",
            secure=True,
            http_only=True,
            expires=int(time.time()) + 3600,
        ),
        BrowserCookie(
            domain=".douyin.com",
            path="/",
            name=b"ttwid",
            value=b"douyin-token",
            secure=True,
            http_only=True,
            expires=int(time.time()) + 3600,
        ),
    ]
    bili_jar = write_netscape_cookie_file(
        cookies,
        host_suffixes=bili_site.host_suffixes,
    )
    assert bili_jar is not None
    try:
        raw = bili_jar.read_bytes()
        assert b"SESSDATA\tbili-secret" in raw
        assert b"douyin-token" not in raw
    finally:
        bili_jar.unlink(missing_ok=True)
