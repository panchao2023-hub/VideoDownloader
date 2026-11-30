from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from PySide6.QtCore import QObject, Signal

from .models import DownloadOptions, OptionValidationError

QUEUE_STATUSES = {
    "pending",
    "running",
    "waiting_retry",
    "success",
    "failed",
    "cancelled",
}
COOKIE_SOURCES = {None, "builtin", "file", "chrome", "edge", "firefox"}
MAX_SAVED_TASKS = 200


def _now_text() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True, slots=True)
class QueueTask:
    id: str
    options: DownloadOptions
    cookie_source: str | None
    title: str
    status: str = "pending"
    progress: float | None = None
    error: str = ""
    output_files: tuple[str, ...] = ()
    attempts: int = 0
    created_at: str = ""


def _options_to_dict(options: DownloadOptions) -> dict[str, Any]:
    data: dict[str, Any] = {
        "url": options.url,
        "output_dir": str(options.output_dir),
        "media_kind": options.media_kind,
        "quality_height": options.quality_height,
        "output_format": options.output_format,
        "subtitle_mode": options.subtitle_mode,
        "subtitle_languages": options.subtitle_languages,
        "playlist": options.playlist,
        "concurrent_fragments": options.concurrent_fragments,
        "filename_rule": options.filename_rule,
        "embed_thumbnail": options.embed_thumbnail,
        "embed_metadata": options.embed_metadata,
        "rate_limit_mbps": options.rate_limit_mbps,
        "prevent_duplicates": options.prevent_duplicates,
        "playlist_start": options.playlist_start,
        "playlist_end": options.playlist_end,
        "prefer_compatible_codec": options.prefer_compatible_codec,
    }
    if options.playlist_items is not None:
        data["playlist_items"] = options.playlist_items
    if options.proxy is not None:
        data["proxy"] = options.proxy
    return data


def _options_from_dict(raw: dict[str, Any]) -> DownloadOptions:
    return DownloadOptions(
        url=str(raw.get("url") or ""),
        output_dir=Path(str(raw.get("output_dir") or "")),
        media_kind=str(raw.get("media_kind") or "video"),
        quality_height=raw.get("quality_height"),
        output_format=str(raw.get("output_format") or "mp4"),
        subtitle_mode=str(raw.get("subtitle_mode") or "none"),
        subtitle_languages=str(raw.get("subtitle_languages") or "zh-Hans,zh-Hant,en"),
        playlist=bool(raw.get("playlist", False)),
        concurrent_fragments=int(raw.get("concurrent_fragments", 4)),
        filename_rule=str(raw.get("filename_rule") or "title_id"),
        embed_thumbnail=bool(raw.get("embed_thumbnail", False)),
        embed_metadata=bool(raw.get("embed_metadata", False)),
        rate_limit_mbps=raw.get("rate_limit_mbps"),
        prevent_duplicates=bool(raw.get("prevent_duplicates", True)),
        playlist_start=int(raw.get("playlist_start", 1)),
        playlist_end=raw.get("playlist_end"),
        playlist_items=(
            str(raw["playlist_items"]) if raw.get("playlist_items") else None
        ),
        prefer_compatible_codec=bool(raw.get("prefer_compatible_codec", True)),
        proxy=str(raw["proxy"]) if raw.get("proxy") else None,
    ).validated()


