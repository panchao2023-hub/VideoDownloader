from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    id: int
    url: str
    title: str
    status: str
    output_dir: str
    output_files: tuple[str, ...]
    media_kind: str
    output_format: str
    error: str
    completed_at: str


class HistoryStore:
    """Persistent download results. Cookie and account data are never stored."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def add(
        self,
        *,
        url: str,
        title: str,
        status: str,
        output_dir: Path,
        output_files: tuple[str, ...] = (),
        media_kind: str = "video",
        output_format: str = "mp4",
        error: str = "",
    ) -> int:
        if status not in {"success", "failed", "cancelled"}:
            raise ValueError("历史记录状态无效。")
        completed_at = datetime.now(UTC).isoformat(timespec="seconds")
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO download_history (
                    url, title, status, output_dir, output_files,
                    media_kind, output_format, error, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    url,
                    title.strip() or url,
                    status,
                    str(output_dir),
                    json.dumps(list(output_files), ensure_ascii=False),
                    media_kind,
                    output_format,
                    error.strip(),
                    completed_at,
                ),
            )
            entry_id = int(cursor.lastrowid)
            if status == "success":
                connection.execute(
                    """
                    DELETE FROM download_history
                    WHERE status = 'failed' AND url = ? AND id < ?
                    """,
                    (url, entry_id),
                )
            connection.execute(
                """
                DELETE FROM download_history
                WHERE id NOT IN (
                    SELECT id FROM download_history ORDER BY id DESC LIMIT 2000
                )
                """
            )
            return entry_id

    def latest_output_files(self, url: str) -> tuple[str, ...]:
        """Return output_files from the latest successful download of `url`, if any."""

        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT output_files
                FROM download_history
                WHERE url = ? AND status = 'success' AND output_files != '[]'
                ORDER BY id DESC
                LIMIT 1
                """,
                (url,),
            ).fetchone()
        if not row:
            return ()
        try:
            return tuple(str(path) for path in json.loads(str(row[0])))
        except (TypeError, ValueError):
            return ()

    def list(self, search: str = "", limit: int = 500) -> tuple[HistoryEntry, ...]:
        safe_limit = max(1, min(2000, int(limit)))
        query = """
            SELECT id, url, title, status, output_dir, output_files,
                   media_kind, output_format, error, completed_at
            FROM download_history
        """
        parameters: list[object] = []
        cleaned = search.strip()
        if cleaned:
            escaped = (
                cleaned.replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            query += (
                " WHERE title LIKE ? ESCAPE '\\'"
                " OR url LIKE ? ESCAPE '\\'"
                " OR output_dir LIKE ? ESCAPE '\\'"
            )
            pattern = f"%{escaped}%"
            parameters.extend((pattern, pattern, pattern))
        query += " ORDER BY id DESC LIMIT ?"
        parameters.append(safe_limit)
        with self._connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return tuple(self._entry_from_row(row) for row in rows)

    def remove(self, entry_id: int) -> None:
        with self._connection() as connection:
            connection.execute("DELETE FROM download_history WHERE id = ?", (entry_id,))

    def clear(self) -> None:
        with self._connection() as connection:
            connection.execute("DELETE FROM download_history")

    def _initialize(self) -> None:
        with self._connection(enable_wal=True) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS download_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    output_dir TEXT NOT NULL,
                    output_files TEXT NOT NULL,
                    media_kind TEXT NOT NULL,
                    output_format TEXT NOT NULL,
                    error TEXT NOT NULL,
                    completed_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_history_url_status
                ON download_history (url, status)
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_history_completed_at
                ON download_history (completed_at DESC)
                """
            )
            self._remove_superseded_failures(connection)

    @staticmethod
    def _remove_superseded_failures(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            DELETE FROM download_history
            WHERE status = 'failed'
              AND EXISTS (
                  SELECT 1
                  FROM download_history AS successful
                  WHERE successful.url = download_history.url
                    AND successful.status = 'success'
                    AND successful.id > download_history.id
              )
            """
        )

    def _connect(self, *, enable_wal: bool = False) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=5)
        if enable_wal:
            connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        return connection

    @contextmanager
    def _connection(self, *, enable_wal: bool = False):
        connection = self._connect(enable_wal=enable_wal)
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    @staticmethod
    def _entry_from_row(row: tuple[Any, ...]) -> HistoryEntry:
        try:
            output_files = tuple(str(path) for path in json.loads(str(row[5])))
        except (TypeError, ValueError):
            output_files = ()
        return HistoryEntry(
            id=int(row[0]),
            url=str(row[1]),
            title=str(row[2]),
            status=str(row[3]),
            output_dir=str(row[4]),
            output_files=output_files,
            media_kind=str(row[6]),
            output_format=str(row[7]),
            error=str(row[8]),
            completed_at=str(row[9]),
        )
