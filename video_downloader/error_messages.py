from __future__ import annotations

from dataclasses import dataclass

FRESH_BROWSER_COOKIES_MARKER = (
    "fresh cookies (not necessarily logged in) are needed"
)


@dataclass(frozen=True, slots=True)
class FriendlyErrorDiagnosis:
    title: str
    summary: str
    action: str | None = None
    action_label: str = ""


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


def diagnose_user_friendly_error(message: str) -> FriendlyErrorDiagnosis | None:
    """Translate raw yt-dlp / OS error text into plain beginner-friendly guidance."""

    normalized = message.casefold()

    if any(
        marker in normalized
        for marker in (
            "no space left on device",
            "disk full",
            "errno 28",
            "winerror 112",
            "not enough space on the disk",
        )
    ):
        return FriendlyErrorDiagnosis(
            title="电脑磁盘空间不足",
            summary="当前保存文件夹所在的磁盘已满，请清理磁盘空间或更换到其他磁盘目录后再试。",
            action="open_settings",
            action_label="更换保存目录",
        )

    if any(
        marker in normalized
        for marker in (
            "sign in to confirm",
            "not a bot",
            "login required",
            "logged-in",
            "please log in",
            "confirm your age",
            "age-restricted",
            "authentication",
            "需要登录",
        )
    ):
        return FriendlyErrorDiagnosis(
            title="该视频需要网页登录或安全验证",
            summary=(
                "目标网站要求完成账号登录或人机验证后才能下载该内容。"
                "请点击下方按钮打开内置验证窗口完成扫码登录或验证后再试。"
            ),
            action="open_auth",
            action_label="打开网页验证",
        )

    if any(
        marker in normalized
        for marker in (
            "大会员",
            "付费",
            "members-only",
            "member-only",
            "premium",
            "drm",
            "widevine",
            "playready",
            "fairplay",
            "not available in your country",
            "geo-restricted",
        )
    ):
        return FriendlyErrorDiagnosis(
            title="该视频受平台会员、地区或版权加密限制",
            summary=(
                "该内容属于付费/会员专享、受所在地区限制，或使用了 DRM 加密保护。"
                "若您已开通对应网站会员，可先在内置验证窗口登录账号后重试。"
            ),
            action="open_auth",
            action_label="登录账号重试",
        )

    if any(
        marker in normalized
        for marker in (
            "is live and cannot",
            "live event will begin",
            "premieres in",
            "this live event",
        )
    ):
        return FriendlyErrorDiagnosis(
            title="暂不支持未结束的直播或预告页",
            summary="当前链接是正在进行的直播或尚未开播的预告，请等待直播结束生成回放视频后再下载。",
        )

    if any(
        marker in normalized
        for marker in (
            "video unavailable",
            "private video",
            "http error 404",
            "404: not found",
            "this video has been removed",
            "视频不见了",
            "已被删除",
        )
    ):
        return FriendlyErrorDiagnosis(
            title="视频不存在或已被设为私密",
            summary="该视频可能已被作者删除、设为仅自己可见，或分享链接已失效。请先在浏览器确认原网页能否正常播放。",
        )

    if any(
        marker in normalized
        for marker in (
            "timed out",
            "timeout",
            "winerror 10061",
            "winerror 10060",
            "winerror 10054",
            "connection refused",
            "connection reset",
            "cannot connect to proxy",
            "proxyerror",
            "unable to download webpage",
            "network is unreachable",
            "ssl: eof",
            "getaddrinfo failed",
        )
    ):
        return FriendlyErrorDiagnosis(
            title="网络连接失败或超时",
            summary=(
                "无法顺畅连接到目标视频网站。如果您正在访问海外站点（如 YouTube）"
                "或开启了代理软件，请检查“设置 → 网络代理”是否填写正确。"
            ),
            action="open_settings",
            action_label="检查网络代理",
        )

    return None
