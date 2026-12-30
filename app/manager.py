from __future__ import annotations

import asyncio
import json
from collections import deque
from pathlib import Path
from typing import Any

from app.config import Config
from app.db import Database, utc_now_iso
from app.ytdlp_service import (
    FINAL_PATH_PREFIX,
    TITLE_PREFIX,
    build_ytdlp_command,
    parse_progress_line,
)


class EventBroker:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[str]] = set()

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subscribers.discard(q)

    def publish(self, event: str, payload: dict[str, Any]) -> None:
        message = f"event: {event}\ndata: {json.dumps(payload)}\n\n"
        dead: list[asyncio.Queue[str]] = []
        for q in self._subscribers:
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)


class DownloadManager:
    def __init__(self, config: Config, db: Database, broker: EventBroker) -> None:
        self.config = config
        self.db = db
        self.broker = broker
        self._active_tasks: dict[str, asyncio.Task[None]] = {}
        self._active_procs: dict[str, asyncio.subprocess.Process] = {}
        self._cancelled: set[str] = set()
        self._wakeup = asyncio.Event()
        self._running = False
        self._dispatcher_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self.db.reset_interrupted_jobs()
        self._running = True
        self._dispatcher_task = asyncio.create_task(self._dispatcher_loop())
        self.notify()

    async def stop(self) -> None:
        self._running = False
        self._wakeup.set()
        for job_id, proc in list(self._active_procs.items()):
            self._cancelled.add(job_id)
            if proc.returncode is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
        if self._dispatcher_task:
            self._dispatcher_task.cancel()
            try:
                await self._dispatcher_task
            except asyncio.CancelledError:
                pass
        for task in list(self._active_tasks.values()):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    def notify(self) -> None:
        self._wakeup.set()

    def broadcast_state(self, event: str = "state") -> None:
        self.broker.publish(
            event,
            {
                "stats": self.db.stats(),
                "jobs": self.db.list_jobs(limit=200),
            },
        )

    def broadcast_job(self, job: dict[str, Any]) -> None:
        self.broker.publish("job", {"job": job, "stats": self.db.stats()})

    async def _dispatcher_loop(self) -> None:
        while self._running:
            try:
                settings = self.db.get_settings()
                max_conc = max(1, min(8, int(settings.get("max_concurrent") or self.config.max_concurrent)))

                # Prune finished tasks
                done_ids = [jid for jid, t in self._active_tasks.items() if t.done()]
                for jid in done_ids:
                    self._active_tasks.pop(jid, None)

                while len(self._active_tasks) < max_conc:
                    next_job = self.db.next_queued_job()
                    if not next_job:
                        break
                    jid = next_job["id"]
                    if jid in self._active_tasks:
                        break
                    self.db.update_job(
                        jid,
                        status="downloading",
                        started_at=utc_now_iso(),
                        finished_at=None,
                        error=None,
                        progress=0.0,
                        speed=None,
                        eta=None,
                    )
                    updated = self.db.get_job(jid)
                    if updated:
                        self.broadcast_job(updated)
                    task = asyncio.create_task(self._run_job(jid))
                    self._active_tasks[jid] = task

                self._wakeup.clear()
                try:
                    await asyncio.wait_for(self._wakeup.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    pass
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(1.0)

    async def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        job = self.db.get_job(job_id)
        if not job:
            return None
        self._cancelled.add(job_id)
        if job["status"] == "queued":
            updated = self.db.update_job(
                job_id,
                status="cancelled",
                finished_at=utc_now_iso(),
                speed=None,
                eta=None,
            )
            if updated:
                self.broadcast_job(updated)
            self.notify()
            return updated

        proc = self._active_procs.get(job_id)
        if proc and proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        updated = self.db.update_job(
            job_id,
            status="cancelled",
            finished_at=utc_now_iso(),
            speed=None,
            eta=None,
        )
        if updated:
            self.broadcast_job(updated)
        self.notify()
        return updated

    async def _run_job(self, job_id: str) -> None:
        self._cancelled.discard(job_id)
        job = self.db.get_job(job_id)
        if not job:
            return
        settings = self.db.get_settings()
        logs: deque[str] = deque(job.get("log_tail") or [], maxlen=self.config.max_log_lines)
        final_file_path: str | None = None
        last_error: str | None = None
        last_broadcast = 0.0
        loop = asyncio.get_running_loop()

        try:
            cmd = build_ytdlp_command(job, settings, self.config.download_dir, self.config.cookies_path)
            logs.append(f"$ {' '.join(cmd)}")
            self.db.update_job(job_id, log_tail=list(logs))

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            self._active_procs[job_id] = proc

            assert proc.stdout is not None
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    continue

                if line.startswith(TITLE_PREFIX):
                    detected_title = line[len(TITLE_PREFIX) :].strip()
                    if detected_title and detected_title != "NA":
                        updated = self.db.update_job(job_id, title=detected_title)
                        if updated:
                            self.broadcast_job(updated)
                    continue

                if line.startswith(FINAL_PATH_PREFIX):
                    candidate = line[len(FINAL_PATH_PREFIX) :].strip()
                    if candidate and candidate != "NA":
                        final_file_path = candidate
                        logs.append(f"Saved: {candidate}")
                    continue

                prog = parse_progress_line(line)
                if prog is not None:
                    fields: dict[str, Any] = {}
                    if prog["progress"] is not None:
                        fields["progress"] = prog["progress"]
                    if prog["downloaded_bytes"] is not None:
                        fields["downloaded_bytes"] = prog["downloaded_bytes"]
                    if prog["total_bytes"] is not None:
                        fields["total_bytes"] = prog["total_bytes"]
                    fields["speed"] = prog["speed"]
                    fields["eta"] = prog["eta"]
                    if prog["status"] == "finished":
                        fields["status"] = "processing"
                        fields["progress"] = 100.0
                        fields["speed"] = None
                        fields["eta"] = None
                    updated = self.db.update_job(job_id, **fields)
                    now_ts = loop.time()
                    if updated and (prog["status"] == "finished" or now_ts - last_broadcast >= 0.35):
                        last_broadcast = now_ts
                        self.broadcast_job(updated)
                    continue

                # Regular yt-dlp output line
                logs.append(line)
                if line.startswith("[Merger]") or line.startswith("[ExtractAudio]") or line.startswith("[EmbedSubtitle]") or line.startswith("[Metadata]") or line.startswith("[EmbedThumbnail]"):
                    updated = self.db.update_job(job_id, status="processing", speed=None, eta=None, log_tail=list(logs))
                    if updated:
                        self.broadcast_job(updated)
                elif "ERROR:" in line:
                    last_error = line
                    self.db.update_job(job_id, log_tail=list(logs))
                else:
                    now_ts = loop.time()
                    if now_ts - last_broadcast >= 0.5:
                        last_broadcast = now_ts
                        updated = self.db.update_job(job_id, log_tail=list(logs))
                        if updated:
                            self.broadcast_job(updated)

            rc = await proc.wait()

            if job_id in self._cancelled:
                updated = self.db.update_job(
                    job_id,
                    status="cancelled",
                    speed=None,
                    eta=None,
                    finished_at=utc_now_iso(),
                    log_tail=list(logs),
                )
            elif rc == 0:
                rel_path: str | None = None
                file_size: int | None = None
                if final_file_path:
                    fp = Path(final_file_path).resolve()
                    dl_root = self.config.download_dir.resolve()
                    if fp.is_file():
                        file_size = fp.stat().st_size
                    if fp.is_relative_to(dl_root):
                        rel_path = fp.relative_to(dl_root).as_posix()
                    else:
                        rel_path = fp.name
                updated = self.db.update_job(
                    job_id,
                    status="completed",
                    progress=100.0,
                    speed=None,
                    eta=None,
                    file_path=rel_path,
                    file_size=file_size,
                    error=None,
                    finished_at=utc_now_iso(),
                    log_tail=list(logs),
                )
            else:
                err_msg = last_error or f"yt-dlp exited with code {rc}."
                updated = self.db.update_job(
                    job_id,
                    status="failed",
                    speed=None,
                    eta=None,
                    error=err_msg,
                    finished_at=utc_now_iso(),
                    log_tail=list(logs),
                )
            if updated:
                self.broadcast_job(updated)
        except asyncio.CancelledError:
            updated = self.db.update_job(
                job_id,
                status="cancelled",
                speed=None,
                eta=None,
                finished_at=utc_now_iso(),
                log_tail=list(logs),
            )
            if updated:
                self.broadcast_job(updated)
            raise
        except Exception as exc:
            logs.append(f"ERROR: {exc}")
            updated = self.db.update_job(
                job_id,
                status="failed",
                speed=None,
                eta=None,
                error=str(exc),
                finished_at=utc_now_iso(),
                log_tail=list(logs),
            )
            if updated:
                self.broadcast_job(updated)
        finally:
            self._active_procs.pop(job_id, None)
            self._cancelled.discard(job_id)
            self.notify()
