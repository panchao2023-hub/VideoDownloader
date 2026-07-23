from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import tempfile
import time
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .app_paths import user_data_root

try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # pragma: no cover - exercised only in incomplete installations
    QWebEnginePage = None  # type: ignore[assignment]
    QWebEngineProfile = None  # type: ignore[assignment]
    QWebEngineView = None  # type: ignore[assignment]


WEBENGINE_AVAILABLE = QWebEngineProfile is not None and QWebEngineView is not None
DOUYIN_HOST_SUFFIXES = ("douyin.com", "iesdouyin.com")
PROFILE_PURGE_MARKER = ".clear-on-next-start"
H264_CODEC_QUERY = 'video/mp4; codecs="avc1.42E01E, mp4a.40.2"'
H264_COMPATIBILITY_NOTICE = (
    "内置验证页可能无法播放部分 H.264 视频，但这不影响 Cookie 验证和下载。"
    "完成抖音要求的登录或安全验证后即可返回下载器。"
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


def is_douyin_url(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in DOUYIN_HOST_SUFFIXES)


def codec_compatibility_notice(codec_support: object) -> str:
    """Return a user-facing notice when Qt WebEngine cannot decode H.264/AAC."""

    return (
        ""
        if str(codec_support or "").strip().lower() in {"maybe", "probably"}
        else H264_COMPATIBILITY_NOTICE
    )


def _is_douyin_cookie_domain(domain: str) -> bool:
    host = domain.lower().lstrip(".").rstrip(".")
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in DOUYIN_HOST_SUFFIXES)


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
) -> Path | None:
    """Write only usable Douyin cookies to a short-lived yt-dlp cookie jar."""

    now = int(time.time())
    usable = [
        cookie
        for cookie in cookies
        if _is_douyin_cookie_domain(cookie.domain)
        and _safe_cookie_component(cookie.name)
        and _safe_cookie_component(cookie.value)
        and (cookie.expires <= 0 or cookie.expires > now)
    ]
    if not usable:
        return None

    descriptor, raw_path = tempfile.mkstemp(
        prefix="video-downloader-douyin-",
        suffix=".txt",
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

    def open_verification(self, parent: QWidget, url: str) -> bool:
        dialog = DouyinAuthDialog(self.profile, url, parent)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return accepted

    def create_cookie_file(self) -> Path | None:
        path = write_netscape_cookie_file(tuple(self._cookies.values()))
        if path:
            self._temporary_files.add(path)
        return path

    def remove_cookie_file(self, path: Path | None) -> None:
        if not path:
            return
        path.unlink(missing_ok=True)
        self._temporary_files.discard(path)

    def clear_login_data(self) -> Path:
        self.profile.cookieStore().deleteAllCookies()
        self.profile.clearHttpCache()
        self.profile.clearAllVisitedLinks()
        self._cookies.clear()
        self.cookie_count_changed.emit(0)
        return request_profile_data_purge(self._profile_root)

    def shutdown(self) -> None:
        for path in tuple(self._temporary_files):
            path.unlink(missing_ok=True)
        self._temporary_files.clear()

    def _cookie_added(self, cookie: QNetworkCookie) -> None:
        domain = cookie.domain()
        if not _is_douyin_cookie_domain(domain):
            return
        expires = 0
        expiration = cookie.expirationDate()
        if expiration.isValid():
            expires = expiration.toSecsSinceEpoch()
        record = BrowserCookie(
            domain=domain,
            path=cookie.path() or "/",
            name=bytes(cookie.name()),
            value=bytes(cookie.value()),
            secure=cookie.isSecure(),
            http_only=cookie.isHttpOnly(),
            expires=expires,
        )
        self._cookies[record.key] = record
        self.cookie_count_changed.emit(self.cookie_count)

    def _cookie_removed(self, cookie: QNetworkCookie) -> None:
        key = (cookie.domain(), cookie.path() or "/", bytes(cookie.name()))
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

        self.setWindowTitle("抖音网页验证")
        self.resize(1080, 760)
        self.setMinimumSize(820, 600)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        heading = QLabel("请在下方完成抖音要求的登录或安全验证")
        heading.setObjectName("sectionTitle")
        hint = QLabel(
            "账号密码只会提交给抖音网页。本软件仅保存抖音域名的会话 Cookie，"
            "不会读取 Chrome、Edge 或 Firefox。视频无需在此窗口中成功播放。"
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        root.addWidget(heading)
        root.addWidget(hint)

        self.compatibility_notice = QLabel()
        self.compatibility_notice.setObjectName("compatibilityNotice")
        self.compatibility_notice.setWordWrap(True)
        self.compatibility_notice.hide()
        root.addWidget(self.compatibility_notice)

        toolbar = QHBoxLayout()
        self.back_button = QPushButton("返回")
        self.reload_button = QPushButton("刷新")
        self.address_label = QLabel()
        self.address_label.setObjectName("muted")
        self.address_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        toolbar.addWidget(self.back_button)
        toolbar.addWidget(self.reload_button)
        toolbar.addWidget(self.address_label, 1)
        root.addLayout(toolbar)

        self.web_view = _AuthWebView(self)
        page = QWebEnginePage(profile, self.web_view)
        self.web_view.setPage(page)
        root.addWidget(self.web_view, 1)

        footer = QHBoxLayout()
        self.load_state = QLabel("正在打开抖音页面……")
        self.load_state.setObjectName("muted")
        cancel_button = QPushButton("取消")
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
        self.web_view.urlChanged.connect(
            lambda current: self.address_label.setText(current.toDisplayString())
        )
        self.web_view.loadFinished.connect(self._load_finished)

        target = url if is_douyin_url(url) else "https://www.douyin.com/"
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
