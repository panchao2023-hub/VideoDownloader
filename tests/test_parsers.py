import json

import pytest

from video_downloader.options import FILE_PREFIX, POSTPROCESS_PREFIX, PROGRESS_PREFIX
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
