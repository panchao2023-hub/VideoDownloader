from app import build_argument_parser


def test_startup_arguments_accept_explicit_cookie_and_auto_download() -> None:
    options = build_argument_parser().parse_args(
        [
            "--url",
            "https://www.douyin.com/video/123",
            "--cookie-browser",
            "chrome",
            "--auto-download",
        ]
    )

    assert options.url == "https://www.douyin.com/video/123"
    assert options.cookie_browser == "chrome"
    assert options.auto_download is True


def test_startup_arguments_do_not_read_browser_cookie_by_default() -> None:
    options = build_argument_parser().parse_args([])

    assert options.cookie_browser is None
    assert options.auto_download is False
