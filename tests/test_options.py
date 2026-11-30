from pathlib import Path

from video_downloader.app_paths import download_archive_path
from video_downloader.models import AnalysisRequest, DownloadOptions
from video_downloader.options import (
    EPISODE_PREFIX,
    FILE_PREFIX,
    PROGRESS_PREFIX,
    TITLE_PREFIX,
    build_analysis_args,
    build_download_args,
)
from video_downloader.toolchain import Toolchain

EMPTY_TOOLCHAIN = Toolchain(yt_dlp=None, ffmpeg=None, ffprobe=None, deno=None)


def value_after(args: list[str], option: str) -> str:
    return args[args.index(option) + 1]


def test_analysis_command_uses_json_and_argument_separator() -> None:
    url = "https://example.com/watch?v=1&token=a%20b"
    args = build_analysis_args(AnalysisRequest(url=url), EMPTY_TOOLCHAIN)

    assert "--dump-single-json" in args
    assert "--skip-download" in args
    assert args[-2:] == ["--", url]


def test_playlist_analysis_reads_lightweight_full_playlist_metadata() -> None:
    url = "https://example.com/playlist"
    args = build_analysis_args(
        AnalysisRequest(url=url, playlist=True),
        EMPTY_TOOLCHAIN,
    )

    assert "--yes-playlist" in args
    assert "--no-playlist" not in args
    assert "--flat-playlist" in args


def test_analysis_command_uses_only_explicitly_selected_browser_cookie() -> None:
    url = "https://www.douyin.com/video/123"
    without_cookie = build_analysis_args(AnalysisRequest(url=url), EMPTY_TOOLCHAIN)
    with_edge = build_analysis_args(
        AnalysisRequest(url=url, cookie_browser="edge"),
        EMPTY_TOOLCHAIN,
    )

    assert "--cookies-from-browser" not in without_cookie
    assert value_after(with_edge, "--cookies-from-browser") == "edge"


def test_analysis_command_can_use_internal_cookie_file(tmp_path: Path) -> None:
    cookie_file = tmp_path / "douyin-cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    args = build_analysis_args(
        AnalysisRequest(
            url="https://www.douyin.com/video/123",
            cookie_file=cookie_file,
        ),
        EMPTY_TOOLCHAIN,
    )

    assert value_after(args, "--cookies") == str(cookie_file.resolve())
    assert "--cookies-from-browser" not in args


def test_best_video_command_is_a_list_with_safe_path(tmp_path: Path) -> None:
    output = tmp_path / "测试 目录"
    url = "https://example.com/watch?v=1&token=a%20b"
    args = build_download_args(
        DownloadOptions(url=url, output_dir=output),
        EMPTY_TOOLCHAIN,
    )

    assert value_after(args, "-f") == "bv*+ba/b"
    assert value_after(args, "--preset-alias") == "mp4"
    assert value_after(args, "-P") == str(output.resolve())
    assert args[-2:] == ["--", url]
    assert "--no-simulate" in args
    assert "--newline" in args
    assert "--no-colors" in args
    assert any(PROGRESS_PREFIX in value for value in args)
    assert any(FILE_PREFIX in value for value in args)


def test_selected_output_directory_is_passed_as_one_absolute_argument(tmp_path: Path) -> None:
    selected = tmp_path / "用户选择的目录" / "带 空格"
    args = build_download_args(
        DownloadOptions(
            url="https://example.com/video",
            output_dir=selected,
        ),
        EMPTY_TOOLCHAIN,
    )

    assert value_after(args, "-P") == str(selected.resolve())
    assert args.count(str(selected.resolve())) == 1


def test_1080p_video_is_capped_and_mp4_is_selected(tmp_path: Path) -> None:
    args = build_download_args(
        DownloadOptions(
            url="https://example.com/video",
            output_dir=tmp_path,
            quality_height=1080,
            output_format="mp4",
        ),
        EMPTY_TOOLCHAIN,
    )

    assert "height<=1080" in value_after(args, "-f")
    assert value_after(args, "--preset-alias") == "mp4"
    assert "--recode-video" not in args


def test_explicit_auto_format_may_keep_original_container(tmp_path: Path) -> None:
    args = build_download_args(
        DownloadOptions(
            url="https://example.com/video",
            output_dir=tmp_path,
            output_format="auto",
        ),
        EMPTY_TOOLCHAIN,
    )

    assert "--preset-alias" not in args
    assert "--remux-video" not in args


def test_mp3_does_not_include_video_selector(tmp_path: Path) -> None:
    args = build_download_args(
        DownloadOptions(
            url="https://example.com/video",
            output_dir=tmp_path,
            media_kind="audio",
            output_format="mp3",
        ),
        EMPTY_TOOLCHAIN,
    )

    assert "-x" in args
    assert value_after(args, "--audio-format") == "mp3"
    assert "-f" not in args
    assert "--merge-output-format" not in args


