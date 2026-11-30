from __future__ import annotations

import time
from collections.abc import Callable
from threading import Event
from typing import Any
from urllib.request import OpenerDirector, ProxyHandler, Request, build_opener

from .models import OptionValidationError, validate_proxy_url


class TransferCancelledError(RuntimeError):
    """用户取消了网络传输。"""


def build_url_opener(proxy: str | None = None) -> OpenerDirector:
    """Create a urllib opener honoring None (system), 'direct', or HTTP(S) proxy."""

    validated = validate_proxy_url(proxy)
    if validated is None:
        return build_opener()
    if validated == "direct":
        return build_opener(ProxyHandler({}))
    if validated.lower().startswith(("socks5://", "socks5h://")):
        raise ValueError(
            "urllib 不直接支持 SOCKS5 代理；请通过支持 SOCKS5 的传输函数发起请求。"
        )
    return build_opener(ProxyHandler({"http": validated, "https": validated}))


def is_socks_proxy(proxy: str | None) -> bool:
    return bool(proxy and proxy.strip().lower().startswith(("socks5://", "socks5h://")))


def fetch_url_bytes(
    url: str,
    limit: int,
    *,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
    timeout: float = 25.0,
    require_https: bool = True,
    cancel_event: Event | None = None,
    progress: Callable[[int, int], None] | None = None,
    chunk_size: int = 256 * 1024,
) -> bytes:
    """Fetch up to `limit` bytes safely with optional proxy, cancellation, and progress."""

    if cancel_event and cancel_event.is_set():
        raise TransferCancelledError("已取消下载。")

    validated_proxy = validate_proxy_url(proxy)
    req_headers = dict(headers or {})

    if validated_proxy is not None and is_socks_proxy(validated_proxy):
        try:
            from curl_cffi import requests as curl_requests
        except ImportError as exc:
            raise ValueError(
                "当前环境缺少 curl_cffi，无法通过 SOCKS5 代理请求更新；请改用 HTTP 代理。"
            ) from exc

        proxies: Any = {"http": validated_proxy, "https": validated_proxy}
        with curl_requests.Session(proxies=proxies) as session:
            response = session.get(
                url,
                headers=req_headers,
                timeout=timeout,
                stream=True,
                allow_redirects=True,
            )
            response.raise_for_status()
            final_url = str(getattr(response, "url", url) or url)
            if require_https and not final_url.lower().startswith("https://"):
                raise ValueError("网络请求被重定向到了非 HTTPS 地址。")
            total = int(response.headers.get("Content-Length") or 0)
            if total > limit:
                raise ValueError("响应数据大小超过安全限制。")
            chunks = bytearray()
            for chunk in response.iter_content(chunk_size=chunk_size):
                if cancel_event and cancel_event.is_set():
                    raise TransferCancelledError("已取消下载。")
                if not chunk:
                    continue
                chunks.extend(chunk)
                if len(chunks) > limit:
                    raise ValueError("响应数据大小超过安全限制。")
                if progress:
                    progress(len(chunks), total)
            return bytes(chunks)

    opener = build_url_opener(validated_proxy)
    request = Request(url, headers=req_headers)
    with opener.open(request, timeout=timeout) as response:
        final_url = str(response.geturl() or url)
        if require_https and not final_url.lower().startswith("https://"):
            raise ValueError("网络请求被重定向到了非 HTTPS 地址。")
        total = int(response.headers.get("Content-Length") or 0)
        if total > limit:
            raise ValueError("响应数据大小超过安全限制。")
        chunks = bytearray()
        while True:
            if cancel_event and cancel_event.is_set():
                raise TransferCancelledError("已取消下载。")
            block = response.read(min(chunk_size, limit + 1 - len(chunks)))
            if not block:
                break
            chunks.extend(block)
            if len(chunks) > limit:
                raise ValueError("响应数据大小超过安全限制。")
            if progress:
                progress(len(chunks), total)
    return bytes(chunks)


def check_proxy_connectivity(
    proxy: str | None,
    *,
    test_url: str = "https://www.youtube.com/generate_204",
    timeout: float = 6.0,
) -> tuple[bool, str]:
    """Verify whether `proxy` (or system/direct mode) can reach `test_url` over HTTPS."""

    try:
        validated = validate_proxy_url(proxy)
    except OptionValidationError as exc:
        return False, str(exc)

    started = time.monotonic()
    try:
        fetch_url_bytes(
            test_url,
            limit=65536,
            headers={"User-Agent": "VideoDownloader/1.1"},
            proxy=validated,
            timeout=timeout,
            require_https=True,
        )
    except Exception as exc:
        return False, f"连接失败：{exc}"
    elapsed_ms = max(1, round((time.monotonic() - started) * 1000))
    mode_label = (
        "直连模式"
        if validated == "direct"
        else ("代理连接" if validated else "系统网络")
    )
    return True, f"{mode_label}测试成功（延迟约 {elapsed_ms} ms）"
