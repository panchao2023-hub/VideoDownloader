import sqlite3
from contextlib import closing

from video_downloader.history import HistoryStore


def test_history_records_searches_and_removes_results(tmp_path) -> None:
    store = HistoryStore(tmp_path / "history.sqlite3")
    first_id = store.add(
        url="https://example.com/video/1",
        title="测试视频",
        status="success",
        output_dir=tmp_path,
        output_files=(str(tmp_path / "测试视频.mp4"),),
        media_kind="video",
        output_format="mp4",
    )
    store.add(
        url="https://example.com/video/2",
        title="另一个任务",
        status="failed",
        output_dir=tmp_path,
        error="network error",
    )

    assert len(store.list()) == 2
    results = store.list("测试")
    assert len(results) == 1
    assert results[0].output_files == (str(tmp_path / "测试视频.mp4"),)
    assert not hasattr(results[0], "cookie")

    store.remove(first_id)
    assert not store.list("测试")
    store.clear()
    assert store.list() == ()


def test_success_removes_earlier_failure_for_same_url(tmp_path) -> None:
    store = HistoryStore(tmp_path / "history.sqlite3")
    url = "https://example.com/video/retried"
    store.add(
        url=url,
        title="第一次尝试",
        status="failed",
        output_dir=tmp_path,
        error="temporary error",
    )
    store.add(
        url="https://example.com/video/other",
        title="其他失败任务",
        status="failed",
        output_dir=tmp_path,
    )
    store.add(
        url=url,
        title="重试成功",
        status="success",
        output_dir=tmp_path,
    )

    entries = store.list()
    assert [(entry.url, entry.status) for entry in entries] == [
        (url, "success"),
        ("https://example.com/video/other", "failed"),
    ]


def test_existing_superseded_failures_are_cleaned_on_startup(tmp_path) -> None:
    database = tmp_path / "history.sqlite3"
    HistoryStore(database)
    url = "https://example.com/video/existing"
    with closing(sqlite3.connect(database)) as connection, connection:
        values = (url, "旧记录", str(tmp_path), "[]", "video", "mp4", "")
        connection.execute(
            """
            INSERT INTO download_history (
                url, title, status, output_dir, output_files,
                media_kind, output_format, error, completed_at
            ) VALUES (?, ?, 'failed', ?, ?, ?, ?, ?, '2026-01-01T00:00:00+00:00')
            """,
            values,
        )
        connection.execute(
            """
            INSERT INTO download_history (
                url, title, status, output_dir, output_files,
                media_kind, output_format, error, completed_at
            ) VALUES (?, ?, 'success', ?, ?, ?, ?, ?, '2026-01-01T00:01:00+00:00')
            """,
            values,
        )

    restored = HistoryStore(database)
    assert [entry.status for entry in restored.list()] == ["success"]


def test_latest_output_files_returns_most_recent_nonempty_success(tmp_path) -> None:
    store = HistoryStore(tmp_path / "history.sqlite3")
    url = "https://example.com/video/reused"
    assert store.latest_output_files(url) == ()

    first_file = str(tmp_path / "first.mp4")
    second_file = str(tmp_path / "second.mp4")
    store.add(
        url=url,
        title="第一次保存",
        status="success",
        output_dir=tmp_path,
        output_files=(first_file,),
    )
    store.add(
        url=url,
        title="第二次保存",
        status="success",
        output_dir=tmp_path,
        output_files=(second_file,),
    )
    store.add(
        url=url,
        title="空文件记录",
        status="success",
        output_dir=tmp_path,
        output_files=(),
    )

    assert store.latest_output_files(url) == (second_file,)


def test_history_search_escapes_sqlite_like_wildcards(tmp_path) -> None:
    store = HistoryStore(tmp_path / "history.sqlite3")
    store.add(
        url="https://example.com/v1",
        title="100%_真实匹配",
        status="success",
        output_dir=tmp_path,
    )
    store.add(
        url="https://example.com/v2",
        title="1000X误匹配候选",
        status="success",
        output_dir=tmp_path,
    )

    percent_results = store.list("100%")
    assert [entry.title for entry in percent_results] == ["100%_真实匹配"]

    underscore_results = store.list("%_真实")
    assert [entry.title for entry in underscore_results] == ["100%_真实匹配"]
