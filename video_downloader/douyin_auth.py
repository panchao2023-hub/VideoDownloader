from __future__ import annotations

import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .app_paths import temp_cookies_dir, user_data_root

try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # pragma: no cover - exercised only in incomplete installations
    QWebEnginePage = None  # type: ignore[assignment]
    QWebEngineProfile = None  # type: ignore[assignment]
    QWebEngineView = None  # type: ignore[assignment]


WEBENGINE_AVAILABLE = QWebEngineProfile is not None and QWebEngineView is not None
DOUYIN_HOST_SUFFIXES = ("douyin.com", "iesdouyin.com")


@dataclass(frozen=True, slots=True)
class BuiltinAuthSite:
    key: str
    label: str
    home_url: str
    host_suffixes: tuple[str, ...]
    requires_initial_cookie: bool = False


BUILTIN_AUTH_SITES: tuple[BuiltinAuthSite, ...] = (
    BuiltinAuthSite(
        key="douyin",
        label="抖音",
        home_url="https://www.douyin.com/",
        host_suffixes=DOUYIN_HOST_SUFFIXES,
        requires_initial_cookie=True,
    ),
    BuiltinAuthSite(
        key="bilibili",
        label="B站 (哔哩哔哩)",
        home_url="https://passport.bilibili.com/login",
        host_suffixes=("bilibili.com", "bilivideo.com", "hdslb.com", "b23.tv"),
        requires_initial_cookie=False,
    ),
    BuiltinAuthSite(
        key="xiaohongshu",
        label="小红书",
        home_url="https://www.xiaohongshu.com/",
        host_suffixes=("xiaohongshu.com", "xhscdn.com", "xhslink.com"),
        requires_initial_cookie=False,
    ),
    BuiltinAuthSite(
        key="kuaishou",
        label="快手",
        home_url="https://www.kuaishou.com/",
        host_suffixes=("kuaishou.com", "yximgs.com"),
        requires_initial_cookie=False,
    ),
    BuiltinAuthSite(
        key="youtube",
        label="YouTube",
        home_url="https://www.youtube.com/",
        host_suffixes=("youtube.com", "youtu.be", "googlevideo.com", "google.com"),
        requires_initial_cookie=False,
    ),
)
ALL_BUILTIN_HOST_SUFFIXES: tuple[str, ...] = tuple(
    suffix for site in BUILTIN_AUTH_SITES for suffix in site.host_suffixes
)
PROFILE_PURGE_MARKER = ".clear-on-next-start"
COOKIE_TEMP_PREFIX = "video-downloader-douyin-"
H264_CODEC_QUERY = 'video/mp4; codecs="avc1.42E01E, mp4a.40.2"'
H264_COMPATIBILITY_NOTICE = (
    "内置验证页可能无法播放部分 H.264 视频，但这不影响 Cookie 验证和下载。"
    "完成网页要求的登录或安全验证后即可返回下载器。"
)


def _profile_data_paths(profile_root: Path) -> tuple[Path, Path]:
    resolved_root = profile_root.expanduser().resolve()
    return resolved_root / "profile", resolved_root / "cache"


def request_profile_data_purge(profile_root: Path) -> Path:
    """Request a full WebEngine profile purge before it is opened next time."""

    resolved_root = profile_root.expanduser().resolve()
    resolved_root.mkdir(parents=True, exist_ok=True)
    marker = resolved_root / PROFILE_PURGE_MARKER
    marker.write_text("pending\n", encoding="ascii")
    return marker


def purge_profile_data_if_requested(profile_root: Path) -> bool:
    """Delete only this application's known WebEngine data directories."""

    resolved_root = profile_root.expanduser().resolve()
    marker = resolved_root / PROFILE_PURGE_MARKER
    if not marker.is_file():
        return False

    for target in _profile_data_paths(resolved_root):
        if target.parent != resolved_root:
            raise RuntimeError("拒绝清理范围异常的内置网页数据目录。")
        if target.exists():
            shutil.rmtree(target)
    marker.unlink(missing_ok=True)
    return True


def cleanup_stale_cookie_files(cookie_dir: Path | None = None) -> int:
    """Remove leftover temporary Douyin cookie files from previous interrupted runs."""

    target_dir = (cookie_dir or temp_cookies_dir()).expanduser().resolve()
    if not target_dir.is_dir():
        return 0
    removed = 0
    for candidate in target_dir.glob(f"{COOKIE_TEMP_PREFIX}*.txt"):
        try:
            if candidate.resolve().parent == target_dir:
                candidate.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


