from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

ALLOWED_MEDIA_KINDS = {"video", "audio"}
ALLOWED_VIDEO_CONTAINERS = {"auto", "mp4", "mkv", "webm"}
ALLOWED_AUDIO_FORMATS = {"mp3", "m4a", "opus"}
ALLOWED_SUBTITLE_MODES = {"none", "manual", "manual_auto"}
ALLOWED_COOKIE_BROWSERS = {None, "chrome", "edge", "firefox"}
ALLOWED_FILENAME_RULES = {"title_id", "title", "uploader_title"}
ALLOWED_RATE_LIMITS_MBPS = {None, 1, 2, 5, 10, 20}
ALLOWED_PROXY_SCHEMES = {"http", "https", "socks5", "socks5h"}
_PLAYLIST_ITEMS_PATTERN = re.compile(r"^\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*$")


class OptionValidationError(ValueError):
    """界面选项无效。"""


def validate_playlist_items(items: str | None) -> str | None:
    """Validate optional yt-dlp --playlist-items specification such as '1,3,5-8'."""

    if items is None:
        return None
    cleaned = items.strip().replace(" ", "")
    if not cleaned:
        return None
    if len(cleaned) > 2048 or not _PLAYLIST_ITEMS_PATTERN.fullmatch(cleaned):
        raise OptionValidationError("选集范围格式无效。")
    for token in cleaned.split(","):
        if "-" in token:
            start_str, end_str = token.split("-", 1)
            start, end = int(start_str), int(end_str)
            if not (1 <= start <= 9999 and 1 <= end <= 9999 and start <= end):
                raise OptionValidationError("选集序号必须在 1 到 9999 之间，且起始不能大于结束。")
        else:
            index = int(token)
            if not (1 <= index <= 9999):
                raise OptionValidationError("选集序号必须在 1 到 9999 之间。")
    return cleaned


def validate_web_url(url: str) -> str:
    cleaned = url.strip()
    if not cleaned:
        raise OptionValidationError("请输入视频页面地址。")
    if len(cleaned) > 8192:
        raise OptionValidationError("视频地址过长。")
    if any(ord(character) < 32 or ord(character) == 127 for character in cleaned):
        raise OptionValidationError("视频地址不能包含控制字符。")

    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        raise OptionValidationError("只支持 http:// 或 https:// 开头的网页地址。")
    if parsed.username is not None or parsed.password is not None:
        raise OptionValidationError("视频地址不能包含用户名或密码。")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise OptionValidationError("视频地址中的端口无效。") from exc
    return cleaned


def validate_proxy_url(proxy: str | None) -> str | None:
    """Validate optional proxy setting ('direct' or http/https/socks5/socks5h URL)."""

    if proxy is None:
        return None
    cleaned = proxy.strip()
    if not cleaned:
        return None
    if cleaned.lower() == "direct":
        return "direct"
    if len(cleaned) > 1024:
        raise OptionValidationError("代理地址过长。")
    if any(ord(character) <= 32 or ord(character) == 127 for character in cleaned):
        raise OptionValidationError("代理地址不能包含空格或控制字符。")

    parsed = urlsplit(cleaned)
    if (
        parsed.scheme.lower() not in ALLOWED_PROXY_SCHEMES
        or not parsed.netloc
        or not parsed.hostname
    ):
        raise OptionValidationError(
            "代理地址只支持 http://、https://、socks5:// 或 socks5h:// 开头（或填写 direct 直连）。"
        )
    if parsed.username is not None or parsed.password is not None:
        raise OptionValidationError("代理地址不能包含用户名或密码。")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise OptionValidationError("代理地址不应包含路径或查询参数。")
    try:
        port = parsed.port
    except ValueError as exc:
        raise OptionValidationError("代理地址中的端口无效。") from exc
    if port is not None and not (1 <= port <= 65535):
        raise OptionValidationError("代理地址中的端口无效。")
    return cleaned.rstrip("/")


@dataclass(frozen=True, slots=True)
class AnalysisRequest:
    url: str
    cookie_browser: str | None = None
    cookie_file: Path | None = None
    playlist: bool = False
    proxy: str | None = None

    def validated(self) -> AnalysisRequest:
        if self.cookie_browser not in ALLOWED_COOKIE_BROWSERS:
            raise OptionValidationError("不支持所选的浏览器 Cookie 来源。")
        cookie_file = self.cookie_file.expanduser().resolve() if self.cookie_file else None
        if self.cookie_browser and cookie_file:
            raise OptionValidationError("浏览器 Cookie 和 Cookie 文件不能同时使用。")
        if cookie_file and not cookie_file.is_file():
            raise OptionValidationError("Cookie 文件不存在，请重新选择或完成网页验证。")
        return AnalysisRequest(
            url=validate_web_url(self.url),
            cookie_browser=self.cookie_browser,
            cookie_file=cookie_file,
            playlist=self.playlist,
            proxy=validate_proxy_url(self.proxy),
        )


