from video_downloader.error_messages import (
    browser_cookie_read_failed,
    browser_cookie_read_guidance,
    fresh_cookie_guidance,
    is_transient_download_error,
    needs_fresh_browser_cookies,
)


def test_detects_fresh_browser_cookie_error_case_insensitively() -> None:
    message = (
        "ERROR: [Douyin] 123: Fresh cookies (not necessarily logged in) are needed"
    )

    assert needs_fresh_browser_cookies(message)
    assert needs_fresh_browser_cookies(message.upper())
    assert not needs_fresh_browser_cookies("ERROR: Video unavailable")
    assert not needs_fresh_browser_cookies(
        "ERROR: [OtherSite] Fresh cookies (not necessarily logged in) are needed"
    )


def test_cookie_guidance_names_selected_browser() -> None:
    assert "Chrome" in fresh_cookie_guidance("Chrome")
    assert "验证码" in fresh_cookie_guidance()


def test_detects_cookie_database_copy_or_decryption_errors() -> None:
    assert browser_cookie_read_failed(
        "ERROR: Could not copy Chrome cookie database"
    )
    assert browser_cookie_read_failed(
        "WARNING: failed to decrypt cookie with DPAPI"
    )
    assert browser_cookie_read_failed(
        "ERROR: Failed to decrypt with DPAPI. See issue 10927"
    )
    assert browser_cookie_read_failed(
        "ERROR: could not find firefox cookies database"
    )
    assert not browser_cookie_read_failed("ERROR: Permission denied opening video file")
    assert "Edge" in browser_cookie_read_guidance("Edge")
    decrypt_guidance = browser_cookie_read_guidance(
        "Chrome",
        "WARNING: failed to decrypt cookie with DPAPI",
    )
    assert "Firefox" in decrypt_guidance
    assert "管理员" in decrypt_guidance


def test_transient_network_errors_are_retryable_but_cookie_errors_are_not() -> None:
    assert is_transient_download_error("ERROR: HTTP Error 503: Service Unavailable")
    assert is_transient_download_error("connection reset by peer")
    assert not is_transient_download_error("Fresh cookies are needed")