def _host_matches(host_or_domain: str, suffixes: tuple[str, ...]) -> bool:
    host = host_or_domain.lower().lstrip(".").rstrip(".")
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in suffixes)


def match_builtin_site(url: str) -> BuiltinAuthSite | None:
    """Return the built-in auth site configuration matching `url`, if any."""

    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    if not host:
        return None
    for site in BUILTIN_AUTH_SITES:
        if _host_matches(host, site.host_suffixes):
            return site
    return None


def is_douyin_url(url: str) -> bool:
    site = match_builtin_site(url)
    return site is not None and site.key == "douyin"


def is_bilibili_url(url: str) -> bool:
    site = match_builtin_site(url)
    return site is not None and site.key == "bilibili"


def codec_compatibility_notice(codec_support: object) -> str:
    """Return a user-facing notice when Qt WebEngine cannot decode H.264/AAC."""

    return (
        ""
        if str(codec_support or "").strip().lower() in {"maybe", "probably"}
        else H264_COMPATIBILITY_NOTICE
    )


def _is_douyin_cookie_domain(domain: str) -> bool:
    return _host_matches(domain, DOUYIN_HOST_SUFFIXES)


def _is_supported_cookie_domain(domain: str) -> bool:
    return _host_matches(domain, ALL_BUILTIN_HOST_SUFFIXES)


@dataclass(frozen=True, slots=True)
class BrowserCookie:
    domain: str
    path: str
    name: bytes
    value: bytes
    secure: bool
    http_only: bool
    expires: int

    @property
    def key(self) -> tuple[str, str, bytes]:
        return (self.domain, self.path, self.name)


def _safe_cookie_component(value: bytes) -> bool:
    return bool(value) and not any(character in value for character in (b"\t", b"\r", b"\n"))


def write_netscape_cookie_file(
    cookies: list[BrowserCookie] | tuple[BrowserCookie, ...],
    *,
    temp_dir: Path | None = None,
    host_suffixes: tuple[str, ...] = DOUYIN_HOST_SUFFIXES,
) -> Path | None:
    """Write only usable domain-isolated cookies matching `host_suffixes` to a short-lived jar."""

    now = int(time.time())
    usable = [
        cookie
        for cookie in cookies
        if _host_matches(cookie.domain, host_suffixes)
        and _safe_cookie_component(cookie.name)
        and _safe_cookie_component(cookie.value)
        and (cookie.expires <= 0 or cookie.expires > now)
    ]
    if not usable:
        return None

    target_dir: Path | None = None
    if temp_dir is not None:
        target_dir = temp_dir.expanduser().resolve()
        target_dir.mkdir(parents=True, exist_ok=True)

    descriptor, raw_path = tempfile.mkstemp(
        prefix=COOKIE_TEMP_PREFIX,
        suffix=".txt",
        dir=str(target_dir) if target_dir is not None else None,
    )
    path = Path(raw_path)
    try:
        with os.fdopen(descriptor, "wb") as cookie_file:
            cookie_file.write(
                b"# Netscape HTTP Cookie File\r\n"
                b"# This temporary file contains Douyin cookies only.\r\n\r\n"
            )
            for cookie in sorted(usable, key=lambda item: item.key):
                domain = cookie.domain or ".douyin.com"
                domain_field = f"#HttpOnly_{domain}" if cookie.http_only else domain
                include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
                fields = (
                    domain_field.encode("utf-8"),
                    include_subdomains.encode("ascii"),
                    (cookie.path or "/").encode("utf-8"),
                    ("TRUE" if cookie.secure else "FALSE").encode("ascii"),
                    str(max(0, cookie.expires)).encode("ascii"),
                    cookie.name,
                    cookie.value,
                )
                cookie_file.write(b"\t".join(fields) + b"\r\n")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


if WEBENGINE_AVAILABLE:

    class _AuthWebView(QWebEngineView):
        def createWindow(self, _window_type):  # noqa: N802 - Qt API
            return self