class DownloadQueue(QObject):
    changed = Signal()
    task_progress_changed = Signal(str, object)
    task_title_changed = Signal(str, str)

    def __init__(
        self,
        storage_path: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.storage_path = storage_path
        self._tasks: list[QueueTask] = []
        self._load()

    @property
    def tasks(self) -> tuple[QueueTask, ...]:
        return tuple(self._tasks)

    @property
    def pending_count(self) -> int:
        return sum(
            task.status in {"pending", "running", "waiting_retry"}
            for task in self._tasks
        )

    @property
    def has_waiting_retry(self) -> bool:
        return any(task.status == "waiting_retry" for task in self._tasks)

    def get(self, task_id: str) -> QueueTask | None:
        return next((task for task in self._tasks if task.id == task_id), None)

    def add(
        self,
        options: DownloadOptions,
        *,
        cookie_source: str | None,
        title: str = "",
    ) -> QueueTask:
        if cookie_source not in COOKIE_SOURCES:
            raise OptionValidationError("队列任务的 Cookie 来源无效。")
        clean_options = replace(
            options.validated(),
            cookie_browser=None,
            cookie_file=None,
        )
        task = QueueTask(
            id=uuid4().hex,
            options=clean_options,
            cookie_source=cookie_source,
            title=title.strip() or clean_options.url,
            created_at=_now_text(),
        )
        self._tasks.append(task)
        self._trim()
        self._save_and_emit()
        return task

    def next_pending(self) -> QueueTask | None:
        return next((task for task in self._tasks if task.status == "pending"), None)

    def mark_running(self, task_id: str) -> QueueTask | None:
        task = self.get(task_id)
        if not task or task.status != "pending":
            return None
        updated = replace(
            task,
            status="running",
            progress=0.0,
            error="",
            attempts=task.attempts + 1,
        )
        self._replace(updated)
        return updated

    def update_progress(self, task_id: str, progress: float | None) -> None:
        task = self.get(task_id)
        if not task or task.status != "running":
            return
        normalized = None if progress is None else max(0.0, min(100.0, progress))
        if task.progress == normalized:
            return
        updated = replace(task, progress=normalized)
        self._tasks = [updated if item.id == task_id else item for item in self._tasks]
        self.task_progress_changed.emit(task_id, normalized)

    def update_title(self, task_id: str, title: str) -> None:
        cleaned = title.strip()
        if not cleaned:
            return
        task = self.get(task_id)
        if not task or task.title == cleaned:
            return
        updated = replace(task, title=cleaned)
        self._tasks = [updated if item.id == task_id else item for item in self._tasks]
        self._save()
        self.task_title_changed.emit(task_id, cleaned)

    def mark_success(self, task_id: str, output_files: tuple[str, ...]) -> None:
        task = self.get(task_id)
        if task:
            self._replace(
                replace(
                    task,
                    status="success",
                    progress=100.0,
                    error="",
                    output_files=tuple(output_files),
                )
            )

    def mark_failed(self, task_id: str, error: str) -> None:
        task = self.get(task_id)
        if task:
            self._replace(
                replace(task, status="failed", progress=None, error=error.strip())
            )

    def mark_waiting_retry(self, task_id: str, error: str) -> None:
        task = self.get(task_id)
        if task:
            self._replace(
                replace(
                    task,
                    status="waiting_retry",
                    progress=None,
                    error=error.strip(),
                )
            )

    def release_retry(self, task_id: str) -> None:
        task = self.get(task_id)
        if task and task.status == "waiting_retry":
            self._replace(replace(task, status="pending", progress=None))

    def mark_cancelled(self, task_id: str) -> None:
        task = self.get(task_id)
        if task:
            self._replace(replace(task, status="cancelled", progress=None))

    def retry(self, task_id: str) -> bool:
        task = self.get(task_id)
        if not task or task.status not in {"failed", "cancelled"}:
            return False
        self._replace(
            replace(
                task,
                status="pending",
                progress=None,
                error="",
                output_files=(),
                attempts=0,
            )
        )
        return True

    def remove(self, task_id: str) -> bool:
        task = self.get(task_id)
        if not task or task.status == "running":
            return False
        self._tasks = [item for item in self._tasks if item.id != task_id]
        self._save_and_emit()
        return True

    def clear_finished(self) -> None:
        self._tasks = [
            task
            for task in self._tasks
            if task.status in {"pending", "running", "waiting_retry"}
        ]
        self._save_and_emit()

    def _replace(self, updated: QueueTask, *, persist: bool = True) -> None:
        self._tasks = [updated if task.id == updated.id else task for task in self._tasks]
        if persist:
            self._save()
        self.changed.emit()

    def _trim(self) -> None:
        while len(self._tasks) > MAX_SAVED_TASKS:
            removable = next(
                (
                    task
                    for task in self._tasks
                    if task.status in {"success", "failed", "cancelled"}
                ),
                None,
            )
            if not removable:
                break
            self._tasks.remove(removable)

    def _save_and_emit(self) -> None:
        self._save()
        self.changed.emit()

    def _save(self) -> None:
        if not self.storage_path:
            return
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [
            {
                "id": task.id,
                "options": _options_to_dict(task.options),
                "cookie_source": task.cookie_source,
                "title": task.title,
                "status": task.status,
                "progress": task.progress,
                "error": task.error,
                "output_files": list(task.output_files),
                "attempts": task.attempts,
                "created_at": task.created_at,
            }
            for task in self._tasks
            if task.status != "success"
        ]
        descriptor, raw_temp = tempfile.mkstemp(
            prefix="queue-",
            suffix=".tmp",
            dir=self.storage_path.parent,
        )
        temp_path = Path(raw_temp)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
                json.dump(payload, output, ensure_ascii=False, indent=2)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temp_path, self.storage_path)
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise

    def _load(self) -> None:
        if not self.storage_path or not self.storage_path.is_file():
            return
        try:
            raw_tasks = json.loads(self.storage_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw_tasks, list):
            return
        loaded: list[QueueTask] = []
        removed_completed = False
        for raw in raw_tasks[-MAX_SAVED_TASKS:]:
            if not isinstance(raw, dict):
                continue
            try:
                options = _options_from_dict(dict(raw.get("options") or {}))
                cookie_source = raw.get("cookie_source")
                if cookie_source not in COOKIE_SOURCES:
                    continue
                status = str(raw.get("status") or "pending")
                if status not in QUEUE_STATUSES:
                    continue
                if status == "success":
                    removed_completed = True
                    continue
                if status in {"running", "waiting_retry"}:
                    status = "pending"
                progress = raw.get("progress")
                if status == "pending":
                    progress = None
                loaded.append(
                    QueueTask(
                        id=str(raw.get("id") or uuid4().hex),
                        options=options,
                        cookie_source=cookie_source,
                        title=str(raw.get("title") or options.url),
                        status=status,
                        progress=progress,
                        error=str(raw.get("error") or ""),
                        output_files=tuple(
                            str(path) for path in raw.get("output_files") or []
                        ),
                        attempts=max(0, int(raw.get("attempts", 0))),
                        created_at=str(raw.get("created_at") or _now_text()),
                    )
                )
            except (OptionValidationError, TypeError, ValueError):
                continue
        self._tasks = loaded
        if removed_completed:
            self._save()
