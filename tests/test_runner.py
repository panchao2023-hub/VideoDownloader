import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QProcess

from video_downloader.models import DownloadOptions
from video_downloader.options import TITLE_PREFIX
from video_downloader.runner import YtDlpRunner
from video_downloader.toolchain import CommandSpec, Toolchain

EMPTY_TOOLCHAIN = Toolchain(yt_dlp=None, ffmpeg=None, ffprobe=None, deno=None)
TEST_TOOLCHAIN = Toolchain(
    yt_dlp=CommandSpec(program=Path(os.path.abspath("yt-dlp"))),
    ffmpeg=None,
    ffprobe=None,
    deno=None,
)


class RecordingRunner(YtDlpRunner):
    def __init__(self) -> None:
        super().__init__(TEST_TOOLCHAIN)
        self.launched_args: list[list[str]] = []

    def _launch_process(self, args: list[str]) -> None:
        self.launched_args.append(args)


def test_subtitle_429_retries_once_without_subtitles(tmp_path) -> None:
    runner = RecordingRunner()
    warnings: list[str] = []
    successes: list[tuple[str, ...]] = []
    failures: list[str] = []
    runner.download_warning.connect(warnings.append)
    runner.download_succeeded.connect(successes.append)
    runner.download_failed.connect(failures.append)

    runner.download(
        DownloadOptions(
            url="https://example.com/video",
            output_dir=tmp_path,
            subtitle_mode="manual_auto",
        )
    )
    assert "--write-subs" in runner.launched_args[0]

    runner._handle_line(
        "ERROR: Unable to download video subtitles for zh-Hans: HTTP Error 429: Too Many Requests",
        is_error=True,
    )
    runner._process_finished(1, QProcess.ExitStatus.NormalExit)

    assert len(runner.launched_args) == 2
    assert "--write-subs" not in runner.launched_args[1]
    assert "--write-auto-subs" not in runner.launched_args[1]
    assert runner.busy

    runner._output_files.append(r"C:\Downloads\video.mp4")
    runner._process_finished(0, QProcess.ExitStatus.NormalExit)

    assert warnings and "HTTP 429" in warnings[0]
    assert successes == [(r"C:\Downloads\video.mp4",)]
    assert not failures


def test_subtitle_fallback_does_not_hide_second_failure(tmp_path) -> None:
    runner = RecordingRunner()
    failures: list[str] = []
    runner.download_failed.connect(failures.append)
    runner.download(
        DownloadOptions(
            url="https://example.com/video",
            output_dir=tmp_path,
            subtitle_mode="manual",
        )
    )

    runner._handle_line(
        "ERROR: Unable to download video subtitles for en: HTTP Error 429: Too Many Requests",
        is_error=True,
    )
    runner._process_finished(1, QProcess.ExitStatus.NormalExit)
    runner._handle_line("ERROR: video download failed", is_error=True)
    runner._process_finished(1, QProcess.ExitStatus.NormalExit)

    assert len(runner.launched_args) == 2
    assert failures and "video download failed" in failures[0]


def test_success_exit_without_output_file_still_fails_task() -> None:
    runner = YtDlpRunner(EMPTY_TOOLCHAIN)
    failures: list[str] = []
    successes: list[tuple[str, ...]] = []
    runner.download_failed.connect(failures.append)
    runner.download_succeeded.connect(successes.append)

    runner._mode = "download"
    runner._finalized = False
    runner._process_finished(0, QProcess.ExitStatus.NormalExit)

    assert failures and "没有生成视频文件" in failures[0]
    assert not successes


def test_download_archive_skip_is_not_reported_as_failure(tmp_path) -> None:
    runner = RecordingRunner()
    skipped: list[str] = []
    failures: list[str] = []
    runner.download_skipped.connect(skipped.append)
    runner.download_failed.connect(failures.append)
    runner.download(DownloadOptions(url="https://example.com/video", output_dir=tmp_path))
    runner._handle_line(
        "[download] abc123: has already been recorded in the archive",
        is_error=False,
    )

    runner._process_finished(0, QProcess.ExitStatus.NormalExit)

    assert skipped and "已跳过" in skipped[0]
    assert not failures


def test_runner_emits_resolved_title_without_polluting_logs() -> None:
    runner = RecordingRunner()
    titles: list[str] = []
    logs: list[str] = []
    runner.title_resolved.connect(titles.append)
    runner.log_line.connect(logs.append)

    runner._handle_line(TITLE_PREFIX + json.dumps("  解析出的视频标题  "), is_error=False)
    runner._handle_line(TITLE_PREFIX + json.dumps("   "), is_error=False)

    assert titles == ["解析出的视频标题"]
    assert logs == []