class DouyinSession(QObject):
    cookie_count_changed = Signal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        if not WEBENGINE_AVAILABLE:
            raise RuntimeError(
                "内置验证组件未安装，请重新安装完整依赖，或暂时选择外部浏览器 Cookie。"
            )

        cleanup_stale_cookie_files()
        profile_root = (user_data_root() / "douyin").resolve()
        purge_profile_data_if_requested(profile_root)
        storage_path, cache_path = _profile_data_paths(profile_root)
        storage_path.mkdir(parents=True, exist_ok=True)
        cache_path.mkdir(parents=True, exist_ok=True)
        self._profile_root = profile_root

        self.profile = QWebEngineProfile("DouyinVerification", self)
        self.profile.setPersistentStoragePath(str(storage_path))
        self.profile.setCachePath(str(cache_path))
        self.profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
        )
        self._cookies: dict[tuple[str, str, bytes], BrowserCookie] = {}
        self._temporary_files: set[Path] = set()

        store = self.profile.cookieStore()
        store.cookieAdded.connect(self._cookie_added)
        store.cookieRemoved.connect(self._cookie_removed)
        store.loadAllCookies()

    @property
    def cookie_count(self) -> int:
        return len(self._cookies)

    def site_cookie_count(self, url: str = "") -> int:
        site = match_builtin_site(url) if url else None
        if site is None:
            return len(self._cookies)
        now = int(time.time())
        return sum(
            1
            for cookie in self._cookies.values()
            if _host_matches(cookie.domain, site.host_suffixes)
            and (cookie.expires <= 0 or cookie.expires > now)
        )

    def verified_site_labels(self) -> list[str]:
        now = int(time.time())
        labels: list[str] = []
        for site in BUILTIN_AUTH_SITES:
            if any(
                _host_matches(cookie.domain, site.host_suffixes)
                and (cookie.expires <= 0 or cookie.expires > now)
                for cookie in self._cookies.values()
            ):
                labels.append(site.label.split()[0])
        return labels

    def open_verification(self, parent: QWidget, url: str) -> bool:
        dialog = DouyinAuthDialog(self.profile, url, parent)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return accepted

    def create_cookie_file(self, url: str = "") -> Path | None:
        site = match_builtin_site(url) if url else None
        suffixes = site.host_suffixes if site is not None else DOUYIN_HOST_SUFFIXES
        path = write_netscape_cookie_file(
            tuple(self._cookies.values()),
            temp_dir=temp_cookies_dir(),
            host_suffixes=suffixes,
        )
        if path:
            self._temporary_files.add(path)
        return path

    def remove_cookie_file(self, path: Path | None) -> None:
        if not path:
            return
        path.unlink(missing_ok=True)
        self._temporary_files.discard(path)

    def clear_login_data(self, *, schedule_disk_purge: bool = False) -> Path | None:
        self.profile.cookieStore().deleteAllCookies()
        self.profile.clearHttpCache()
        self.profile.clearAllVisitedLinks()
        self._cookies.clear()
        self.cookie_count_changed.emit(0)
        if schedule_disk_purge:
            return request_profile_data_purge(self._profile_root)
        return None

    def shutdown(self) -> None:
        for path in tuple(self._temporary_files):
            path.unlink(missing_ok=True)
        self._temporary_files.clear()

    def _cookie_added(self, cookie: QNetworkCookie) -> None:
        domain = cookie.domain()
        if not _is_supported_cookie_domain(domain):
            return
        expires = 0
        expiration = cookie.expirationDate()
        if expiration.isValid():
            expires = expiration.toSecsSinceEpoch()
        record = BrowserCookie(
            domain=domain,
            path=cookie.path() or "/",
            name=bytes(cookie.name().data()),
            value=bytes(cookie.value().data()),
            secure=cookie.isSecure(),
            http_only=cookie.isHttpOnly(),
            expires=expires,
        )
        self._cookies[record.key] = record
        self.cookie_count_changed.emit(self.cookie_count)

    def _cookie_removed(self, cookie: QNetworkCookie) -> None:
        key = (cookie.domain(), cookie.path() or "/", bytes(cookie.name().data()))
        if self._cookies.pop(key, None) is not None:
            self.cookie_count_changed.emit(self.cookie_count)


