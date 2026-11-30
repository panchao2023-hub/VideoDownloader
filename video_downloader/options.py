from __future__ import annotations

from pathlib import Path

from .app_paths import download_archive_path
from .models import AnalysisRequest, DownloadOptions
from .toolchain import Toolchain

PROGRESS_PREFIX = "__YTDLP_PROGRESS__"
POSTPROCESS_PREFIX = "__YTDLP_POST__"
FILE_PREFIX = "__YTDLP_FILE__"
TITLE_PREFIX = "__YTDLP_TITLE__"
EPISODE_PREFIX = "__YTDLP_EPISODE__"

FILENAME_TEMPLATES = {
    "title_id": "%(title)s [%(id)s].%(ext)s",
    "title": "%(title)s.%(ext)s",
    "uploader_title": "%(uploader|未知作者)s - %(title)s [%(id)s].%(ext)s",
}


def _environment_args(toolchain: Toolchain) -> list[str]:
    args: list[str] = []
    if toolchain.media_tools_ready and toolchain.ffmpeg:
        args.extend(["--ffmpeg-location", str(toolchain.ffmpeg.parent)])
    elif toolchain.ffmpeg:
        args.extend(["--ffmpeg-location", str(toolchain.ffmpeg)])
    if toolchain.deno:
        args.extend(["--js-runtimes", f"deno:{toolchain.deno}"])
    return args


def _cookie_args(browser: str | None, cookie_file: Path | None) -> list[str]:
    if cookie_file:
        return ["--cookies", str(cookie_file)]
    return ["--cookies-from-browser", browser] if browser else []


def _proxy_args(proxy: str | None) -> list[str]:
    if proxy is None:
        return []
    if proxy == "direct":
        return ["--proxy", ""]
    return ["--proxy", proxy]


def build_analysis_args(request: AnalysisRequest, toolchain: Toolchain) -> list[str]:
    request = request.validated()
    args = [
        "--ignore-config",
        "--encoding",
        "utf-8",
        "--no-colors",
        "--windows-filenames",
        "--trim-filenames",
        "180",
        *_environment_args(toolchain),
        *_cookie_args(request.cookie_browser, request.cookie_file),
        *_proxy_args(request.proxy),
        "--yes-playlist" if request.playlist else "--no-playlist",
        "--skip-download",
        "--dump-single-json",
    ]
    if request.playlist:
        args.append("--flat-playlist")
    args.extend(["--", request.url])
    return args


def build_download_args(options: DownloadOptions, toolchain: Toolchain) -> list[str]:
    options = options.validated()
    file_template = FILENAME_TEMPLATES[options.filename_rule]
    output_template = file_template
    if options.playlist:
        output_template = (
            "%(playlist_title|播放列表)s/%(playlist_index)03d - " + file_template
        )

    args = [
        "--ignore-config",
        "--encoding",
        "utf-8",
        "--no-colors",
        "--windows-filenames",
        "--trim-filenames",
        "180",
        "--newline",
        "--progress",
        "--progress-delta",
        "0.25",
        "--no-simulate",
        "--progress-template",
        (
            f"download:{PROGRESS_PREFIX}"
            "%(progress.{status,downloaded_bytes,total_bytes,total_bytes_estimate,"
            "speed,eta,elapsed,fragment_index,fragment_count})j"
        ),
        "--progress-template",
        f"postprocess:{POSTPROCESS_PREFIX}%(progress)j",
        "--print",
        f"before_dl:{TITLE_PREFIX}%(title)j",
        "--print",
        f"before_dl:{EPISODE_PREFIX}[%(playlist_index)j,%(n_entries)j]",
        "--print",
        f"after_move:{FILE_PREFIX}%(filepath)j",
        *_environment_args(toolchain),
        *_cookie_args(options.cookie_browser, options.cookie_file),
        *_proxy_args(options.proxy),
        "-P",
        str(options.output_dir),
        "-o",
        output_template,
        "-N",
        str(options.concurrent_fragments),
    ]
    args.append("--yes-playlist" if options.playlist else "--no-playlist")

    if options.rate_limit_mbps:
        args.extend(["--limit-rate", f"{options.rate_limit_mbps}M"])
    if options.prevent_duplicates:
        archive_target = options.archive_file or download_archive_path()
        args.extend(["--download-archive", str(archive_target)])
    if options.playlist:
        if options.playlist_items:
            args.extend(["--playlist-items", options.playlist_items])
        else:
            args.extend(["--playlist-start", str(options.playlist_start)])
            if options.playlist_end is not None:
                args.extend(["--playlist-end", str(options.playlist_end)])

    if options.media_kind == "audio":
        args.extend(["-x", "--audio-format", options.output_format])
        if options.output_format == "mp3":
            args.extend(["--audio-quality", "0"])
    else:
        has_ffmpeg = bool(toolchain.media_tools_ready or toolchain.ffmpeg)
        if options.output_format == "auto" and not has_ffmpeg:
            format_selector = (
                f"b[height<={options.quality_height}]/b"
                if options.quality_height
                else "b"
            )
        else:
            format_selector = "bv*+ba/b"
            if options.quality_height:
                height = options.quality_height
                format_selector = f"bv*[height<={height}]+ba/b[height<={height}]"
        args.extend(["-f", format_selector])

        if options.output_format == "mp4":
            if options.prefer_compatible_codec:
                args.extend(
                    ["--preset-alias", "mp4", "-S", "vcodec:h264,res,acodec:m4a"]
                )
            else:
                args.extend(["--merge-output-format", "mp4", "--remux-video", "mp4"])
        elif options.output_format == "mkv":
            args.extend(["--preset-alias", "mkv"])
        elif options.output_format == "webm":
            args.extend(
                [
                    "--merge-output-format",
                    options.output_format,
                    "--remux-video",
                    options.output_format,
                ]
            )

    if options.subtitle_mode != "none":
        args.append("--write-subs")
        if options.subtitle_mode == "manual_auto":
            args.append("--write-auto-subs")
        args.extend(
            [
                "--sub-langs",
                options.subtitle_languages,
                "--convert-subs",
                "srt",
            ]
        )

    if options.embed_metadata:
        args.append("--embed-metadata")
    if options.embed_thumbnail:
        args.append("--embed-thumbnail")

    args.extend(["--", options.url])
    return args


def ffmpeg_directory(toolchain: Toolchain) -> Path | None:
    return toolchain.ffmpeg.parent if toolchain.ffmpeg else None
