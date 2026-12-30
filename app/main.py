from __future__ import annotations

import asyncio
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import APP_VERSION
from app.config import Config, load_config
from app.db import Database
from app.manager import DownloadManager, EventBroker
from app.ytdlp_service import (
    AUDIO_FORMATS,
    VIDEO_CONTAINERS,
    get_tool_status,
    probe_url,
    safe_resolve_in_dir,
    sanitize_subfolder,
    validate_url,
)

STATIC_DIR = Path(__file__).parent / "static"


class ProbeRequest(BaseModel):
    url: str


class JobCreateRequest(BaseModel):
    url: str | None = None
    urls: list[str] | None = None
    title: str | None = None
    uploader: str | None = None
    duration: float | None = None
    thumbnail: str | None = None
    extractor: str | None = None
    mode: str = "video"
    quality: str = "best"
    container: str | None = None
    custom_format: str | None = None
    subtitles: bool | None = None
    embed_thumbnail: bool | None = None
    embed_metadata: bool | None = None
    sponsorblock_remove: bool | None = None
    no_playlist: bool | None = None
    playlist_items: str | None = None
    subfolder: str | None = None
    output_template: str | None = None


class SettingsUpdateRequest(BaseModel):
    max_concurrent: int | None = Field(default=None, ge=1, le=8)
    default_mode: str | None = None
    default_quality: str | None = None
    default_container: str | None = None
    default_audio_format: str | None = None
    default_output_template: str | None = None
    default_subfolder: str | None = None
    rate_limit: str | None = None
    embed_metadata: bool | None = None
    embed_thumbnail: bool | None = None
    subtitles: bool | None = None
    subtitle_langs: str | None = None
    sponsorblock_remove: bool | None = None
    restrict_filenames: bool | None = None
    no_playlist: bool | None = None