class DouyinAuthDialog(QDialog):
    def __init__(
        self,
        profile,
        url: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if not WEBENGINE_AVAILABLE:
            raise RuntimeError("内置验证组件不可用。")

        self.setWindowTitle("内置网页登录与安全验证")
        self.resize(1080, 760)
        self.setMinimumSize(820, 600)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        header_card = QFrame()
        header_card.setObjectName("dialogCard")
        header_layout = QVBoxLayout(header_card)
        header_layout.setContentsMargins(16, 12, 16, 12)
        header_layout.setSpacing(6)
        header_top = QHBoxLayout()
        heading = QLabel("请在下方完成网站扫码登录或安全验证")
        heading.setObjectName("sectionTitle")
        privacy_badge = QLabel("按站点域名隔离保护")
        privacy_badge.setObjectName("privacyBadge")
        header_top.addWidget(heading)
        header_top.addStretch(1)
        header_top.addWidget(privacy_badge)
        hint = QLabel(
            "支持抖音验证、B站扫码解锁 1080P/4K 高清、小红书、快手与 YouTube 登录；"
            "账号信息仅提交给对应官网，视频无需在此窗口中成功播放。"
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        site_bar = QHBoxLayout()
        site_bar.setSpacing(6)
        site_hint = QLabel("快捷切换站点：")
        site_hint.setObjectName("fieldLabel")
        site_bar.addWidget(site_hint)
        self._site_buttons: list[tuple[QPushButton, str]] = []
        for site in BUILTIN_AUTH_SITES:
            btn = QPushButton(site.label)
            btn.setObjectName("ghostButton")
            site_bar.addWidget(btn)
            self._site_buttons.append((btn, site.home_url))
        site_bar.addStretch(1)
        header_layout.addLayout(header_top)
        header_layout.addWidget(hint)
        header_layout.addLayout(site_bar)
        root.addWidget(header_card)

        self.compatibility_notice = QLabel()
        self.compatibility_notice.setObjectName("compatibilityNotice")
        self.compatibility_notice.setWordWrap(True)
        self.compatibility_notice.hide()
        root.addWidget(self.compatibility_notice)

        toolbar_frame = QFrame()
        toolbar_frame.setObjectName("browserToolbar")
        toolbar = QHBoxLayout(toolbar_frame)
        toolbar.setContentsMargins(10, 7, 10, 7)
        toolbar.setSpacing(8)
        self.back_button = QPushButton("‹ 后退")
        self.back_button.setObjectName("secondaryButton")
        self.reload_button = QPushButton("↻ 刷新")
        self.reload_button.setObjectName("secondaryButton")
        address_pill = QFrame()
        address_pill.setObjectName("addressPill")
        address_layout = QHBoxLayout(address_pill)
        address_layout.setContentsMargins(12, 5, 12, 5)
        address_layout.setSpacing(6)
        self.address_label = QLabel()
        self.address_label.setObjectName("muted")
        self.address_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        address_layout.addWidget(self.address_label, 1)
        toolbar.addWidget(self.back_button)
        toolbar.addWidget(self.reload_button)
        toolbar.addWidget(address_pill, 1)
        root.addWidget(toolbar_frame)

        self.web_view = _AuthWebView(self)
        page = QWebEnginePage(profile, self.web_view)
        self.web_view.setPage(page)
        root.addWidget(self.web_view, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.load_state = QLabel("正在打开抖音页面……")
        self.load_state.setObjectName("muted")
        cancel_button = QPushButton("取消")
        cancel_button.setObjectName("secondaryButton")
        done_button = QPushButton("已完成网页操作，返回并校验")
        done_button.setObjectName("primaryButton")
        footer.addWidget(self.load_state, 1)
        footer.addWidget(cancel_button)
        footer.addWidget(done_button)
        root.addLayout(footer)

        self.back_button.clicked.connect(self.web_view.back)
        self.reload_button.clicked.connect(self.web_view.reload)
        cancel_button.clicked.connect(self.reject)
        done_button.clicked.connect(self.accept)
        for site_btn, home_url in self._site_buttons:
            site_btn.clicked.connect(
                lambda _checked=False, target_url=home_url: self.web_view.setUrl(
                    QUrl(target_url)
                )
            )
        self.web_view.urlChanged.connect(
            lambda current: self.address_label.setText(current.toDisplayString())
        )
        self.web_view.loadFinished.connect(self._load_finished)

        matched_site = match_builtin_site(url)
        if matched_site is not None:
            target = (
                matched_site.home_url
                if matched_site.key == "bilibili"
                else url
            )
        else:
            target = "https://www.douyin.com/"
        self.web_view.setUrl(QUrl(target))

    def _load_finished(self, succeeded: bool) -> None:
        if succeeded:
            self.load_state.setText(
                "页面已打开；完成登录或安全验证后即可返回，不要求视频能够播放"
            )
            self.web_view.page().runJavaScript(
                "document.createElement('video').canPlayType("
                f"{H264_CODEC_QUERY!r})",
                self._codec_support_checked,
            )
        else:
            self.load_state.setText("页面加载失败，请检查网络后点击“刷新”")

    def _codec_support_checked(self, codec_support: object) -> None:
        notice = codec_compatibility_notice(codec_support)
        self.compatibility_notice.setText(notice)
        self.compatibility_notice.setVisible(bool(notice))
