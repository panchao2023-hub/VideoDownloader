import json

import pytest

from video_downloader.options import (
    EPISODE_PREFIX,
    FILE_PREFIX,
    POSTPROCESS_PREFIX,
    PROGRESS_PREFIX,
    TITLE_PREFIX,
)
from video_downloader.parsers import ProgressUpdate, parse_media_info, parse_structured_line


def test_progress_parser_uses_estimated_total_and_limits_percentage() -> None:
    payload = {
        "status": "downloading",
        "downloaded_bytes": 750,
        "total_bytes": None,
        "total_bytes_estimate": 1000,
        "speed": 250.5,
        "eta": 1,
        "elapsed": 3,
        "fragment_index": 2,
        "fragment_count": 4,
    }
    parsed = parse_structured_line(PROGRESS_PREFIX + json.dumps(payload))

    assert parsed.kind == "progress"
    assert isinstance(parsed.value, ProgressUpdate)
    assert parsed.value.percent == pytest.approx(75.0)
    assert parsed.value.speed == pytest.approx(250.5)


def test_progress_parser_handles_unknown_total() -> None:
    parsed = parse_structured_line(
        PROGRESS_PREFIX + json.dumps({"status": "downloading", "downloaded_bytes": 5})
    )
    assert isinstance(parsed.value, ProgressUpdate)
    assert parsed.value.percent is None


def test_file_parser_preserves_windows_unicode_path() -> None:
    path = r"C:\视频下载\标题 \"示例\".mp4"
    parsed = parse_structured_line(FILE_PREFIX + json.dumps(path, ensure_ascii=False))
    assert parsed.kind == "file"
    assert parsed.value == path


def test_postprocess_and_regular_log_are_distinguished() -> None:
    post = parse_structured_line(POSTPROCESS_PREFIX + json.dumps({"status": "processing"}))
    log = parse_structured_line("[download] Destination: video.mp4")
    assert post.kind == "postprocess"
    assert log.kind == "log"


def test_media_info_tolerates_sparse_formats_and_duplicate_heights() -> None:
    payload = {
        "title": "测试视频 🎬",
        "channel": "示例频道",
        "duration": None,
        "webpage_url": "https://example.com/video",
        "extractor_key": "Generic",
        "formats": [
            {"format_id": "a", "height": 1080},
            {"format_id": "b", "height": 1080},
            {"format_id": "c", "height": 720},
            {"format_id": "audio"},
            None,
        ],
    }
    info = parse_media_info(json.dumps(payload, ensure_ascii=False))

    assert info.title == "测试视频 🎬"
    assert info.uploader == "示例频道"
    assert info.duration is None
    assert info.available_heights == (1080, 720)


def test_playlist_media_info_reports_actual_entry_count() -> None:
    payload = {
        "_type": "playlist",
        "title": "示例播放列表",
        "n_entries": 6,
        "entries": [
            {
                "title": "第一个视频",
                "uploader": "示例作者",
                "webpage_url": "https://example.com/video/1",
                "extractor_key": "Generic",
            }
        ],
    }

    info = parse_media_info(json.dumps(payload, ensure_ascii=False))

    assert info.is_playlist
    assert info.playlist_count == 6
    assert info.title == "第一个视频"


def test_invalid_media_json_has_clear_error() -> None:
    with pytest.raises(ValueError, match="没有返回可识别"):
        parse_media_info("not-json")


def test_title_prefix_and_media_tech_specs_are_parsed() -> None:
    parsed_title = parse_structured_line(
        TITLE_PREFIX + json.dumps("真实视频标题", ensure_ascii=False)
    )
    assert parsed_title.kind == "title"
    assert parsed_title.value == "真实视频标题"

    payload = {
        "title": "规格测试",
        "uploader": "作者",
        "duration": 90,
        "webpage_url": "https://example.com/watch?v=spec",
        "thumbnail": "https://example.com/cover.webp",
        "extractor_key": "Youtube",
        "formats": [
            {
                "format_id": "v1080",
                "height": 1080,
                "fps": 59.94,
                "vcodec": "av01.0.08M.08",
                "acodec": "none",
                "filesize": 40_000_000,
            },
            {
                "format_id": "v720",
                "height": 720,
                "fps": 30,
                "vcodec": "avc1.64001F",
                "acodec": "none",
                "filesize": 15_000_000,
            },
            {
                "format_id": "a140",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "filesize_approx": 3_500_000,
            },
        ],
    }
    info = parse_media_info(json.dumps(payload, ensure_ascii=False))
    assert info.thumbnail_url == "https://example.com/cover.webp"
    assert info.max_fps == 60
    assert info.video_codec == "AV1"
    assert info.filesize_approx == 43_500_000
    assert dict(info.height_sizes) == {1080: 43_500_000, 720: 18_500_000}

    ep = parse_structured_line(EPISODE_PREFIX + "[3, 12]")
    assert ep.kind == "episode"
    assert ep.value == (3, 12)


def test_playlist_falls_back_to_root_uploader_and_thumbnails_array() -> None:
    payload = {
        "_type": "playlist",
        "title": "合集标题",
        "uploader": "合集UP主",
        "webpage_url": "https://example.com/playlist/99",
        "extractor_key": "BiliBili",
        "thumbnails": [
            {"url": "https://example.com/small.jpg"},
            {"url": "https://example.com/hd.jpg"},
        ],
        "entries": [
            {
                "title": "第 1 集",
                "duration": 45,
            }
        ],
    }

    info = parse_media_info(json.dumps(payload, ensure_ascii=False))
    assert info.is_playlist is True
    assert info.playlist_count == 1
    assert info.title == "第 1 集"
    assert info.uploader == "合集UP主"
    assert info.extractor == "BiliBili"
    assert info.webpage_url == "https://example.com/playlist/99"
    assert info.thumbnail_url == "https://example.com/hd.jpg"