@dataclass(frozen=True, slots=True)
class DownloadOptions:
    url: str
    output_dir: Path
    media_kind: str = "video"
    quality_height: int | None = None
    output_format: str = "mp4"
    subtitle_mode: str = "none"
    subtitle_languages: str = "zh-Hans,zh-Hant,en"
    cookie_browser: str | None = None
    cookie_file: Path | None = None
    playlist: bool = False
    concurrent_fragments: int = 4
    filename_rule: str = "title_id"
    embed_thumbnail: bool = False
    embed_metadata: bool = False
    rate_limit_mbps: int | None = None
    prevent_duplicates: bool = True
    playlist_start: int = 1
    playlist_end: int | None = None
    playlist_items: str | None = None
    prefer_compatible_codec: bool = True
    archive_file: Path | None = None
    proxy: str | None = None

    @property
    def requires_ffmpeg(self) -> bool:
        if self.media_kind == "audio":
            return True
        if self.output_format != "auto":
            return True
        if self.embed_thumbnail or self.embed_metadata:
            return True
        return self.subtitle_mode != "none"

    def validated(self) -> DownloadOptions:
        url = validate_web_url(self.url)
        output_dir = self.output_dir.expanduser().resolve()
        proxy = validate_proxy_url(self.proxy)

        if self.media_kind not in ALLOWED_MEDIA_KINDS:
            raise OptionValidationError("下载类型无效。")
        if self.quality_height is not None and self.quality_height not in {
            144,
            240,
            360,
            480,
            720,
            1080,
            1440,
            2160,
            4320,
        }:
            raise OptionValidationError("清晰度选项无效。")
        if self.media_kind == "video" and self.output_format not in ALLOWED_VIDEO_CONTAINERS:
            raise OptionValidationError("视频输出格式无效。")
        if self.media_kind == "audio" and self.output_format not in ALLOWED_AUDIO_FORMATS:
            raise OptionValidationError("音频输出格式无效。")
        if self.subtitle_mode not in ALLOWED_SUBTITLE_MODES:
            raise OptionValidationError("字幕选项无效。")
        if self.cookie_browser not in ALLOWED_COOKIE_BROWSERS:
            raise OptionValidationError("不支持所选的浏览器 Cookie 来源。")
        cookie_file = self.cookie_file.expanduser().resolve() if self.cookie_file else None
        if self.cookie_browser and cookie_file:
            raise OptionValidationError("浏览器 Cookie 和 Cookie 文件不能同时使用。")
        if cookie_file and not cookie_file.is_file():
            raise OptionValidationError("Cookie 文件不存在，请重新选择或完成网页验证。")
        if not 1 <= self.concurrent_fragments <= 8:
            raise OptionValidationError("分片并发数必须在 1 到 8 之间。")
        if self.filename_rule not in ALLOWED_FILENAME_RULES:
            raise OptionValidationError("文件名规则无效。")
        if self.rate_limit_mbps not in ALLOWED_RATE_LIMITS_MBPS:
            raise OptionValidationError("下载限速选项无效。")
        if not 1 <= self.playlist_start <= 9999:
            raise OptionValidationError("播放列表起始序号必须在 1 到 9999 之间。")
        if self.playlist_end is not None:
            if not 1 <= self.playlist_end <= 9999:
                raise OptionValidationError("播放列表结束序号必须在 1 到 9999 之间。")
            if self.playlist_end < self.playlist_start:
                raise OptionValidationError("播放列表结束序号不能小于起始序号。")
        playlist_items = validate_playlist_items(self.playlist_items)
        archive_file = self.archive_file.expanduser().resolve() if self.archive_file else None
        if not self.subtitle_languages.strip():
            raise OptionValidationError("字幕语言不能为空。")

        return DownloadOptions(
            url=url,
            output_dir=output_dir,
            media_kind=self.media_kind,
            quality_height=self.quality_height,
            output_format=self.output_format,
            subtitle_mode=self.subtitle_mode,
            subtitle_languages=self.subtitle_languages.strip(),
            cookie_browser=self.cookie_browser,
            cookie_file=cookie_file,
            playlist=self.playlist,
            concurrent_fragments=self.concurrent_fragments,
            filename_rule=self.filename_rule,
            embed_thumbnail=self.embed_thumbnail,
            embed_metadata=self.embed_metadata,
            rate_limit_mbps=self.rate_limit_mbps,
            prevent_duplicates=self.prevent_duplicates,
            playlist_start=self.playlist_start,
            playlist_end=self.playlist_end,
            playlist_items=playlist_items,
            prefer_compatible_codec=bool(self.prefer_compatible_codec),
            archive_file=archive_file,
            proxy=proxy,
        )


@dataclass(frozen=True, slots=True)
class PlaylistEntry:
    index: int
    title: str
    duration: float | None = None


@dataclass(frozen=True, slots=True)
class MediaInfo:
    title: str
    uploader: str
    duration: float | None
    webpage_url: str
    thumbnail_url: str | None
    available_heights: tuple[int, ...]
    extractor: str
    is_playlist: bool = False
    playlist_count: int | None = None
    max_fps: int | None = None
    video_codec: str | None = None
    filesize_approx: int | None = None
    height_sizes: tuple[tuple[int, int], ...] = ()
    playlist_title: str = ""
    playlist_entries: tuple[PlaylistEntry, ...] = ()
