from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_SETTINGS: dict[str, Any] = {
    "max_concurrent": 2,
    "default_mode": "video",
    "default_quality": "best",
    "default_container": "mp4",
    "default_audio_format": "mp3",
    "default_output_template": "%(title)s [%(id)s].%(ext)s",
    "default_subfolder": "",
    "rate_limit": "",
    "embed_metadata": True,
    "embed_thumbnail": True,
    "subtitles": False,
    "subtitle_langs": "en.*,en",
    "sponsorblock_remove": False,
    "restrict_filenames": False,
    "no_playlist": True,
}

JOB_COLUMNS = (
    "id",
    "url",
    "title",
    "uploader",
    "duration",
    "thumbnail",
    "extractor",
    "status",
    "priority",
    "mode",
    "quality",
    "container",
    "custom_format",
    "subtitles",
    "embed_thumbnail",
    "embed_metadata",
    "sponsorblock_remove",
    "no_playlist",
    "playlist_items",
    "subfolder",
    "output_template",
    "progress",
    "speed",
    "eta",
    "downloaded_bytes",
    "total_bytes",
    "file_path",
    "file_size",
    "error",
    "log_tail",
    "created_at",
    "started_at",
    "finished_at",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, db_path: Path, default_max_concurrent: int = 2, default_template: str = "%(title)s [%(id)s].%(ext)s"):
        self.db_path = db_path
        self._lock = threading.RLock()
        self._default_max_concurrent = default_max_concurrent
        self._default_template = default_template
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    title TEXT,
                    uploader TEXT,
                    duration REAL,
                    thumbnail TEXT,
                    extractor TEXT,
                    status TEXT NOT NULL DEFAULT 'queued',
                    priority INTEGER NOT NULL DEFAULT 0,
                    mode TEXT NOT NULL DEFAULT 'video',
                    quality TEXT NOT NULL DEFAULT 'best',
                    container TEXT NOT NULL DEFAULT 'mp4',
                    custom_format TEXT,
                    subtitles INTEGER NOT NULL DEFAULT 0,
                    embed_thumbnail INTEGER NOT NULL DEFAULT 1,
                    embed_metadata INTEGER NOT NULL DEFAULT 1,
                    sponsorblock_remove INTEGER NOT NULL DEFAULT 0,
                    no_playlist INTEGER NOT NULL DEFAULT 1,
                    playlist_items TEXT,
                    subfolder TEXT NOT NULL DEFAULT '',
                    output_template TEXT,
                    progress REAL NOT NULL DEFAULT 0.0,
                    speed TEXT,
                    eta TEXT,
                    downloaded_bytes INTEGER,
                    total_bytes INTEGER,
                    file_path TEXT,
                    file_size INTEGER,
                    error TEXT,
                    log_tail TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_status_priority ON jobs (status, priority DESC, created_at ASC)"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            defaults = dict(DEFAULT_SETTINGS)
            defaults["max_concurrent"] = self._default_max_concurrent
            defaults["default_output_template"] = self._default_template
            for k, v in defaults.items():
                self._conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (k, json.dumps(v)),
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _row_to_job(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        for bool_col in ("subtitles", "embed_thumbnail", "embed_metadata", "sponsorblock_remove", "no_playlist"):
            item[bool_col] = bool(item[bool_col])
        try:
            item["log_tail"] = json.loads(item["log_tail"]) if item["log_tail"] else []
        except (TypeError, json.JSONDecodeError):
            item["log_tail"] = []
        return item

    def create_job(self, data: dict[str, Any]) -> dict[str, Any]:
        job_id = str(uuid.uuid4())
        now = utc_now_iso()
        record = {
            "id": job_id,
            "url": data["url"],
            "title": data.get("title"),
            "uploader": data.get("uploader"),
            "duration": data.get("duration"),
            "thumbnail": data.get("thumbnail"),
            "extractor": data.get("extractor"),
            "status": "queued",
            "priority": int(data.get("priority", 0)),
            "mode": data.get("mode", "video"),
            "quality": data.get("quality", "best"),
            "container": data.get("container", "mp4"),
            "custom_format": data.get("custom_format"),
            "subtitles": 1 if data.get("subtitles") else 0,
            "embed_thumbnail": 1 if data.get("embed_thumbnail", True) else 0,
            "embed_metadata": 1 if data.get("embed_metadata", True) else 0,
            "sponsorblock_remove": 1 if data.get("sponsorblock_remove") else 0,
            "no_playlist": 1 if data.get("no_playlist", True) else 0,
            "playlist_items": data.get("playlist_items"),
            "subfolder": data.get("subfolder", "") or "",
            "output_template": data.get("output_template"),
            "progress": 0.0,
            "speed": None,
            "eta": None,
            "downloaded_bytes": None,
            "total_bytes": None,
            "file_path": None,
            "file_size": None,
            "error": None,
            "log_tail": "[]",
            "created_at": now,
            "started_at": None,
            "finished_at": None,
        }
        placeholders = ", ".join("?" for _ in JOB_COLUMNS)
        cols = ", ".join(JOB_COLUMNS)
        values = [record[col] for col in JOB_COLUMNS]
        with self._lock:
            self._conn.execute(f"INSERT INTO jobs ({cols}) VALUES ({placeholders})", values)
            self._conn.commit()
        return self.get_job(job_id)  # type: ignore[return-value]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._row_to_job(row) if row else None

    def list_jobs(self, status: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            if status and status != "all":
                if status == "active":
                    rows = self._conn.execute(
                        "SELECT * FROM jobs WHERE status IN ('downloading', 'processing') ORDER BY started_at DESC, created_at DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                else:
                    rows = self._conn.execute(
                        "SELECT * FROM jobs WHERE status = ? ORDER BY priority DESC, created_at DESC LIMIT ?",
                        (status, limit),
                    ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM jobs
                    ORDER BY
                        CASE status
                            WHEN 'downloading' THEN 0
                            WHEN 'processing' THEN 1
                            WHEN 'queued' THEN 2
                            WHEN 'failed' THEN 3
                            WHEN 'cancelled' THEN 4
                            WHEN 'completed' THEN 5
                            ELSE 6
                        END ASC,
                        priority DESC,
                        created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [self._row_to_job(r) for r in rows]

    def next_queued_job(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM jobs
                WHERE status = 'queued'
                ORDER BY priority DESC, created_at ASC
                LIMIT 1
                """
            ).fetchone()
            return self._row_to_job(row) if row else None

    def max_priority(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COALESCE(MAX(priority), 0) AS mp FROM jobs").fetchone()
            return int(row["mp"]) if row else 0

    def update_job(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return self.get_job(job_id)
        allowed = set(JOB_COLUMNS) - {"id", "created_at"}
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k in ("subtitles", "embed_thumbnail", "embed_metadata", "sponsorblock_remove", "no_playlist"):
                updates[k] = 1 if v else 0
            elif k == "log_tail" and isinstance(v, list):
                updates[k] = json.dumps(v)
            else:
                updates[k] = v
        if not updates:
            return self.get_job(job_id)
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        params = list(updates.values()) + [job_id]
        with self._lock:
            self._conn.execute(f"UPDATE jobs SET {set_clause} WHERE id = ?", params)
            self._conn.commit()
        return self.get_job(job_id)

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def clear_completed(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM jobs WHERE status = 'completed'")
            self._conn.commit()
            return cur.rowcount

    def reset_interrupted_jobs(self) -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE jobs
                SET status = 'queued', progress = 0.0, speed = NULL, eta = NULL,
                    started_at = NULL, error = 'Re-queued after container restart'
                WHERE status IN ('downloading', 'processing')
                """
            )
            self._conn.commit()
            return cur.rowcount

    def stats(self) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM jobs GROUP BY status"
            ).fetchall()
            counts = {r["status"]: int(r["cnt"]) for r in rows}
            return {
                "total": sum(counts.values()),
                "queued": counts.get("queued", 0),
                "active": counts.get("downloading", 0) + counts.get("processing", 0),
                "downloading": counts.get("downloading", 0),
                "processing": counts.get("processing", 0),
                "completed": counts.get("completed", 0),
                "failed": counts.get("failed", 0),
                "cancelled": counts.get("cancelled", 0),
            }

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
            result = dict(DEFAULT_SETTINGS)
            for row in rows:
                try:
                    result[row["key"]] = json.loads(row["value"])
                except json.JSONDecodeError:
                    result[row["key"]] = row["value"]
            return result

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            for k, v in patch.items():
                if k not in DEFAULT_SETTINGS:
                    continue
                self._conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                    (k, json.dumps(v)),
                )
            self._conn.commit()
        return self.get_settings()
