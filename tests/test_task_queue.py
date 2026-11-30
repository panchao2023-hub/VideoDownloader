import json
from pathlib import Path

from video_downloader.models import DownloadOptions
from video_downloader.task_queue import DownloadQueue


def make_options(tmp_path: Path, url: str = "https://example.com/video") -> DownloadOptions:
    return DownloadOptions(url=url, output_dir=tmp_path)


def test_queue_persists_safe_task_data_without_cookie_files(tmp_path: Path) -> None:
    storage = tmp_path / "queue.json"
    queue = DownloadQueue(storage)
    task = queue.add(
        make_options(tmp_path),
        cookie_source="builtin",
        title="示例视频",
    )
    queue.mark_running(task.id)

    restored = DownloadQueue(storage)
    loaded = restored.get(task.id)

    assert loaded is not None
    assert loaded.status == "pending"
    assert loaded.progress is None
    assert loaded.cookie_source == "builtin"
    assert loaded.options.cookie_file is None
    assert loaded.options.cookie_browser is None
    assert "cookie_file" not in storage.read_text(encoding="utf-8")


def test_queue_lifecycle_retry_and_clear(tmp_path: Path) -> None:
    queue = DownloadQueue(tmp_path / "queue.json")
    first = queue.add(make_options(tmp_path, "https://example.com/1"), cookie_source=None)
    second = queue.add(make_options(tmp_path, "https://example.com/2"), cookie_source="edge")

    assert queue.next_pending() == first
    running = queue.mark_running(first.id)
    assert running is not None and running.attempts == 1
    queue.update_progress(first.id, 42.5)
    assert queue.get(first.id).progress == 42.5  # type: ignore[union-attr]
    queue.mark_waiting_retry(first.id, "temporary network error")
    queue.release_retry(first.id)
    queue.mark_running(first.id)
    queue.mark_success(first.id, (r"C:\Downloads\one.mp4",))
    completed = queue.get(first.id)
    assert completed is not None
    assert completed.status == "success"
    assert completed.progress == 100.0
    assert completed.output_files == (r"C:\Downloads\one.mp4",)

    queue.mark_running(second.id)
    queue.mark_failed(second.id, "failed")
    assert queue.retry(second.id)
    assert queue.get(second.id).status == "pending"  # type: ignore[union-attr]
    assert queue.get(second.id).attempts == 0  # type: ignore[union-attr]

    queue.mark_running(second.id)
    queue.mark_cancelled(second.id)
    queue.clear_finished()
    assert queue.tasks == ()


def test_completed_tasks_from_older_queue_files_are_removed_on_load(tmp_path: Path) -> None:
    storage = tmp_path / "queue.json"
    queue = DownloadQueue(storage)
    task = queue.add(make_options(tmp_path), cookie_source=None)
    payload = json.loads(storage.read_text(encoding="utf-8"))
    payload[0]["status"] = "success"
    payload[0]["progress"] = 100.0
    storage.write_text(json.dumps(payload), encoding="utf-8")

    restored = DownloadQueue(storage)

    assert restored.get(task.id) is None
    assert restored.tasks == ()
    assert json.loads(storage.read_text(encoding="utf-8")) == []


def test_queue_persists_proxy_and_emits_targeted_title_signal(tmp_path: Path) -> None:
    storage = tmp_path / "queue.json"
    queue = DownloadQueue(storage)
    options = DownloadOptions(
        url="https://example.com/video",
        output_dir=tmp_path,
        proxy="http://127.0.0.1:7890/",
    )
    task = queue.add(options, cookie_source="file", title="https://example.com/video")

    full_changes: list[int] = []
    title_changes: list[tuple[str, str]] = []
    queue.changed.connect(lambda: full_changes.append(1))
    queue.task_title_changed.connect(lambda tid, title: title_changes.append((tid, title)))

    queue.update_title(task.id, "回填后的真实标题")
    assert full_changes == []
    assert title_changes == [(task.id, "回填后的真实标题")]

    restored = DownloadQueue(storage)
    reloaded = restored.get(task.id)
    assert reloaded is not None
    assert reloaded.title == "回填后的真实标题"
    assert reloaded.cookie_source == "file"
    assert reloaded.options.proxy == "http://127.0.0.1:7890"
