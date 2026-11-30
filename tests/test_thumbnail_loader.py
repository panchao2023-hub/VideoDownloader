from __future__ import annotations

import os
import time
from threading import Event

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from tests.conftest import ensure_qapp
from video_downloader.models import OptionValidationError
from video_downloader.thumbnail_loader import ThumbnailLoader, fetch_thumbnail_image


def make_png_bytes(width: int = 32, height: int = 18) -> bytes:
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(QColor(40, 120, 220))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")  # type: ignore[call-overload]
    return bytes(buffer.data().data())


def wait_until(app: QApplication, predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    app.processEvents()


def test_fetch_thumbnail_image_forwards_proxy_and_enforces_limits() -> None:
    ensure_qapp()
    png = make_png_bytes()
    recorded: list[tuple[str, int, str | None]] = []

    def fake_fetch(
        url: str,
        limit: int,
        proxy: str | None,
        _cancel: Event | None,
    ) -> bytes:
        recorded.append((url, limit, proxy))
        return png

    image = fetch_thumbnail_image(
        "https://example.com/thumb.png",
        proxy="socks5h://127.0.0.1:1080/",
        max_bytes=4096,
        fetch=fake_fetch,
    )
    assert not image.isNull()
    assert image.width() == 32
    assert recorded == [
        ("https://example.com/thumb.png", 4096, "socks5h://127.0.0.1:1080")
    ]

    with pytest.raises(OptionValidationError):
        fetch_thumbnail_image("file:///C:/secret.png", fetch=fake_fetch)

    with pytest.raises(ValueError, match="超过安全限制"):
        fetch_thumbnail_image(
            "https://example.com/huge.png",
            max_bytes=10,
            fetch=fake_fetch,
        )

    with pytest.raises(ValueError, match="无法解码"):
        fetch_thumbnail_image(
            "https://example.com/corrupt.png",
            fetch=lambda _u, _l, _p, _c: b"not-an-image",
        )


def test_thumbnail_loader_delivers_pixmap_and_ignores_superseded_requests() -> None:
    app = ensure_qapp()
    png_small = make_png_bytes(16, 16)
    png_large = make_png_bytes(64, 36)
    first_started = Event()
    release_first = Event()

    def staged_fetch(
        url: str,
        _limit: int,
        _proxy: str | None,
        _cancel: Event | None,
    ) -> bytes:
        if "slow" in url:
            first_started.set()
            release_first.wait(timeout=1.5)
            return png_small
        return png_large

    loader = ThumbnailLoader(fetch=staged_fetch)
    loaded: list[tuple[str, int, int]] = []
    failures: list[tuple[str, str]] = []
    loader.loaded.connect(
        lambda url, pixmap: loaded.append((url, pixmap.width(), pixmap.height()))
    )
    loader.failed.connect(lambda url, msg: failures.append((url, msg)))

    loader.load("https://example.com/slow.png")
    assert first_started.wait(timeout=1.0)

    # Supersede with a newer thumbnail request before the slow one finishes
    loader.load("https://example.com/fast.png", proxy="http://127.0.0.1:7890")
    release_first.set()

    wait_until(app, lambda: len(loaded) == 1 and not loader.running)
    time.sleep(0.05)
    app.processEvents()

    assert loaded == [("https://example.com/fast.png", 64, 36)]
    assert failures == []