def create_app(config: Config | None = None) -> FastAPI:
    cfg = config or load_config()
    cfg.download_dir.mkdir(parents=True, exist_ok=True)
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(
        cfg.db_path,
        default_max_concurrent=cfg.max_concurrent,
        default_template=cfg.default_output_template,
    )
    broker = EventBroker()
    manager = DownloadManager(cfg, db, broker)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await manager.start()
        try:
            yield
        finally:
            await manager.stop()
            db.close()

    app = FastAPI(title="yt-dlp Web", version=APP_VERSION, lifespan=lifespan)
    app.state.config = cfg
    app.state.db = db
    app.state.manager = manager
    app.state.broker = broker

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        tools = get_tool_status()
        return {
            "status": "ok",
            "version": APP_VERSION,
            "download_dir": str(cfg.download_dir),
            "cookies_configured": cfg.cookies_path.is_file() and cfg.cookies_path.stat().st_size > 0,
            **tools,
        }

    @app.post("/api/probe")
    async def api_probe(req: ProbeRequest) -> dict[str, Any]:
        try:
            return await probe_url(req.url, cfg.cookies_path, timeout=cfg.probe_timeout)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/jobs")
    async def list_jobs(status: str = Query(default="all")) -> dict[str, Any]:
        return {
            "stats": db.stats(),
            "jobs": db.list_jobs(status=status),
        }

    @app.post("/api/jobs", status_code=201)
    async def create_jobs(req: JobCreateRequest) -> dict[str, Any]:
        settings = db.get_settings()
        raw_urls: list[str] = []
        if req.urls:
            raw_urls.extend(req.urls)
        elif req.url:
            raw_urls.append(req.url)
        cleaned_urls: list[str] = []
        for u in raw_urls:
            u = (u or "").strip()
            if not u:
                continue
            try:
                cleaned_urls.append(validate_url(u))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid URL ({u}): {exc}") from exc

        if not cleaned_urls:
            raise HTTPException(status_code=400, detail="Provide at least one valid http(s) URL.")

        mode = (req.mode or settings.get("default_mode") or "video").lower()
        if mode not in ("video", "audio", "custom"):
            raise HTTPException(status_code=400, detail="Mode must be video, audio, or custom.")

        if mode == "audio":
            container = (req.container or settings.get("default_audio_format") or "mp3").lower()
            if container not in AUDIO_FORMATS:
                container = "mp3"
        else:
            container = (req.container or settings.get("default_container") or "mp4").lower()
            if container not in VIDEO_CONTAINERS:
                container = "mp4"

        subfolder = req.subfolder if req.subfolder is not None else settings.get("default_subfolder", "")
        try:
            sanitize_subfolder(cfg.download_dir, subfolder)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        is_single = len(cleaned_urls) == 1
        created: list[dict[str, Any]] = []
        for url in cleaned_urls:
            job = db.create_job(
                {
                    "url": url,
                    "title": req.title if is_single else None,
                    "uploader": req.uploader if is_single else None,
                    "duration": req.duration if is_single else None,
                    "thumbnail": req.thumbnail if is_single else None,
                    "extractor": req.extractor if is_single else None,
                    "mode": mode,
                    "quality": req.quality or settings.get("default_quality") or "best",
                    "container": container,
                    "custom_format": req.custom_format if mode == "custom" else None,
                    "subtitles": settings.get("subtitles", False) if req.subtitles is None else req.subtitles,
                    "embed_thumbnail": settings.get("embed_thumbnail", True) if req.embed_thumbnail is None else req.embed_thumbnail,
                    "embed_metadata": settings.get("embed_metadata", True) if req.embed_metadata is None else req.embed_metadata,
                    "sponsorblock_remove": settings.get("sponsorblock_remove", False) if req.sponsorblock_remove is None else req.sponsorblock_remove,
                    "no_playlist": settings.get("no_playlist", True) if req.no_playlist is None else req.no_playlist,
                    "playlist_items": req.playlist_items if is_single else None,
                    "subfolder": subfolder or "",
                    "output_template": req.output_template or None,
                }
            )
            created.append(job)

        manager.notify()
        manager.broadcast_state()
        return {"created": created, "count": len(created), "stats": db.stats()}

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str) -> dict[str, Any]:
        job = db.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        return job

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str) -> dict[str, Any]:
        job = await manager.cancel_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        return job

    @app.post("/api/jobs/{job_id}/retry")
    async def retry_job(job_id: str) -> dict[str, Any]:
        job = db.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        if job["status"] in ("downloading", "processing"):
            raise HTTPException(status_code=409, detail="Job is currently running.")
        updated = db.update_job(
            job_id,
            status="queued",
            progress=0.0,
            speed=None,
            eta=None,
            error=None,
            started_at=None,
            finished_at=None,
            log_tail=[],
        )
        manager.notify()
        if updated:
            manager.broadcast_job(updated)
        return updated or job

    @app.post("/api/jobs/{job_id}/prioritize")
    async def prioritize_job(job_id: str) -> dict[str, Any]:
        job = db.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        next_prio = db.max_priority() + 1
        updated = db.update_job(job_id, priority=next_prio)
        manager.broadcast_state()
        return updated or job

    @app.delete("/api/jobs/{job_id}")
    async def delete_job(job_id: str, delete_file: bool = Query(default=False)) -> dict[str, Any]:
        job = db.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        if job["status"] in ("downloading", "processing"):
            await manager.cancel_job(job_id)
        file_deleted = False
        if delete_file and job.get("file_path"):
            try:
                target = safe_resolve_in_dir(cfg.download_dir, job["file_path"])
                if target.is_file():
                    target.unlink()
                    file_deleted = True
            except ValueError:
                pass
        db.delete_job(job_id)
        manager.broadcast_state()
        return {"deleted": True, "file_deleted": file_deleted}

    @app.post("/api/jobs/clear-completed")
    async def clear_completed() -> dict[str, Any]:
        removed = db.clear_completed()
        manager.broadcast_state()
        return {"removed": removed, "stats": db.stats()}

    @app.get("/api/files")
    async def list_files(q: str = Query(default="")) -> dict[str, Any]:
        dl_root = cfg.download_dir.resolve()
        search = q.strip().lower()
        items: list[dict[str, Any]] = []
        total_size = 0
        for path in dl_root.rglob("*"):
            if not path.is_file():
                continue
            if path.name.endswith(".part") or path.name.endswith(".ytdl"):
                continue
            rel = path.relative_to(dl_root).as_posix()
            if search and search not in rel.lower():
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            mime, _ = mimetypes.guess_type(path.name)
            total_size += stat.st_size
            items.append(
                {
                    "name": path.name,
                    "path": rel,
                    "folder": path.parent.relative_to(dl_root).as_posix() if path.parent != dl_root else "",
                    "size": stat.st_size,
                    "modified": stat.st_mtime,
                    "mime": mime or "application/octet-stream",
                    "ext": path.suffix.lower().lstrip("."),
                }
            )
        items.sort(key=lambda x: x["modified"], reverse=True)
        return {"files": items, "count": len(items), "total_size": total_size}

    @app.get("/api/files/download")
    async def download_file(path: str = Query(...), inline: bool = Query(default=False)):
        try:
            target = safe_resolve_in_dir(cfg.download_dir, path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not target.is_file():
            raise HTTPException(status_code=404, detail="File not found.")
        mime, _ = mimetypes.guess_type(target.name)
        disposition = "inline" if inline else "attachment"
        return FileResponse(
            path=str(target),
            media_type=mime or "application/octet-stream",
            filename=target.name,
            content_disposition_type=disposition,
        )

    @app.delete("/api/files")
    async def delete_file(path: str = Query(...)) -> dict[str, Any]:
        try:
            target = safe_resolve_in_dir(cfg.download_dir, path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not target.is_file():
            raise HTTPException(status_code=404, detail="File not found.")
        target.unlink()
        return {"deleted": True, "path": path}

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        return db.get_settings()

    @app.put("/api/settings")
    async def update_settings(req: SettingsUpdateRequest) -> dict[str, Any]:
        patch = {k: v for k, v in req.model_dump().items() if v is not None}
        if "default_subfolder" in patch:
            try:
                sanitize_subfolder(cfg.download_dir, patch["default_subfolder"])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        updated = db.update_settings(patch)
        manager.notify()
        return updated

    @app.get("/api/cookies/status")
    async def cookies_status() -> dict[str, Any]:
        exists = cfg.cookies_path.is_file() and cfg.cookies_path.stat().st_size > 0
        size = cfg.cookies_path.stat().st_size if exists else 0
        return {"configured": exists, "size": size}

    @app.post("/api/cookies")
    async def upload_cookies(file: UploadFile = File(...)) -> dict[str, Any]:
        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail="Uploaded cookies file is empty.")
        if len(content) > 5 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Cookies file exceeds 5 MB limit.")
        cfg.cookies_path.write_bytes(content)
        return {"configured": True, "size": len(content)}

    @app.delete("/api/cookies")
    async def delete_cookies() -> dict[str, Any]:
        if cfg.cookies_path.is_file():
            cfg.cookies_path.unlink()
        return {"configured": False, "size": 0}

    @app.get("/api/events")
    async def events() -> StreamingResponse:
        q = broker.subscribe()

        async def event_stream():
            try:
                import json

                initial = {
                    "stats": db.stats(),
                    "jobs": db.list_jobs(limit=200),
                }
                yield f"event: state\ndata: {json.dumps(initial)}\n\n"
                while True:
                    try:
                        msg = await asyncio.wait_for(q.get(), timeout=20.0)
                        yield msg
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                broker.unsubscribe(q)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        async def serve_index():
            return FileResponse(str(STATIC_DIR / "index.html"))

    return app


def get_default_app() -> FastAPI:
    return create_app()

