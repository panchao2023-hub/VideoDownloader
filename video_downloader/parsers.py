from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Mapping

from .models import MediaInfo
from .options import FILE_PREFIX, POSTPROCESS_PREFIX, PROGRESS_PREFIX


@dataclass(frozen=True, slots=True)
class ProgressUpdate:
    status: str
    downloaded_bytes: int | None
    total_bytes: int | None
    speed: float | None
    eta: float | None
    elapsed: float | None
    fragment_index: int | None
    fragment_count: int | None

    @property
    def percent(self) -> float | None:
        if not self.total_bytes or self.downloaded_bytes is None:
            return None
        return max(0.0, min(100.0, self.downloaded_bytes * 100 / self.total_bytes))


@dataclass(frozen=True, slots=True)
class ParsedLine:
    kind: str
    value: ProgressUpdate | str | Mapping[str, Any] | None


def _nullable_number(value: Any, cast: type[int] | type[float]) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return cast(value)
    except (TypeError, ValueError, OverflowError):
        return None


def parse_structured_line(line: str) -> ParsedLine:
    text = line.strip()
    if text.startswith(PROGRESS_PREFIX):
        raw = json.loads(text[len(PROGRESS_PREFIX) :])
        total = raw.get("total_bytes") or raw.get("total_bytes_estimate")
        return ParsedLine(
            "progress",
            ProgressUpdate(
                status=str(raw.get("status") or "downloading"),
                downloaded_bytes=_nullable_number(raw.get("downloaded_bytes"), int),
                total_bytes=_nullable_number(total, int),
                speed=_nullable_number(raw.get("speed"), float),
                eta=_nullable_number(raw.get("eta"), float),
                elapsed=_nullable_number(raw.get("elapsed"), float),
                fragment_index=_nullable_number(raw.get("fragment_index"), int),
                fragment_count=_nullable_number(raw.get("fragment_count"), int),
            ),
        )
    if text.startswith(FILE_PREFIX):
        return ParsedLine("file", str(json.loads(text[len(FILE_PREFIX) :])))
    if text.startswith(POSTPROCESS_PREFIX):
        raw = json.loads(text[len(POSTPROCESS_PREFIX) :])
        return ParsedLine("postprocess", raw if isinstance(raw, Mapping) else {})
    return ParsedLine("log", text)


def parse_media_info(output: str) -> MediaInfo:
    text = output.strip().lstrip("\ufeff")
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        raw = None
        for line in reversed(text.splitlines()):
            try:
                candidate = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, Mapping):
                raw = candidate
                break
        if raw is None:
            raise ValueError("yt-dlp 没有返回可识别的视频信息。")

    if not isinstance(raw, Mapping):
        raise ValueError("yt-dlp 返回的视频信息格式无效。")

    root = raw
    is_playlist = root.get("_type") == "playlist"
    entries = (root.get("entries") or []) if is_playlist else []
    playlist_count = _nullable_number(
        root.get("playlist_count") or root.get("n_entries"),
        int,
    )
    if is_playlist and not playlist_count and isinstance(entries, list):
        playlist_count = len(entries)
    if playlist_count is not None and playlist_count < 1:
        playlist_count = None
    if not is_playlist and playlist_count and root.get("playlist_id"):
        is_playlist = True

    if root.get("_type") == "playlist":
        first = next((item for item in entries if isinstance(item, Mapping)), None)
        if first:
            raw = first

    heights: set[int] = set()
    for item in raw.get("formats") or []:
        if not isinstance(item, Mapping):
            continue
        height = _nullable_number(item.get("height"), int)
        if height and height > 0:
            heights.add(height)

    return MediaInfo(
        title=str(raw.get("title") or "未命名视频"),
        uploader=str(raw.get("uploader") or raw.get("channel") or "未知作者"),
        duration=_nullable_number(raw.get("duration"), float),
        webpage_url=str(raw.get("webpage_url") or raw.get("original_url") or ""),
        thumbnail_url=str(raw.get("thumbnail")) if raw.get("thumbnail") else None,
        available_heights=tuple(sorted(heights, reverse=True)),
        extractor=str(raw.get("extractor_key") or raw.get("extractor") or "未知站点"),
        is_playlist=is_playlist,
        playlist_count=int(playlist_count) if playlist_count is not None else None,
    )
