"""Persistent job queue with one GPU-safe worker thread."""

from __future__ import annotations

import json
import hashlib
import queue
import re
import threading
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import bili, config, pipeline, settings, streaming, transcribe, tts


ACTIVE_STATUSES = {
    "queued",
    "resolving",
    "downloading",
    "decoding",
    "transcribing",
    "translating",
    "synthesizing",
    "mixing",
    "preparing",
    "streaming",
}


def settings_fingerprint() -> str:
    """Hash only settings that change generated audio (never API keys)."""
    cfg = settings.load_settings()
    asr = cfg.get("asr") or {}
    tts_cfg = cfg.get("tts") or {}
    translate_cfg = cfg.get("translate") or {}
    relevant = {
        "asr": {
            key: asr.get(key)
            for key in ("provider", "base_url", "model", "fallback_to_local")
        },
        "background_mode": cfg.get("background_mode"),
        "diarization_mode": cfg.get("diarization_mode"),
        "tts": {
            "accent": tts_cfg.get("accent") or "clone",
            "gender": tts_cfg.get("gender") or "female",
        },
        "translate": {
            "provider": translate_cfg.get("provider") or "auto",
            "base_url": str(translate_cfg.get("base_url") or "").strip().rstrip("/"),
            "model": str(translate_cfg.get("model") or "").strip(),
            "fallback_to_edge": translate_cfg.get("fallback_to_edge", True) is not False,
        },
    }
    payload = json.dumps(relevant, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def public_job(job: dict) -> dict:
    """Strip internal diagnostics while keeping the API payload UI-friendly."""
    copy = dict(job)
    logs = copy.get("logs") or []
    copy["logs"] = logs[-20:]
    return copy


class JobManager:
    def __init__(self):
        config.ensure_dirs()
        self.jobs: dict[str, dict] = {}
        self._lock = threading.RLock()
        self._queue: queue.Queue = queue.Queue()
        self._warmup_status: dict = {
            "state": "starting" if config.PREWARM else "disabled",
            "startedAt": _now(),
            "finishedAt": None,
            "error": None,
        }
        self._load_existing()
        self._thread = threading.Thread(target=self._work_loop, name="dub-worker", daemon=True)
        self._thread.start()

    def _load_existing(self) -> None:
        for job_file in sorted(config.JOBS_DIR.glob("*/job.json")):
            try:
                job = json.loads(job_file.read_text(encoding="utf-8"))
                if not isinstance(job, dict) or not job.get("id"):
                    continue
                if job.get("status") in ACTIVE_STATUSES:
                    job["status"] = "error"
                    job["error"] = "后端重启导致任务中断，请重新发起"
                    job["message"] = job["error"]
                self.jobs[job["id"]] = job
            except Exception:
                continue

    def _save(self, job: dict) -> None:
        workdir = config.JOBS_DIR / job["id"]
        workdir.mkdir(parents=True, exist_ok=True)
        target = workdir / "job.json"
        temp = workdir / "job.json.tmp"
        temp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(target)

    def _dedupe_key(self, request: dict) -> tuple:
        return (
            request.get("bvid"),
            int(request.get("page") or 1),
            round(float(request.get("start") or 0.0), 2),
            None if request.get("duration") is None else round(float(request["duration"]), 2),
            request.get("source_lang") or "auto",
            bool(request.get("stream")),
            settings_fingerprint(),
        )

    def submit(self, request: dict, cookies=None, force: bool = False) -> dict:
        bvid = request.get("bvid") or bili.extract_bvid(request.get("url"))
        if not bvid:
            raise ValueError("需要 B 站视频 BV 号或包含 BV 号的视频链接")
        request = dict(request)
        request["bvid"] = bvid
        request["page"] = int(request.get("page") or bili.page_from_url(request.get("url")) or 1)
        request.pop("cookies", None)
        request.pop("force", None)
        key = self._dedupe_key(request)
        with self._lock:
            if not force:
                for existing in reversed(list(self.jobs.values())):
                    if existing.get("_key") == list(key) and existing.get("status") in (
                        ACTIVE_STATUSES | {"done"}
                    ):
                        return existing
            job_id = "j-" + uuid.uuid4().hex[:8]
            workdir = config.JOBS_DIR / job_id
            workdir.mkdir(parents=True, exist_ok=True)
            job = {
                "id": job_id,
                "kind": "stream" if request.get("stream") else "job",
                "status": "queued",
                "progress": 0,
                "step": "排队等待处理…",
                "message": "任务已创建",
                "createdAt": _now(),
                "updatedAt": _now(),
                "request": request,
                "meta": None,
                "result": None,
                "error": None,
                "logs": [],
                "_key": list(key),
            }
            self.jobs[job_id] = job
            self._save(job)
        self._queue.put((job_id, request, cookies))
        return public_job(job)

    def cancel(self, job_id: str) -> dict | None:
        """Request cancellation; a streaming worker stops after its current cue."""
        with self._lock:
            job = self.jobs.get(job_id)
            if not job:
                return None
            if job.get("status") in ACTIVE_STATUSES:
                job["cancelRequested"] = True
                job["updatedAt"] = _now()
                if job.get("status") in ("queued", "resolving"):
                    job["message"] = "正在停止…"
                    job["step"] = "正在停止…"
                self._save(job)
            return public_job(job)

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            job = self.jobs.get(job_id)
            return public_job(job) if job else None

    def list(self, limit: int = 20) -> list[dict]:
        with self._lock:
            jobs = sorted(self.jobs.values(), key=lambda j: j.get("createdAt", ""), reverse=True)
            return [
                {
                    "id": job["id"],
                    "status": job.get("status"),
                    "progress": job.get("progress"),
                    "step": job.get("step"),
                    "title": (job.get("meta") or job.get("request") or {}).get("title"),
                    "bvid": (job.get("request") or {}).get("bvid"),
                    "createdAt": job.get("createdAt"),
                }
                for job in jobs[:limit]
            ]

    def queue_depth(self) -> int:
        return self._queue.qsize()

    def warmup_status(self) -> dict:
        with self._lock:
            return dict(self._warmup_status)

    def _warmup_models(self) -> None:
        """Load ASR and TTS before the first job so the first click is not slow."""
        if not config.PREWARM:
            return
        with self._lock:
            self._warmup_status.update(state="loading", startedAt=_now())
        print("[warmup] loading ASR + TTS models", flush=True)
        try:
            recognizer = transcribe.get_shared_recognizer()
            recognizer.log = lambda message: print(f"[warmup] {message}", flush=True)
            recognizer.load()
            engine = tts.get_shared_engine()
            engine.log = lambda message: print(f"[warmup] {message}", flush=True)
            engine.load()
            with self._lock:
                self._warmup_status.update(
                    state="ready",
                    finishedAt=_now(),
                    asrDevice=recognizer.device,
                    ttsDevice=engine.device,
                    ttsBackend=engine.engine_name,
                )
            print(
                f"[warmup] ready: ASR={recognizer.device}, "
                f"TTS={engine.engine_name}/{engine.device}",
                flush=True,
            )
        except Exception as exc:  # noqa: BLE001 - warmup failure must not stop the worker
            detail = str(exc)[:600] or exc.__class__.__name__
            with self._lock:
                self._warmup_status.update(
                    state="error", finishedAt=_now(), error=detail
                )
            print(f"[warmup] failed: {detail}", flush=True)

    def active_job_id(self) -> str | None:
        with self._lock:
            for job in self.jobs.values():
                if job.get("status") in ACTIVE_STATUSES:
                    return job["id"]
        return None

    def _update(self, job_id: str, **fields) -> None:
        with self._lock:
            job = self.jobs.get(job_id)
            if not job:
                return
            job.update(fields)
            job["updatedAt"] = _now()
            self._save(job)

    def _append_log(self, job_id: str, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            job = self.jobs.get(job_id)
            if not job:
                return
            logs = list(job.get("logs") or [])
            logs.append(f"[{stamp}] {message}")
            job["logs"] = logs[-80:]
            job["updatedAt"] = _now()
            self._save(job)

    def _work_loop(self) -> None:
        self._warmup_models()
        while True:
            job_id, request, cookies = self._queue.get()
            workdir = config.JOBS_DIR / job_id

            def progress(status: str, percent: int, message: str, **extra):
                self._update(
                    job_id,
                    status=status,
                    progress=max(0, min(100, int(percent))),
                    step=message,
                    message=message,
                    **extra,
                )

            def log(message: str):
                self._append_log(job_id, str(message))

            def should_cancel() -> bool:
                with self._lock:
                    return bool(self.jobs.get(job_id, {}).get("cancelRequested"))

            with self._lock:
                queued_job = self.jobs.get(job_id) or {}
                kind = queued_job.get("kind", "job")
                already_cancelled = bool(queued_job.get("cancelRequested"))
            if already_cancelled:
                self._update(
                    job_id,
                    status="cancelled",
                    step="已停止生成",
                    message="任务在开始前已取消",
                )
                self._queue.task_done()
                continue
            self._update(job_id, status="resolving", progress=1, step="准备处理…", message="准备处理…")
            try:
                if kind == "stream":
                    streaming.run_stream_session(
                        job_id,
                        request,
                        cookies,
                        workdir,
                        progress,
                        log,
                        should_cancel=should_cancel,
                    )
                else:
                    pipeline.run_pipeline(job_id, request, cookies, workdir, progress, log)
                self._queue.task_done()
            except Exception as exc:  # noqa: BLE001 - surface failure to the UI
                detail = str(exc).strip() or exc.__class__.__name__
                log("ERROR: " + detail)
                log(traceback.format_exc()[-1800:])
                self._update(
                    job_id,
                    status="error",
                    progress=100,
                    step="处理失败",
                    message=detail[:600],
                    error=detail[:1200],
                )
                self._queue.task_done()
