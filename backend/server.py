"""FastAPI server for the Bilibili English dubbing backend."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import __version__, bili, config, danmaku, settings
from .jobs import JobManager, public_job


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    app.state.manager = JobManager()
    yield


app = FastAPI(title="Bili English Dub", version=__version__, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition"],
)


@app.middleware("http")
async def private_network_headers(request: Request, call_next):
    response = await call_next(request)
    # Chrome Private Network Access preflight for a page calling loopback.
    if request.headers.get("access-control-request-private-network") == "true":
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


class JobRequest(BaseModel):
    url: str | None = None
    bvid: str | None = None
    page: int | None = Field(default=None, ge=1)
    start: float = Field(default=0.0, ge=0.0)
    duration: float | None = Field(default=None, gt=0.0, le=config.MAX_CLIP_SECONDS)
    cookies: Any = None
    force: bool = False
    title: str | None = None
    source_lang: str | None = None
    stream: bool = False


def _manager(request: Request) -> JobManager:
    return request.app.state.manager


@app.get("/")
async def root():
    return {
        "name": "Bili English Dub backend",
        "version": __version__,
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health")
async def health(request: Request):
    manager = _manager(request)
    files = config.model_files_present()
    return {
        "ok": True,
        "name": "bili-en-dub",
        "version": __version__,
        "host": config.API_HOST,
        "port": config.API_PORT,
        "models": files,
        "gpu": config.gpu_description(),
        "requestedDevice": config.requested_device(),
        "requestedTtsBackend": config.requested_tts_backend(),
        "streaming": {
            "firstTargetSeconds": config.STREAM_FIRST_TARGET,
            "targetSeconds": config.STREAM_TARGET,
            "enginePreference": "Chatterbox Turbo (English, ~0.5x realtime on RTX 3060)",
        },
        "activeJobId": manager.active_job_id(),
        "queueDepth": manager.queue_depth(),
        "warmup": manager.warmup_status(),
        "capabilities": {
            "bilibili": "public normal videos via public web API",
            "previewDefaultSeconds": config.PREVIEW_DEFAULT_SECONDS,
            "maxClipSeconds": config.MAX_CLIP_SECONDS,
        },
    }


@app.get("/api/settings")
async def get_settings():
    return settings.public_settings()


@app.put("/api/settings")
async def put_settings(request: Request):
    try:
        payload = await request.json()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="设置请求必须是 JSON") from exc
    try:
        return settings.update_settings(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/danmaku/translate")
async def translate_danmaku(request: Request):
    try:
        payload = await request.json()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="弹幕翻译请求必须是 JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="弹幕翻译请求必须是 JSON 对象")
    try:
        return danmaku.translate_danmaku(payload.get("texts"), log=print)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502, detail="弹幕翻译失败：" + str(exc)[:220]
        ) from exc


@app.post("/api/jobs")
async def create_job(payload: JobRequest, request: Request):
    manager = _manager(request)
    bvid = payload.bvid or bili.extract_bvid(payload.url)
    if not bvid:
        raise HTTPException(status_code=400, detail="需要 B 站视频链接（含 BV 号）或 bvid")
    page = payload.page or bili.page_from_url(payload.url) or 1
    req = {
        "url": payload.url,
        "bvid": bvid,
        "page": page,
        "start": float(payload.start or 0.0),
        "duration": payload.duration,
        "title": payload.title,
        "source_lang": payload.source_lang,
        "stream": bool(payload.stream),
    }
    try:
        job = manager.submit(req, payload.cookies, force=bool(payload.force))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return job


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request):
    job = _manager(request).cancel(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


@app.get("/api/jobs")
async def list_jobs(request: Request, limit: int = 20):
    return {"jobs": _manager(request).list(max(1, min(100, limit)))}


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str, request: Request):
    job = _manager(request).get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    return public_job(job)


@app.get("/api/jobs/{job_id}/audio")
async def get_audio(job_id: str, request: Request):
    job = _manager(request).get(job_id)
    if not job or job.get("status") != "done":
        raise HTTPException(status_code=404, detail="英语配音尚未生成")
    path = config.JOBS_DIR / job_id / "dub.m4a"
    if not path.exists():
        raise HTTPException(status_code=404, detail="音频文件不存在")
    return FileResponse(
        str(path),
        media_type="audio/mp4",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@app.get("/api/jobs/{job_id}/blocks/{index}/audio")
async def get_block_audio(job_id: str, index: int, request: Request):
    job = _manager(request).get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    path = config.JOBS_DIR / job_id / "blocks" / f"block_{index:03d}" / "audio.m4a"
    if not path.exists():
        raise HTTPException(status_code=404, detail="该音频块尚未生成")
    return FileResponse(
        str(path),
        media_type="audio/mp4",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@app.get("/api/jobs/{job_id}/subtitles")
async def get_subtitles(job_id: str, request: Request):
    job = _manager(request).get(job_id)
    if not job or not (job.get("result") or {}).get("cues"):
        raise HTTPException(status_code=404, detail="字幕尚未生成")
    path = config.JOBS_DIR / job_id / "en.srt"
    if not path.exists():
        raise HTTPException(status_code=404, detail="字幕文件不存在")
    return FileResponse(
        str(path),
        media_type="text/plain; charset=utf-8",
        filename=f"{job_id}.en.srt",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/jobs/{job_id}/wav")
async def get_wav(job_id: str, request: Request):
    job = _manager(request).get(job_id)
    if not job or job.get("status") != "done":
        raise HTTPException(status_code=404, detail="英语配音尚未生成")
    path = config.JOBS_DIR / job_id / "dub.wav"
    if not path.exists():
        raise HTTPException(status_code=404, detail="WAV 文件不存在")
    return FileResponse(str(path), media_type="audio/wav")


@app.get("/api/jobs/{job_id}/manifest")
async def get_manifest(job_id: str, request: Request):
    job = _manager(request).get(job_id)
    if not job or not job.get("result"):
        raise HTTPException(status_code=404, detail="任务尚未完成")
    return JSONResponse(job.get("result") or {})


if __name__ == "__main__":
    port = int(os.getenv("BILI_DUB_PORT", str(config.API_PORT)))
    uvicorn.run("backend.server:app", host=config.API_HOST, port=port, log_level="info")
