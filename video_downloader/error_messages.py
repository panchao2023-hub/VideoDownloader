from __future__ import annotations


FRESH_BROWSER_COOKIES_MARKER = (
    "fresh cookies (not necessarily logged in) are needed"
)


def needs_fresh_browser_cookies(message: str) -> bool:
    """Return whether yt-dlp explicitly requested a fresh browser cookie jar."""

    normalized = message.casefold()
    return "douyin" in normalized and FRESH_BROWSER_COOKIES_MARKER in normalized


def fresh_cookie_guidance(browser_name: str | None = None) -> str:
    if browser_name:
        return (
            f"抖音仍未接受从 {browser_name} 读取的 Cookie。\n\n"
            "请先用该浏览器打开这个视频页面，完成可能出现的验证码或安全验证，"
            "建议完全退出浏览器后再试，或换另一个浏览器。\n\n"
            "抖音接口变化时，即使 Cookie 正确也可能暂时无法解析。"
        )
    return (
        "请先在 Chrome、Edge 或 Firefox 中打开这个抖音链接，完成可能出现的"
        "验证码或安全验证，建议完全退出浏览器后，再选择同一个浏览器重试。"
        "公开内容通常不要求登录，但 Cookie 必须是最近生成的。"
    )


def browser_cookie_read_failed(message: str) -> bool:
    normalized = message.casefold()
    if "failed to decrypt with dpapi" in normalized:
        return True
    if "cookie" not in normalized:
        return False
    return any(
        marker in normalized
        for marker in (
            "could not copy",
            "could not find",
            "failed to decrypt",
            "unable to decrypt",
            "cookie database is locked",
            "cookies database is locked",
            "permission denied",
        )
    )


def browser_cookie_read_guidance(
    browser_name: str | None = None,
    error_message: str = "",
) -> str:
    browser = browser_name or "所选浏览器"
    normalized = error_message.casefold()
    if "decrypt" in normalized or "dpapi" in normalized:
        return (
            f"yt-dlp 无法安全解密 {browser} 的 Cookie。建议改用 Firefox，"
            "不要关闭浏览器安全功能，也不要以管理员身份运行本软件。"
        )
    return (
        f"yt-dlp 无法读取 {browser} 的 Cookie 数据。请先保存浏览器中的工作，"
        "完全退出浏览器（包括后台驻留进程）后再试。若仍然失败，请换用 Edge、"
        "Chrome 或 Firefox 中的另一个浏览器。"
    )


def is_transient_download_error(message: str) -> bool:
    """Return whether retrying later is likely to succeed without user action."""

    normalized = message.casefold()
    return any(
        marker in normalized
        for marker in (
            "http error 429",
            "too many requests",
            "http error 500",
            "http error 502",
            "http error 503",
            "http error 504",
            "timed out",
            "timeout",
            "connection reset",
            "connection refused",
            "remote end closed connection",
            "temporary failure",
            "network is unreachable",
        )
    )
