---
name: bili-english-dub
description: Install, operate, verify, or extend Bili English Dub — a local Bilibili English dubbing pipeline (faster-whisper ASR, translation, zero-shot voice cloning with Chatterbox Turbo, rolling block pre-generation, and synchronized playback through the official Windows desktop client or a Chrome MV3 extension). Use when the user wants to dub a Bilibili video into English with this project, set up or troubleshoot the local backend/desktop bridge/extension, or modify the streaming dubbing pipeline and its tests.
---

# Bili English Dub

## What this project does

Turns a playing Bilibili video into **English speech + English subtitles** while keeping the original picture and approximate speaker timbre.

- Windows official Bilibili desktop client: local CDP injection (`desktop/bridge.mjs` + `desktop/adapter.js` + shared `extension/core.js`). `app.asar` is never modified.
- Chrome MV3 extension: same shared UI, backend fetched through the service worker and cached as `blob:` URLs.
- Local FastAPI backend: public Bilibili audio stream → faster-whisper → translation → Chatterbox voice clone → timeline alignment → background mix → blocks + subtitles.
- Long videos: **rolling pre-generation** (`stream=true`) publishes an audio block whenever it is ready; the player starts with the first block, keeps playing new blocks ahead, pauses automatically at `readyUntil` if it catches up, and resumes when a new block arrives.

This is **buffered pre-generation**, not word-level simultaneous interpretation. Do not promise zero startup latency or real-time speed on untested hardware.

## Choose the task path

1. **Operate / install**: run the environment check, start the backend and one UI entry, explain the panel ranges, stop services cleanly. Follow `references/operations.md`.
2. **Modify code**: read `references/architecture.md`, make the smallest change, run unit tests and the relevant end-to-end path. If the user currently has the app running, test on a separate backend port/runtime and do not kill their Bilibili client without need.
3. **Publish / document**: never commit models, `.venv`, `.tools`, `.research`, `runtime*`, cookies, or copyrighted demo media/screenshots. The public repo includes only aggregate metrics in `samples/`.

## Agent first steps (read-only)

Locate the project root (contains `backend/`, `extension/`, `desktop/`, `scripts/`, `README.md`). Then:

```powershell
# Use the project venv Python; the script is read-only.
.\.venv\Scripts\python.exe .\skills\bili-english-dub\scripts\check_env.py
```

Read `references/operations.md` for installation and commands, and `references/architecture.md` before changing backend/streaming/client code.

## Quick operator flow (Windows, after setup)

```powershell
# Desktop client path (starts backend 8766 + bridge 9229; may restart Bilibili with a local debug port)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-bili-dub.ps1

# Backend only (for the Chrome extension)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-backend.ps1

# Stop backend + bridge, leave Bilibili open
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\stop-bili-dub.ps1
```

In the panel:

- Long videos: choose **「从当前进度看到结尾（边看边生成 · 推荐）」** or **「从片头滚动到结尾（边看边生成）」**, then generate. Starting a stream pauses the video; the first block auto-seeks to the start and plays when ready. `已预生成至 mm:ss` is the ready frontier.
- Short test: 30 / 45 / 60 seconds from the beginning, or 45 seconds from the current position.
- When `readyUntil` is reached, the core pauses the video, shows `等待下一段…` / buffer note, and auto-resumes when the next block is polled. `停止生成` cancels at the next cue/block boundary and keeps generated blocks. Navigating to another video cancels the old session.
- Never set `video.muted = true`: the official client zeroes `video.volume`. Use the existing Web Audio `GainNode`; English volume is separate.

For Chrome extension setup and API examples, see `references/operations.md`.

## Code map (where to look)

| Area | Files |
|---|---|
| FastAPI, job queue, cancellation | `backend/server.py`, `backend/jobs.py` |
| Bilibili metadata/audio download | `backend/bili.py`, `backend/media.py` |
| ASR / translation / TTS | `backend/transcribe.py`, `backend/translate.py`, `backend/tts.py` |
| Short preview pipeline | `backend/pipeline.py` |
| Rolling long-video session | `backend/streaming.py` |
| Shared UI, playback, buffering | `extension/core.js`, `extension/core.css` |
| Chrome MV3 adapter | `extension/content.js`, `extension/background.js` |
| Desktop injection / adapter | `desktop/bridge.mjs`, `desktop/adapter.js` |
| Setup, run, export, models | `scripts/*.ps1`, `scripts/download_models.py`, `scripts/export_demo.py` |
| Tests / metrics | `tests/test_units.py`, `samples/stream-259-summary.json`, `samples/efficiency-bv1r119.json` |

## Invariants and guardrails

- Backend binds **127.0.0.1:8766**; desktop CDP is **127.0.0.1:9229**. They are privileged local interfaces — never expose them, and never paste cookies/tokens into logs, issues, or commits.
- One GPU-safe worker thread handles both preview jobs and streaming sessions. The loaded TTS engine is cached for reuse; don't create competing GPU workers.
- Streaming defaults: first block target 22s (14–32s), later target 30s (18–45s), cut near the lowest-energy 50ms RMS frame. Blocks are contiguous; `result.readyUntil` is absolute video time. A worker only stops at cue/block boundaries when cancelled.
- Preview result compatibility: a preview result has one `blocks[0]` and `audioUrl`; stream result grows `blocks[]`, `cues[]`, `readyUntil`. Old persisted preview jobs (no `blocks`) are adapted client-side.
- TTS: `BILI_DUB_TTS=auto` prefers **Chatterbox Turbo**, falling back to Multilingual only if Turbo weights are missing or backend is explicitly `multilingual`. Turbo needs a reference >5s. One bad cue is split and retried; if it still fails it is skipped and counted (`failedSegments`) — it must not abort a whole long job.
- Keep subprocess calls / PowerShell scripts ASCII where possible (Windows PowerShell 5.1 without BOM misreads non-ASCII). The Chinese client process name is built with `[regex]::Unescape(...)`.
- Public repository hygiene: models and runtime artifacts are ignored; `samples/` media/screenshots/raw transcripts are ignored. Do not remove that boundary when publishing.

## Verify changes

```powershell
$env:PYTHONIOENCODING = 'utf-8'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Currently **20 unit tests** cover cookie header safety, glossary placeholder protection, TTS text splitting, streaming block-end choice, segment clipping, shared model reuse, and related helpers — no GPU needed.

For changes to streaming/playback, run a real streaming job (public video, e.g. `stream=true,start=0`) and verify in the extension or desktop page:

1. While `preparing`: video paused, progress < 100%, no audio source yet.
2. At first block: `result.blocks.length >= 1`, audio starts, subtitle overlay appears, toolbar shows `已预生成至`.
3. Jump beyond `readyUntil`: video auto-pauses, buffer note visible, toolbar `等待下一段…`.
4. When backend `readyUntil` covers the jump target: video resumes automatically, audio chunk URL switches, subtitle updates.
5. Cancel: backend job becomes `cancelled`; UI shows `已停止生成` and `重新生成`; no later blocks are produced.

If testing the live desktop, remember that a user-paused video is intentionally not auto-played; use the play button (or a trusted click) if you need to check desktop playback. All reusable commands and expected results are in `references/operations.md`.

## Reference map

- `references/architecture.md` — pipeline, block state machine, result/API shapes, playback state, tuning parameters.
- `references/operations.md` — install, model download, start/stop, extension setup, configuration, API examples, troubleshooting.

License: MIT (code). Third-party models, Bilibili content, and network translation endpoints keep their own terms; do not redistribute third-party sample media.
