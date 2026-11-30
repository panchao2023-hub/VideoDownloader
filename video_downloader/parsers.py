from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, overload

from .models import MediaInfo, PlaylistEntry
from .options import (
    EPISODE_PREFIX,
    FILE_PREFIX,
    POSTPROCESS_PREFIX,
    PROGRESS_PREFIX,
    TITLE_PREFIX,
)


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
    value: ProgressUpdate | tuple[int, int | None] | str | Mapping[str, Any] | None


@overload
def _nullable_number(value: Any, cast: type[int]) -> int | None: ...


@overload
def _nullable_number(value: Any, cast: type[float]) -> float | None: ...


def _nullable_number(value: Any, cast: type[int] | type[float]) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return cast(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _friendly_video_codec(raw_codec: str) -> str | None:
    codec = raw_codec.strip().lower()
    if not codec or codec == "none":
        return None
    if codec.startswith(("av01", "av1")):
        return "AV1"
    if codec.startswith(("hev1", "hvc1", "hevc", "h265")):
        return "HEVC"
    if codec.startswith(("vp09", "vp9")):
        return "VP9"
    if codec.startswith(("avc1", "avc3", "h264")):
        return "H.264"
    return raw_codec.split(".")[0].upper()


def _extract_thumbnail_url(mapping: Mapping[str, Any]) -> str | None:
    direct = str(mapping.get("thumbnail") or "").strip()
    if direct.lower().startswith(("http://", "https://")):
        return direct
    thumbnails = mapping.get("thumbnails")
    if isinstance(thumbnails, list):
        for candidate in reversed(thumbnails):
            if not isinstance(candidate, Mapping):
                continue
            url = str(candidate.get("url") or "").strip()
            if url.lower().startswith(("http://", "https://")):
                return url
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
    if text.startswith(TITLE_PREFIX):
        parsed_title = json.loads(text[len(TITLE_PREFIX) :])
        return ParsedLine("title", str(parsed_title) if parsed_title is not None else "")
    if text.startswith(EPISODE_PREFIX):
        raw_episode = json.loads(text[len(EPISODE_PREFIX) :])
        if isinstance(raw_episode, list) and len(raw_episode) == 2:
            ep_idx = _nullable_number(raw_episode[0], int)
            ep_total = _nullable_number(raw_episode[1], int)
            if ep_idx and ep_idx > 0:
                return ParsedLine(
                    "episode",
                    (ep_idx, ep_total if ep_total and ep_total > 0 else None),
                )
        return ParsedLine("episode", None)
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
            raise ValueError("yt-dlp 没有返回可识别的视频信息。") from None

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

    playlist_title = str(root.get("title") or "").strip() if is_playlist else ""
    parsed_entries: list[PlaylistEntry] = []
    if is_playlist and isinstance(entries, list):
        for idx, entry_item in enumerate(entries, start=1):
            if not isinstance(entry_item, Mapping):
                continue
            explicit_index = _nullable_number(entry_item.get("playlist_index"), int)
            entry_idx = explicit_index if explicit_index and explicit_index > 0 else idx
            entry_title = str(entry_item.get("title") or "").strip() or f"第 {entry_idx} 集"
            entry_duration = _nullable_number(entry_item.get("duration"), float)
            parsed_entries.append(
                PlaylistEntry(
                    index=entry_idx,
                    title=entry_title,
                    duration=entry_duration,
                )
            )

    if root.get("_type") == "playlist":
        first = next((item for item in entries if isinstance(item, Mapping)), None)
        if first:
            raw = first

    heights: set[int] = set()
    max_fps: int | None = None
    top_height = -1
    best_codec: str | None = None
    best_video_size: int | None = None
    best_audio_size: int | None = None
    h264_size_by_height: dict[int, int] = {}
    any_size_by_height: dict[int, int] = {}

    for item in raw.get("formats") or []:
        if not isinstance(item, Mapping):
            continue
        vcodec = str(item.get("vcodec") or "")
        acodec = str(item.get("acodec") or "")
        height = _nullable_number(item.get("height"), int)
        size = _nullable_number(
            item.get("filesize") or item.get("filesize_approx"),
            int,
        )
        if height and height > 0:
            h_val = int(height)
            heights.add(h_val)
            fps = _nullable_number(item.get("fps"), float)
            if fps and fps > 0:
                rounded_fps = int(round(float(fps)))
                if max_fps is None or rounded_fps > max_fps:
                    max_fps = rounded_fps
            friendly_codec = _friendly_video_codec(vcodec)
            if h_val >= top_height and friendly_codec:
                top_height = h_val
                best_codec = friendly_codec
            if size and size > 0:
                s_val = int(size)
                if best_video_size is None or s_val > best_video_size:
                    best_video_size = s_val
                prev_any = any_size_by_height.get(h_val)
                if prev_any is None or s_val > prev_any:
                    any_size_by_height[h_val] = s_val
                if friendly_codec == "H.264":
                    prev_h264 = h264_size_by_height.get(h_val)
                    if prev_h264 is None or s_val > prev_h264:
                        h264_size_by_height[h_val] = s_val
        elif (
            vcodec == "none"
            and acodec
            and acodec != "none"
            and size
            and size > 0
            and (best_audio_size is None or int(size) > best_audio_size)
        ):
            best_audio_size = int(size)

    audio_extra = best_audio_size or 0
    height_sizes_list: list[tuple[int, int]] = []
    for h_val in sorted(heights, reverse=True):
        v_size = h264_size_by_height.get(h_val) or any_size_by_height.get(h_val)
        if v_size and v_size > 0:
            height_sizes_list.append((h_val, v_size + audio_extra))

    direct_size = _nullable_number(
        raw.get("filesize") or raw.get("filesize_approx"),
        int,
    )
    estimated_size: int | None = None
    if direct_size and direct_size > 0:
        estimated_size = int(direct_size)
    elif best_video_size:
        estimated_size = best_video_size + (best_audio_size or 0)

    webpage_url = str(
        raw.get("webpage_url")
        or raw.get("original_url")
        or root.get("webpage_url")
        or root.get("original_url")
        or ""
    )
    return MediaInfo(
        title=str(raw.get("title") or root.get("title") or "未命名视频"),
        uploader=str(
            raw.get("uploader")
            or raw.get("channel")
            or root.get("uploader")
            or root.get("channel")
            or "未知作者"
        ),
        duration=_nullable_number(raw.get("duration"), float),
        webpage_url=webpage_url,
        thumbnail_url=_extract_thumbnail_url(raw) or _extract_thumbnail_url(root),
        available_heights=tuple(sorted(heights, reverse=True)),
        extractor=str(
            raw.get("extractor_key")
            or raw.get("extractor")
            or root.get("extractor_key")
            or root.get("extractor")
            or "未知站点"
        ),
        is_playlist=is_playlist,
        playlist_count=int(playlist_count) if playlist_count is not None else None,
        max_fps=max_fps,
        video_codec=best_codec,
        filesize_approx=estimated_size,
        height_sizes=tuple(height_sizes_list),
        playlist_title=playlist_title,
        playlist_entries=tuple(parsed_entries),
    )
