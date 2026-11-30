from __future__ import annotations

import io
from email.message import Message
from threading import Event
from typing import Any
from urllib.request import ProxyHandler

import pytest

from video_downloader import network
from video_downloader.network import (
    TransferCancelledError,
    build_url_opener,
    check_proxy_connectivity,
    fetch_url_bytes,
)


class _FakeHTTPResponse:
    def __init__(
        self,
        chunks: list[bytes],
        *,
        url: str = "https://example.com/asset.bin",
        content_length: int | None = None,
    ) -> None:
        self._stream = io.BytesIO(b"".join(chunks))
        self._url = url
        self.headers = Message()
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)

    def geturl(self) -> str:
        return self._url

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class _FakeOpener:
    def __init__(self, response: _FakeHTTPResponse) -> None:
        self.response = response

    def open(self, _request: object, timeout: float = 25.0) -> _FakeHTTPResponse:
        _ = timeout
        return self.response


def test_build_url_opener_respects_direct_and_explicit_http_proxy() -> None:
    direct_opener: Any = build_url_opener("direct")
    proxy_handlers: list[Any] = [
        h for h in direct_opener.handlers if isinstance(h, ProxyHandler)
    ]
    assert proxy_handlers == []

    http_opener: Any = build_url_opener("http://127.0.0.1:7890/")
    http_handlers: list[Any] = [
        h for h in http_opener.handlers if isinstance(h, ProxyHandler)
    ]
    assert http_handlers and http_handlers[0].proxies == {
        "http": "http://127.0.0.1:7890",
        "https": "http://127.0.0.1:7890",
    }


def test_fetch_url_bytes_tracks_progress_and_enforces_https_and_size_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = b"abcdef" * 10
    fake_resp = _FakeHTTPResponse([payload], content_length=len(payload))
    monkeypatch.setattr(network, "build_url_opener", lambda _proxy=None: _FakeOpener(fake_resp))

    progress_events: list[tuple[int, int]] = []
    data = fetch_url_bytes(
        "https://example.com/asset.bin",
        limit=1024,
        progress=lambda done, total: progress_events.append((done, total)),
        chunk_size=16,
    )
    assert data == payload
    assert progress_events[-1] == (len(payload), len(payload))

    redirect_resp = _FakeHTTPResponse([b"ok"], url="http://insecure.example.com/asset.bin")
    monkeypatch.setattr(
        network,
        "build_url_opener",
        lambda _proxy=None: _FakeOpener(redirect_resp),
    )
    with pytest.raises(ValueError, match="非 HTTPS"):
        fetch_url_bytes("https://example.com/asset.bin", limit=1024, require_https=True)

    oversized_resp = _FakeHTTPResponse([b"x" * 50], content_length=None)
    monkeypatch.setattr(
        network,
        "build_url_opener",
        lambda _proxy=None: _FakeOpener(oversized_resp),
    )
    with pytest.raises(ValueError, match="超过安全限制"):
        fetch_url_bytes("https://example.com/asset.bin", limit=20, chunk_size=8)


def test_fetch_url_bytes_honors_mid_stream_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cancel_event = Event()
    fake_resp = _FakeHTTPResponse([b"chunk1", b"chunk2", b"chunk3"])
    monkeypatch.setattr(network, "build_url_opener", lambda _proxy=None: _FakeOpener(fake_resp))

    def cancel_after_first_chunk(downloaded: int, _total: int) -> None:
        if downloaded >= 6:
            cancel_event.set()

    with pytest.raises(TransferCancelledError):
        fetch_url_bytes(
            "https://example.com/asset.bin",
            limit=1024,
            cancel_event=cancel_event,
            progress=cancel_after_first_chunk,
            chunk_size=6,
        )


def test_check_proxy_connectivity_reports_success_and_validation_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ok_bad, msg_bad = check_proxy_connectivity("ftp://bad-proxy")
    assert ok_bad is False
    assert "代理地址" in msg_bad

    fake_resp = _FakeHTTPResponse([b""], url="https://www.youtube.com/generate_204")
    monkeypatch.setattr(
        network,
        "build_url_opener",
        lambda _proxy=None: _FakeOpener(fake_resp),
    )
    ok_good, msg_good = check_proxy_connectivity("http://127.0.0.1:7890")
    assert ok_good is True
    assert "测试成功" in msg_good