def test_playlist_subtitles_and_cookies_map_to_whitelisted_args(tmp_path: Path) -> None:
    args = build_download_args(
        DownloadOptions(
            url="https://example.com/playlist",
            output_dir=tmp_path,
            subtitle_mode="manual_auto",
            cookie_browser="edge",
            playlist=True,
        ),
        EMPTY_TOOLCHAIN,
    )

    assert "--yes-playlist" in args
    assert "--no-playlist" not in args
    assert "--write-subs" in args
    assert "--write-auto-subs" in args
    assert "--ignore-errors" not in args
    assert value_after(args, "--cookies-from-browser") == "edge"


def test_no_subtitles_does_not_enable_global_ignore_errors(tmp_path: Path) -> None:
    args = build_download_args(
        DownloadOptions(
            url="https://example.com/video",
            output_dir=tmp_path,
            subtitle_mode="none",
        ),
        EMPTY_TOOLCHAIN,
    )

    assert "--ignore-errors" not in args


def test_advanced_options_map_to_safe_ytdlp_arguments(tmp_path: Path) -> None:
    args = build_download_args(
        DownloadOptions(
            url="https://example.com/playlist",
            output_dir=tmp_path,
            playlist=True,
            filename_rule="uploader_title",
            embed_thumbnail=True,
            embed_metadata=True,
            rate_limit_mbps=5,
            prevent_duplicates=True,
            playlist_start=3,
            playlist_end=8,
        ),
        EMPTY_TOOLCHAIN,
    )

    assert "%(uploader|未知作者)s" in value_after(args, "-o")
    assert value_after(args, "--limit-rate") == "5M"
    assert value_after(args, "--download-archive") == str(download_archive_path())
    assert str(tmp_path.resolve() / ".download-archive.txt") not in args
    assert value_after(args, "--playlist-start") == "3"
    assert value_after(args, "--playlist-end") == "8"
    assert "--embed-thumbnail" in args
    assert "--embed-metadata" in args
    assert value_after(args, "-S") == "vcodec:h264,res,acodec:m4a"
    assert any(EPISODE_PREFIX in value for value in args)


def test_playlist_items_and_compatible_codec_toggle(tmp_path: Path) -> None:
    custom_archive = tmp_path / "app-archive.txt"
    args = build_download_args(
        DownloadOptions(
            url="https://example.com/playlist",
            output_dir=tmp_path,
            playlist=True,
            playlist_items="1,3,5-7",
            prefer_compatible_codec=False,
            archive_file=custom_archive,
        ),
        EMPTY_TOOLCHAIN,
    )
    assert value_after(args, "--playlist-items") == "1,3,5-7"
    assert "--playlist-start" not in args
    assert "--playlist-end" not in args
    assert value_after(args, "--download-archive") == str(custom_archive.resolve())
    assert "-S" not in args
    assert value_after(args, "--merge-output-format") == "mp4"


def test_playlist_range_is_not_sent_for_single_video(tmp_path: Path) -> None:
    args = build_download_args(
        DownloadOptions(
            url="https://example.com/video",
            output_dir=tmp_path,
            playlist=False,
            playlist_start=4,
            playlist_end=9,
            prevent_duplicates=False,
        ),
        EMPTY_TOOLCHAIN,
    )

    assert "--playlist-start" not in args
    assert "--playlist-end" not in args
    assert "--download-archive" not in args


def test_proxy_and_title_template_are_forwarded_to_ytdlp(tmp_path: Path) -> None:
    no_proxy_args = build_analysis_args(
        AnalysisRequest(url="https://example.com/v"),
        EMPTY_TOOLCHAIN,
    )
    assert "--proxy" not in no_proxy_args

    direct_args = build_analysis_args(
        AnalysisRequest(url="https://example.com/v", proxy="direct"),
        EMPTY_TOOLCHAIN,
    )
    assert value_after(direct_args, "--proxy") == ""

    socks_download = build_download_args(
        DownloadOptions(
            url="https://example.com/v",
            output_dir=tmp_path,
            output_format="auto",
            quality_height=720,
            proxy="socks5h://127.0.0.1:1080/",
        ),
        EMPTY_TOOLCHAIN,
    )
    assert value_after(socks_download, "--proxy") == "socks5h://127.0.0.1:1080"
    assert any(TITLE_PREFIX in value for value in socks_download)
    # Without FFmpeg, 'auto' format uses pre-merged single-file selector
    assert value_after(socks_download, "-f") == "b[height<=720]/b"
