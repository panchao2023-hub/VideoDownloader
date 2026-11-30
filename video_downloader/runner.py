from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from .models import AnalysisRequest, DownloadOptions, MediaInfo
from .options import build_analysis_args, build_download_args
from .parsers import ProgressUpdate, parse_media_info, parse_structured_line
from .toolchain import Toolchain

MAX_ANALYSIS_OUTPUT_BYTES = 50 * 1024 * 1024
MAX_LINE_BUFFER_BYTES = 2 * 1024 * 1024


class YtDlpRunner(QObject):
    busy_changed = Signal(bool)
    log_line = Signal(str)

    analysis_succeeded = Signal(object)
    analysis_failed = Signal(str)

    progress_changed = Signal(object)
    postprocessing = Signal()
    title_resolved = Signal(str)
    episode_changed = Signal(int, object)
    output_file = Signal(str)
    download_warning = Signal(str)
    download_skipped = Signal(str)
    download_succeeded = Signal(object)
    download_failed = Signal(str)
    cancelled = Signal()

    def __init__(self, toolchain: Toolchain, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.toolchain = toolchain
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        self.process.readyReadStandardOutput.connect(self._read_stdout)
        self.process.readyReadStandardError.connect(self._read_stderr)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._process_error)

        self._mode: str | None = None
        self._stdout_buffer = bytearray()
        self._stderr_buffer = bytearray()
        self._analysis_output = bytearray()
        self._stderr_text: list[str] = []
        self._output_files: list[str] = []
        self._subtitle_failure: str | None = None
        self._skipped_reason: str | None = None
        self._download_options: DownloadOptions | None = None
        self._subtitle_fallback_attempted = False
        self._cancel_requested = False
        self._finalized = True
        self._run_id = 0

    @property
    def busy(self) -> bool:
        return not self._finalized

    def analyze(self, request: AnalysisRequest) -> None:
        args = build_analysis_args(request, self.toolchain)
        self._start("analysis", args, download_options=None)

    def download(self, options: DownloadOptions) -> None:
        validated = options.validated()
        args = build_download_args(validated, self.toolchain)
        self._start("download", args, download_options=validated)

    def cancel(self) -> None:
        if not self.busy:
            return
        self._cancel_requested = True
        self.log_line.emit("正在取消任务……")
        process_id = int(self.process.processId())
        self.process.terminate()
        run_id = self._run_id
        QTimer.singleShot(
            2000,
            lambda: self._force_kill_if_needed(run_id, process_id),
        )

    def shutdown(self) -> None:
        if not self.busy:
            return
        self._cancel_requested = True
        process_id = int(self.process.processId())
        self.process.terminate()
        if not self.process.waitForFinished(1500):
            self._launch_windows_tree_kill(process_id)
            self.process.kill()
            self.process.waitForFinished(1000)

    def _start(
        self,
        mode: str,
        args: list[str],
        *,
        download_options: DownloadOptions | None,
    ) -> None:
        if self.busy:
            raise RuntimeError("已有任务正在运行。")
        if not self.toolchain.yt_dlp:
            raise RuntimeError("未找到 yt-dlp，请先安装项目依赖。")

        self._mode = mode
        self._stdout_buffer.clear()
        self._stderr_buffer.clear()
        self._analysis_output.clear()
        self._stderr_text.clear()
        self._output_files.clear()
        self._subtitle_failure = None
        self._skipped_reason = None
        self._download_options = download_options
        self._subtitle_fallback_attempted = False
        self._cancel_requested = False
        self._finalized = False
        self._run_id += 1

        self.busy_changed.emit(True)
        self._launch_process(args)

    def _launch_process(self, args: list[str]) -> None:
        command = self.toolchain.yt_dlp
        if not command:
            raise RuntimeError("未找到 yt-dlp，请先安装项目依赖。")
        self.process.setProgram(str(command.program))
        self.process.setArguments([*command.prefix_args, *args])
        self.process.start()

    def _read_stdout(self) -> None:
        chunk = bytes(self.process.readAllStandardOutput().data())
        if self._mode == "analysis":
            if len(self._analysis_output) + len(chunk) > MAX_ANALYSIS_OUTPUT_BYTES:
                self._analysis_output.clear()
                self.process.kill()
                if not self._finalized:
                    self.analysis_failed.emit(
                        "视频元数据体积超过安全限制（50 MB），已中止解析。"
                    )
                    self._finish()
                return
            self._analysis_output.extend(chunk)
            return
        self._feed_lines(self._stdout_buffer, chunk, is_error=False)

    def _read_stderr(self) -> None:
        chunk = bytes(self.process.readAllStandardError().data())
        self._feed_lines(self._stderr_buffer, chunk, is_error=True)

    def _feed_lines(self, buffer: bytearray, chunk: bytes, *, is_error: bool) -> None:
        buffer.extend(chunk)
        while True:
            newline = buffer.find(b"\n")
            if newline < 0:
                if len(buffer) > MAX_LINE_BUFFER_BYTES:
                    raw = bytes(buffer)
                    buffer.clear()
                    self._handle_line(
                        raw.decode("utf-8", errors="replace").rstrip("\r"),
                        is_error,
                    )
                break
            raw = bytes(buffer[:newline])
            del buffer[: newline + 1]
            self._handle_line(raw.decode("utf-8", errors="replace").rstrip("\r"), is_error)

    def _flush_buffers(self) -> None:
        if self._mode != "analysis" and self._stdout_buffer:
            raw = bytes(self._stdout_buffer)
            self._stdout_buffer.clear()
            self._handle_line(raw.decode("utf-8", errors="replace").rstrip("\r"), False)
        if self._stderr_buffer:
            raw = bytes(self._stderr_buffer)
            self._stderr_buffer.clear()
            self._handle_line(raw.decode("utf-8", errors="replace").rstrip("\r"), True)

    def _handle_line(self, line: str, is_error: bool) -> None:
        text = line.strip()
        if not text:
            return
        if is_error:
            self._stderr_text.append(text)
            self._stderr_text = self._stderr_text[-30:]
            if "Unable to download video subtitles for " in text:
                if "429" in text or "Too Many Requests" in text:
                    self._subtitle_failure = "字幕接口请求过于频繁（HTTP 429）"
                else:
                    self._subtitle_failure = "字幕下载失败"

        normalized = text.casefold()
        if (
            "has already been recorded in the archive" in normalized
            or "has already been downloaded" in normalized
        ):
            self._skipped_reason = "内容已在下载记录中，本次已跳过"

        try:
            parsed = parse_structured_line(text)
        except (json.JSONDecodeError, TypeError, ValueError):
            parsed = None

        if parsed and parsed.kind == "progress" and isinstance(parsed.value, ProgressUpdate):
            self.progress_changed.emit(parsed.value)
        elif parsed and parsed.kind == "postprocess":
            self.postprocessing.emit()
        elif parsed and parsed.kind == "title" and isinstance(parsed.value, str):
            cleaned_title = parsed.value.strip()
            if cleaned_title:
                self.title_resolved.emit(cleaned_title)
        elif parsed and parsed.kind == "episode":
            if isinstance(parsed.value, tuple) and len(parsed.value) == 2:
                self.episode_changed.emit(parsed.value[0], parsed.value[1])
        elif parsed and parsed.kind == "file" and isinstance(parsed.value, str):
            self._output_files.append(parsed.value)
            self.output_file.emit(parsed.value)
        else:
            self.log_line.emit(text)

    def _process_finished(
        self,
        exit_code: int,
        exit_status: QProcess.ExitStatus,
    ) -> None:
        if self._finalized:
            return
        self._read_stdout()
        self._read_stderr()
        self._flush_buffers()
        succeeded = (
            exit_status == QProcess.ExitStatus.NormalExit
            and exit_code == 0
        )

        if self._cancel_requested:
            self.cancelled.emit()
            self._finish()
            return

        if self._mode == "analysis":
            if succeeded:
                try:
                    info: MediaInfo = parse_media_info(
                        self._analysis_output.decode("utf-8", errors="replace")
                    )
                except ValueError as exc:
                    self.analysis_failed.emit(str(exc))
                else:
                    self.analysis_succeeded.emit(info)
            else:
                self.analysis_failed.emit(self._failure_message(exit_code))
        elif self._mode == "download":
            if succeeded and self._output_files:
                if self._subtitle_failure:
                    self.download_warning.emit(
                        f"{self._subtitle_failure}，视频已保存，但本次没有字幕。"
                    )
                self.download_succeeded.emit(tuple(dict.fromkeys(self._output_files)))
            elif self._should_retry_without_subtitles(exit_code, exit_status):
                self._retry_without_subtitles()
                return
            elif succeeded and self._skipped_reason:
                self.download_skipped.emit(self._skipped_reason)
            elif succeeded:
                self.download_failed.emit(
                    "yt-dlp 没有生成视频文件。请查看运行日志了解具体原因。"
                )
            else:
                self.download_failed.emit(self._failure_message(exit_code))

        self._finish()

    def _should_retry_without_subtitles(
        self,
        exit_code: int,
        exit_status: QProcess.ExitStatus,
    ) -> bool:
        return bool(
            exit_status == QProcess.ExitStatus.NormalExit
            and exit_code != 0
            and self._download_options
            and self._download_options.subtitle_mode != "none"
            and self._subtitle_failure
            and not self._subtitle_fallback_attempted
        )

    def _retry_without_subtitles(self) -> None:
        options = self._download_options
        if not options or not self._subtitle_failure:
            return

        self._subtitle_fallback_attempted = True
        self.log_line.emit(
            f"提示：{self._subtitle_failure}，正在自动改为无字幕下载（仅重试一次）……"
        )
        self._stdout_buffer.clear()
        self._stderr_buffer.clear()
        self._analysis_output.clear()
        self._stderr_text.clear()
        self._run_id += 1

        fallback_options = replace(options, subtitle_mode="none")
        self._launch_process(build_download_args(fallback_options, self.toolchain))

    def _process_error(self, error: QProcess.ProcessError) -> None:
        if self._finalized or error != QProcess.ProcessError.FailedToStart:
            return
        message = f"无法启动 yt-dlp：{self.process.errorString()}"
        if self._mode == "analysis":
            self.analysis_failed.emit(message)
        else:
            self.download_failed.emit(message)
        self._finish()

    def _failure_message(self, exit_code: int) -> str:
        details = "\n".join(self._stderr_text[-8:]).strip()
        if details:
            return f"yt-dlp 执行失败（退出码 {exit_code}）：\n{details}"
        return f"yt-dlp 执行失败，退出码：{exit_code}。"

    def _force_kill_if_needed(self, run_id: int, process_id: int) -> None:
        if (
            self.busy
            and self._run_id == run_id
            and self._cancel_requested
            and int(self.process.processId()) == process_id
            and self.process.state() != QProcess.ProcessState.NotRunning
        ):
            if not self._launch_windows_tree_kill(process_id):
                self.process.kill()
            else:
                QTimer.singleShot(
                    500,
                    lambda: self._kill_parent_if_needed(run_id, process_id),
                )

    def _kill_parent_if_needed(self, run_id: int, process_id: int) -> None:
        if (
            self.busy
            and self._run_id == run_id
            and self._cancel_requested
            and int(self.process.processId()) == process_id
            and self.process.state() != QProcess.ProcessState.NotRunning
        ):
            self.process.kill()

    @staticmethod
    def _launch_windows_tree_kill(process_id: int) -> bool:
        if os.name != "nt" or process_id <= 0:
            return False
        taskkill = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "taskkill.exe"
        if not taskkill.is_file():
            return False
        try:
            subprocess.Popen(
                [str(taskkill), "/PID", str(process_id), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            return False
        return True

    def _finish(self) -> None:
        if self._finalized:
            return
        self._finalized = True
        self._mode = None
        self.busy_changed.emit(False)
