from __future__ import annotations

import contextlib
from collections.abc import Callable
from threading import Event, Lock, Thread
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage, QPixmap

from .models import validate_proxy_url, validate_web_url
from .network import TransferCancelledError, fetch_url_bytes

MAX_THUMBNAIL_BYTES = 5 * 1024 * 1024
THUMBNAIL_TIMEOUT = 10.0
USER_AGENT = "VideoDownloader/1.1"

ThumbnailFetchFunc = Callable[[str, int, str | None, Event | None], bytes]


def _default_thumbnail_fetch(
    url: str,
    limit: int,
    proxy: str | None,
    cancel_event: Event | None,
) -> bytes:
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("封面地址只支持 HTTP 或 HTTPS 协议。")
    return fetch_url_bytes(
        url,
        limit,
        headers={
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            "User-Agent": USER_AGENT,
        },
        proxy=proxy,
        timeout=THUMBNAIL_TIMEOUT,
        require_https=False,
        cancel_event=cancel_event,
        chunk_size=64 * 1024,
    )


def fetch_thumbnail_image(
    url: str,
    *,
    proxy: str | None = None,
    max_bytes: int = MAX_THUMBNAIL_BYTES,
    cancel_event: Event | None = None,
    fetch: ThumbnailFetchFunc | None = None,
) -> QImage:
    """Download and decode a thumbnail image safely within `max_bytes`."""

    clean_url = validate_web_url(url)
    validated_proxy = validate_proxy_url(proxy)
    if max_bytes <= 0:
        raise ValueError("封面大小限制必须大于 0。")
    if cancel_event and cancel_event.is_set():
        raise TransferCancelledError("已取消封面加载。")

    fetch_fn = fetch or _default_thumbnail_fetch
    payload = fetch_fn(clean_url, max_bytes, validated_proxy, cancel_event)
    if len(payload) > max_bytes:
        raise ValueError("封面图片大小超过安全限制。")
    image = QImage.fromData(payload)
    if image.isNull():
        raise ValueError("无法解码封面图片数据。")
    return image


class ThumbnailLoader(QObject):
    """Asynchronous thumbnail loader with proxy support, byte limit, and cancellation."""

    loaded = Signal(str, QPixmap)
    failed = Signal(str, str)

    _image_ready = Signal(int, str, QImage)
    _image_failed = Signal(int, str, str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        max_bytes: int = MAX_THUMBNAIL_BYTES,
        fetch: ThumbnailFetchFunc | None = None,
    ) -> None:
        super().__init__(parent)
        self._max_bytes = max_bytes
        self._fetch = fetch
        self._lock = Lock()
        self._request_id = 0
        self._cancel_event: Event | None = None
        self._running = False

        self._image_ready.connect(self._deliver_pixmap)
        self._image_failed.connect(self._deliver_failure)

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    def cancel(self) -> None:
        with self._lock:
            self._request_id += 1
            if self._cancel_event is not None:
                self._cancel_event.set()
                self._cancel_event = None
            self._running = False

    def load(self, url: str | None, *, proxy: str | None = None) -> int:
        cleaned = (url or "").strip()
        with self._lock:
            self._request_id += 1
            request_id = self._request_id
            if self._cancel_event is not None:
                self._cancel_event.set()
            if not cleaned:
                self._cancel_event = None
                self._running = False
                return 0
            cancel_event = Event()
            self._cancel_event = cancel_event
            self._running = True

        Thread(
            target=self._run,
            args=(request_id, cleaned, proxy, cancel_event),
            daemon=True,
        ).start()
        return request_id

    def _run(
        self,
        request_id: int,
        url: str,
        proxy: str | None,
        cancel_event: Event,
    ) -> None:
        try:
            image = fetch_thumbnail_image(
                url,
                proxy=proxy,
                max_bytes=self._max_bytes,
                cancel_event=cancel_event,
                fetch=self._fetch,
            )
        except TransferCancelledError:
            return
        except Exception as exc:
            with contextlib.suppress(RuntimeError):
                self._image_failed.emit(request_id, url, str(exc))
            return
        finally:
            with self._lock:
                if self._cancel_event is cancel_event:
                    self._cancel_event = None
                    self._running = False

        if cancel_event.is_set():
            return
        with contextlib.suppress(RuntimeError):
            self._image_ready.emit(request_id, url, image)

    def _deliver_pixmap(self, request_id: int, url: str, image: QImage) -> None:
        with self._lock:
            if request_id != self._request_id:
                return
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            self.failed.emit(url, "无法生成封面预览。")
            return
        self.loaded.emit(url, pixmap)

    def _deliver_failure(self, request_id: int, url: str, message: str) -> None:
        with self._lock:
            if request_id != self._request_id:
                return
        self.failed.emit(url, message)
