# Operations

## Prerequisites (tested)

- Windows 10/11 x64, Python **3.12**, Node.js **22+** (only for desktop CDP bridge), FFmpeg (`C:\ffmpeg\bin\ffmpeg.exe` or PATH).
- Official Bilibili Windows client **1.10.0.2235** in a standard install path (`E:\Program Files\哔哩哔哩\bilibili\哔哩哔哩.exe`, `C:\...` or `D:\...`) for the desktop path; or Chrome/Chromium for the extension.
- NVIDIA GPU with **12GB VRAM** tested on RTX 3060. CUDA PyTorch 2.6.0+cu126, torchaudio 2.6.0+cu126. CPU fallback exists via `BILI_DUB_DEVICE=cpu` but is very slow.
- ~12GB free disk (models ~7.7GB + CUDA/Python env); network for pip/models and default Edge translation. Bilibili login cookies may be needed for some videos.

## Install

Run from the repo root in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -U pip

# CUDA PyTorch wheels (tested 2.6.0+cu126). If your network cannot reach it,
# use a trusted mirror or install a CUDA build matching your driver.
.\.venv\Scripts\python.exe -m pip install "torch==2.6.0+cu126" "torchaudio==2.6.0+cu126" --index-url https://download.pytorch.org/whl/cu126

.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# requirements includes edge-tts==7.4.2 for US/UK accent presets (network required)
.\.venv\Scripts\python.exe scripts\download_models.py          # all model sets (Chatterbox/Whisper + Demucs + polyvoice)
# or: --set turbo --set whisper (minimum); --set demucs --set diarization (optional extras); --check (verify only)

.\.venv\Scripts\python.exe -c "import torch; print(torch.__version__, torch.cuda.is_available())"
.\.venv\Scripts\python.exe .\skills\bili-english-dub\scripts\check_env.py
```

If Hugging Face is reachable in your network, `scripts/download_models.py --source huggingface` is available; ModelScope is the verified path. If pip replaces CUDA torch with a CPU build, reinstall the matching CUDA wheel and confirm `torch.cuda.is_available()` is True.

Model directories and roles:

- `models/chatterbox-turbo` — ResembleAI/chatterbox-turbo, ~2.9GB; default fast English engine.
- `models/chatterbox` — ResembleAI/chatterbox, ~3.2GB; optional Multilingual fallback (`BILI_DUB_TTS=multilingual`), better timbre in the earlier 45s test but slower.
- `models/faster-whisper-turbo` — faster-whisper large-v3-turbo (~1.55GB), ASR.
- `models/demucs` — htdemucs weight (~84MB, `demucs-infer 4.4.0`), optional vocal/accompaniment separation.
- `models/polyvoice` — two ONNX weights (~8.4MB, `polyvoice 1.0.0`), optional speaker diarization (CPU).

Model location overrides: `BILI_DUB_TURBO_DIR`, `BILI_DUB_CHATTERBOX_DIR`, `BILI_DUB_WHISPER_DIR`, `BILI_DUB_DEMUCS_DIR`, `BILI_DUB_POLYVOICE_DIR`.

## Run

```powershell
# Desktop (backend + bridge; first run may restart Bilibili with local debug port 9229)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-bili-dub.ps1

# Backend only
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-backend.ps1

# Bridge only (backend must already run)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-bridge.ps1

# Stop backend + bridge, keep Bilibili open
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\stop-bili-dub.ps1
```

`start-bili-dub.ps1` clears `ELECTRON_RUN_AS_NODE`, starts backend 8766 + bridge, locates Bilibili in standard paths (or a running process path), and restarts it with `--remote-debugging-port=9229 --remote-allow-origins=* --no-sandbox` if needed. It does not modify `app.asar`. If the client was already running without the port and `-KeepBilibili` is passed, startup fails instead of restarting it.

The backend starts loading Whisper and TTS in the background at startup (`BILI_DUB_PREWARM=1`, default). `/health.warmup.state` is `starting`, `loading`, `ready`, `error`, or `disabled`. Jobs submitted during warmup wait in the same worker queue. Check it before timing a cold first block.

Logs: `runtime/logs/launcher.log`, `backend.out.log`, `backend.err.log`, `bridge.out.log`, `bridge.err.log`, `bridge-status.json`. Never publish runtime logs (titles, cookies in requests, transcripts).

### Chrome extension

1. Run `scripts/start-backend.ps1` (backend only).
2. `chrome://extensions` → enable Developer mode → Load unpacked → select repo `extension/`.
3. Open a Bilibili video page and refresh it after installing/updating the extension. Use the toolbar popup to confirm backend URL `http://127.0.0.1:8766` and health.
4. Stable Chrome/Edge require the Load unpacked UI; command-line side-loading is for Playwright Chromium/Chrome for Testing. Extension worker fetches HTTPS→localhost audio and returns blob URLs because the HTTPS page cannot fetch http://127.0.0.1 audio directly in this setup.

### Using the panel

- Stream ranges (long videos): 「从当前进度看到结尾（边看边生成 · 推荐）」/「从片头滚动到结尾（边看边生成）」→ 「生成英语配音」. Video pauses while preparing; first block auto-starts playback (if the video was playing when generation began), then blocks are generated ahead. Toolbar shows `已预生成至 mm:ss`. If it catches up: auto-pause + note; next block auto-resumes.
- Preview ranges: 30 / 45 / 60 seconds, or 45 seconds from current time; generate finishes once before playback switches.
- Buttons: 停止生成 (active stream), 还原原声 / 启用英语配音, 静音英语 / 恢复英语音量, 隐藏英文字幕 / 显示英文字幕, SRT 字幕. Subtitle visibility persists via `/api/settings`; SRT stays downloadable.
- Range selection persists in `localStorage` under `biliEnDub:range`. Legacy `full` is migrated to `stream_full`.

Expand "设置" (bottom of the panel) to choose the following and click "保存设置"; ASR/background/speaker changes apply to new jobs, while 弹幕翻译 applies immediately:

| Setting | API field | Values / notes |
|---|---|---|
| 语音识别 | `asr.provider` | `local` (faster-whisper) or `cloud` (OpenAI-compatible endpoint). Cloud also needs `base_url`, `model`, optional `api_key`, `fallback_to_local`, `timeout_seconds`. Base URL may be `https://host/v1` or a full `/audio/transcriptions` endpoint. |
| 背景音 | `background_mode` | `side_channel` (default fast), `demucs` (neural vocals/accompaniment, slower/GPU), `off` |
| 说话人区分 | `diarization_mode` | `off` (default) or `auto` (polyvoice, experimental, ≤1200s) |
| 字幕翻译 | `translate.provider`, `base_url`, `model`, `api_key`, `fallback_to_edge`, `clear_api_key` | `auto` (LLM when configured, else free Edge) / `edge` (free, MyMemory fallback) / `llm` (OpenAI-compatible `/chat/completions`, natural spoken-English prompt + previous_context, JSON `{"translations":[...]}`). LLM needs http(s) Base URL + model; API key is local-only/masked and cleared explicitly. Applies to subtitles only (danmaku stays free). LLM failure falls back to free translation if enabled, else errors. |
| 英语口音 | `tts.accent`, `tts.gender` | `clone` (default, Chatterbox original-voice clone) / `en-US` / `en-GB`; gender `female`/`male` maps Aria/Guy/Sonia/Ryan. US/UK use online Edge neural TTS (edge-tts==7.4.2), require network, and do not clone the original timbre. Only translated English text is sent to Edge TTS (no source audio or API key). |
| 合成声音 | `tts.gender` | Female/male selector for US/UK; disabled for clone or when `capabilities.edgeTts` is false. |
| 显示英语字幕 | `subtitles.show` | Overlay visibility only |
| 字幕样式 | `subtitles.font_scale`, `color`, `background`, `x`, `y` | Font size 60%–180% of the responsive default (clamped 14–96px), `#RRGGBB` color, dark backdrop on/off, normalized center position (x 0.08–0.92, y 0.06–0.94). Drag the visible English subtitle on the video to move it; changes preview live and auto-save. "恢复默认样式" resets to 100%, #FFFFFF, backdrop on, (0.5, 0.68). Defaults preserve the pre-0.3.2 look. |
| 弹幕翻译 | `danmaku.mode` | `off` (default) / `bilingual` (original + " | " + English) / `replace` (English only). Applies immediately after saving, independent of jobs; text goes to the configured translation provider; only `.bili-danmaku-x-dm` DOM bullets are supported. |

The GET response omits `api_key` and reports `api_key_set`; `capabilities` reports whether Demucs/polyvoice modules and weights are present. API keys live in `runtime/settings.json` in plaintext on the local machine; never share or commit the file.

`subtitles` in GET/PUT also carries `font_scale` 0.6–1.8, `color` `#RRGGBB`, `background` boolean, and normalized overlay center `x` 0.08–0.92 / `y` 0.06–0.94. Backend clamps numeric ranges, ignores non-finite numbers/invalid colors, and preserves style fields on show-only updates. `positionSubtitle()` sets left/top to `video.left + x*video.width` / `video.top + y*video.height` with CSS `translate(-50%,-50%)`; width shrinks near edges to wrap inside the video.

## HTTP API (localhost)

```http
GET  /health
GET  /api/settings                  # masked settings + capabilities
PUT  /api/settings                  # partial update; api_key: "..." sets, clear_api_key: true clears
POST /api/danmaku/translate         # {"texts":[...]} → {"translations":[...], "translated":..., "cached":...}; max 20, 300 chars each
POST /api/jobs                      # preview: {"bvid":"BV...","start":0,"duration":45}
POST /api/jobs                      # rolling: {"bvid":"BV...","start":0,"stream":true}
POST /api/jobs/{id}/cancel
GET  /api/jobs/{id}                 # poll ~1s; status preparing|streaming|done|cancelled|error
GET  /api/jobs/{id}/audio           # complete preview m4a
GET  /api/jobs/{id}/blocks/{n}/audio
GET  /api/jobs/{id}/subtitles
GET  /api/jobs/{id}/manifest
```

PowerShell example:

```powershell
$job = Invoke-RestMethod 'http://127.0.0.1:8766/api/jobs' -Method Post -ContentType 'application/json' -Body (@{
  bvid='BV1wRC9z7Ebf'; start=0; stream=$true
} | ConvertTo-Json)
$job.id
Invoke-RestMethod "http://127.0.0.1:8766/api/jobs/$($job.id)" | ConvertTo-Json -Depth 6
```

For private/login-only videos, the UI sends Bilibili cookies from the desktop adapter or extension `chrome.cookies`; API callers may supply `cookies` (array of name/value/domain objects). Cookies are not written to job JSON.

Result fields: preview → `audioUrl`, `cues`, `voice`, one `blocks` entry; stream → growing `blocks`, `cues`, `readyUntil`, `segments`, `failedSegments`, `ttsDevice`, `asrDevice`, `voice.engine`, completion fields. Newer results also include `backgroundMode`, `background` (`side-channel` / `demucs-accompaniment` / `none`), `asrProvider`, `diarization` and `speakers`; multi-speaker `cues[]` include integer `speaker` ids and `speakers[]` carry `label` like `SPEAKER_00`. A stream result is usable before status `done`. See `architecture.md`.

## Environment variables (selected)

| Var | Default | Meaning |
|---|---|---|
| `BILI_DUB_DEVICE` | `auto` | `auto` / `cuda` / `cpu` |
| `BILI_DUB_TTS` | `auto` | `auto` (Turbo preferred, Multilingual fallback) / `turbo` / `multilingual` |
| `BILI_DUB_TTS_ACCENT` / `BILI_DUB_TTS_GENDER` | `clone` / `female` | Accent preset default (`clone` / `en-US` / `en-GB`) and gender (`female` / `male`) |
| `BILI_DUB_TRANSLATOR` | `auto` | `auto` / `edge` / `llm` |
| `BILI_DUB_LLM_BASE_URL` / `_API_KEY` / `_MODEL` | empty | OpenAI-compatible `/v1` root, key, model for LLM translation; all needed |
| `BILI_DUB_GLOSSARY_FILE` | `runtime/glossary.json` | Source fixes + placeholder-protected terms |
| `BILI_DUB_MAX_STRETCH` | `1.5` | Max pitch-preserving atempo per cue |
| `BILI_DUB_MAX_CLIP_SECONDS` | `7200` | Max range for a job |
| `BILI_DUB_PREWARM` | `1` | Load ASR + TTS in the background at backend startup (`0` disables) |
| `BILI_DUB_STREAM_FIRST_TARGET/_MIN/_MAX` | 22 / 14 / 32 s | First block target and bounds |
| `BILI_DUB_STREAM_TARGET/_MIN/_MAX` | 30 / 18 / 45 s | Later blocks |
| `BILI_DUB_STREAM_CONTEXT_PAD` | `1.2` | ASR context padding at block edges |
| `BILI_DUB_STREAM_CHUNK_BITRATE` | `96k` | AAC block bitrate |
| `BILI_DUB_TURBO_DIR` / `_CHATTERBOX_DIR` / `_WHISPER_DIR` | repo `models/*` | Model locations |
| `BILI_DUB_DEMUCS_DIR` / `BILI_DUB_POLYVOICE_DIR` | repo `models/demucs` / `models/polyvoice` | Optional separation / diarization model cache |
| `BILI_DUB_SETTINGS_FILE` | `runtime/settings.json` | Settings persistence location |
| `BILI_DUB_ASR_PROVIDER` / `BILI_DUB_ASR_BASE_URL` / `BILI_DUB_ASR_MODEL` / `BILI_DUB_ASR_API_KEY` | `local` / empty / `whisper-1` / empty | ASR defaults when not overridden by the saved settings file |
| `BILI_DUB_BACKGROUND_MODE` / `BILI_DUB_DIARIZATION_MODE` | `side_channel` / `off` | Background and diarization defaults |
| `BILI_DUB_DANMAKU_MODE` | `off` | Danmaku translation default: `off` / `bilingual` / `replace` |
| `BILI_DUB_PORT` | `8766` | Backend port; launchers/extension default to 8766 — sync them if changed |

`BILI_DUB_PORT` is not fully auto-propagated in the bundled scripts/extension popup; keep 8766 unless you update `scripts/start-backend.ps1`, bridge env, popup default, and desktop config.

## Tests and verification

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

46 offline unit tests pass. Full end-to-end needs models and (for realistic speed) CUDA. Recorded results are in `samples/`; the 0.2.0 rolling test covered 90s and 259s in Playwright Chromium (auto-start, jump-beyond → buffer pause → auto-resume, cancel), plus a desktop-client rolling-state check. In 0.2.1, a prewarmed backend processed the first 120s of a 755s video in 88.5s (first block 16.5s; block RTF 0.69–0.76, see `samples/efficiency-bv1r119.json`). 0.3.0 evidence is in `samples/features-0.3.json`: cloud ASR mock preview (3 cues, ~13s, `asrDevice=cloud`), Demucs preview (20s audio, 2.2s separation) and 35s Demucs+diarization stream (2 blocks/7 cues, 25.8s), polyvoice single-speaker fallback (0.72s) and synthetic two-speaker real Turbo reference switching (9.5s refs; TTS 1.9s/2.38s, similarity 0.869/0.859), plus extension settings/subtitle UI checks. 0.3.1 evidence is in `samples/danmaku-0.3.1.json`: 9 real Chinese danmaku translated via the module in ~1.09s with a cached second call; HTTP API 3 lines ~0.5s (cache call 26ms); Chromium extension displayed bilingual replies on 4/4 frozen visible bullets, 5/5 English-only after switching to replace, and restored original text plus `--translateX` when off; simulated Bilibili node reuse was re-translated and restored to the new text/new `--translateX`. The desktop client was read-only checked for the new UI and the same bullet DOM class. 0.3.2 evidence is in `samples/subtitle-style-0.3.2.json`: on a visible preview cue, 150% slider changed font 24.852→37.278px, color #FFD400 and transparent backdrop; real CDP mouse drag moved the overlay center from (493.5,501.9) to (319.1,305.5), i.e. normalized (0.30,0.28), matching UI position readout and backend x/y; reset returned 100%/#FFFFFF/backdrop on/(0.5,0.68); a fresh profile loaded saved 120%/#00FFAA/no backdrop/(0.25,0.30) and rendered 29.822px/rgb(0,255,170)/transparent at the expected center once show was enabled. Desktop 0.3.2 core loaded after a real navigation (cache-busting query); style controls present, user settings snapshot restored. 0.3.3 seam regression is in `samples/stream-seam-fix-0.3.3.json`: reported job `j-0650047e` had a duplicate boundary sentence at 160.608; rerun `j-9d9fcd15` (same video/start, 8 blocks/24 cues/116.8s) had zero word overlap across 7 seams, with a logged +1.17s block-end extension. The rerun also had one TTS failure skipped and ASR segmentation variation on the music-heavy block 5 (24 vs 29 cues) — existing ASR/TTS stability limits, not seam duplication. Original job diagnostics: no CJK cues, failedSegments=0, block 5 opening had no speech, block 7 was English song, and isolated side-channel ASR found no Chinese speech. 0.3.4 evidence is in `samples/accent-voices-0.3.4.json`: Chromium UI showed clone/female default (gender disabled) and saved en-US/female; real preview `j-061a9fed` ran Edge TTS US female Aria (20s, 2 cues, 0 failed, ttsDevice=edge, similarity=null, diarization reason=accent_mode); switching to en-GB/male and submitting the same request with force=false created new `j-def362c1` (Ryan, 2 cues, 0 failed) — cache fingerprint fix verified. 0.3.5 evidence is in `samples/translation-quality-0.3.5.json`: Chromium UI saved provider=llm with a local mock OpenAI-compatible endpoint (key masked in GET, no plaintext); preview `j-7bbdff7e` 4 cues all mock outputs/0 failed/translationProvider=llm/mock-llm; stream `j-085d05c1` 2 blocks/9 cues/0 failed with second request `previous_context_count=3`. Real vendor LLM quality was not measured (mock only). A user-paused video in the desktop client is not auto-played; don't interpret that as a failed stream.

To test safely while a user instance is running, launch a second backend with a different `BILI_DUB_PORT`/`BILI_DUB_RUNTIME_DIR` and point a Playwright Chromium extension test at it; do not restart their Bilibili client or kill their jobs.

## Troubleshooting

| Symptom | Likely cause / action |
|---|---|
| Port 8766 occupied by another app | Stop that service or run the backend separately on another port and sync clients; don't kill unrelated services. |
| `Python virtualenv not found` | Create `.venv` from Python 3.12 as in Install. |
| `Chatterbox 模型缺少文件` / engine fallback | Run `scripts/download_models.py --check`; inspect `runtime/logs/backend.err.log`. Turbo optional fallback: `BILI_DUB_TTS=multilingual` if Multilingual files exist. |
| GPU out of memory | Don't run multiple backends/models concurrently; close other GPU apps; 12GB was tested. Fall back to Multilingual only if you accept its speed/VRAM profile. |
| Desktop UI missing / old UI | Restart backend+bridge; reload the Bilibili page with a real document reload. Confirm `/health` version and `getState` fields `chunks`, `streaming`, `readyUntil` (old core lacks them). Bridge logs should say `attached`. |
| Bilibili not found or debug port not opening | Client must be installed in standard path or running; only official client 1.10.0.2235 tested. Update/adapter changes may be required after client upgrades. |
| Extension audio silent | Confirm popup backend URL/health; extension uses service worker blob proxy. Look at `BED_GET_AUDIO` errors; reload page after updating extension code; test with a fresh profile if a stale service worker persists. |
| First block slow | Cold model load ~15s + ASR/translation/first TTS; first target is 22s of audio, typically 10–30s total. Subsequent blocks are much faster when warmed. |
| Playback pauses with `等待下一段…` | Backend hasn't published a block covering current time yet. It auto-resumes on a later poll; if job status is cancelled/error, regenerate. Check backend job `status`, `result.readyUntil`, and logs. |
| Chinese subtitles remain over video | The source video has burned-in subtitles; this tool overlays English text and cannot remove burned-in pixels without video rendering. |
| English subtitles overlap original text / can't read them | Dragging the English overlay or moving it away is supported: pause on a cue and drag the visible English text in the video, or use Settings → 字幕样式 to change size/color/backdrop. Dragging only works while a cue is visible; it cannot move native/burned-in subtitles. The overlay's transparent area does not capture clicks—only the text does. |
| Translation quality / truncation | Default is unofficial Edge free endpoint; use `BILI_DUB_TRANSLATOR=llm` + `BILI_DUB_LLM_*`, glossary, or shorter ranges. Extreme fast speech can hit 1.5x atempo and trim tail. |
| Demucs / polyvoice options disabled or "不可用" | Install the exact requirements (`demucs-infer==4.4.0`, `polyvoice==1.0.0`), then run `scripts/download_models.py --set demucs --set diarization` or `scripts/download_models.py`; check `/api/settings` capabilities and `/health.models`. |
| Cloud ASR fails but job continues | `fallback_to_local=true` logs "云端 ASR 不可用，回退本地 Whisper" and sets `asrDevice=local-fallback`; if `false` the job errors. Verify endpoint path `/audio/transcriptions`, model name, key, and that the provider returns `verbose_json` `segments`. Never log/paste the key. |
| Diarization shows 1 speaker / ignores a voice | Expected fallback if the clusterer finds one speaker, clip >1200s, or a speaker has less than ~5.4s of speech for a Turbo reference. Over-segmentation can also occur; treat multi-speaker as experimental. |
| Subtitle hidden but still present | "隐藏英文字幕" only hides the English overlay. Burned-in subtitles remain in video pixels, and the SRT endpoint is intentionally still available. Check `subtitles.show` via `/api/settings` or refresh the page to load saved settings. |
| Danmaku not translated / old text reappears | The mode is in Settings → 弹幕翻译 (off/bilingual/replace) and saves immediately. Only `.bili-danmaku-x-dm` bullets with direct text are supported; advanced/SVG-rich, canvas and burned-in subtitles are excluded. If the backend translation provider fails, the next retry is cooldown-limited (~15s); verify `/api/danmaku/translate` and network. Bilibili reuses bullet nodes; the UI handles text changes, but if a node's structure includes child elements/images it is intentionally skipped. |
| English danmaku overlaps neighbors or finishes too early | Translations are wider than short originals; lanes were laid out for the original width. The code extends `--translateX` by the width delta so the bullet fully exits, but overlap with the next bullet and slightly faster motion are possible. |
| English lines repeat / a sentence is cut at block boundaries (fixed in 0.3.3) | In 0.3.2 and earlier, a segment crossing a block boundary was clipped and its clipped midpoint fell inside both adjacent blocks, so both dubbed it. 0.3.3 extends the block end to the crossing segment's end within the padded ASR window (`extend_block_end_for_segments`, logs `句尾跨过切块点，块尾延后 ...`) and selects ownership by the raw unclipped midpoint before clipping (`select_block_segments`). If a sentence tail extends beyond the 1.2s context pad it may still be clipped by fallback ownership, but no duplicate; re-run the job with 0.3.3 and inspect block seams (last prev cue vs first next cue word overlap). |
| Translation still literal / LLM not used | Settings → 字幕翻译: provider must be `llm` (or `auto` with Base URL+model configured); free Edge is literal. Verify `/api/settings.translate` has the intended provider/model and `api_key_set`, and the job result shows `translationProvider=llm`, `translationModel=...`. Check backend logs for `大模型翻译不可用，回退免费翻译` / mock/real endpoint errors; see `samples/translation-quality-0.3.5.json`. Switching provider/model changes the job dedupe fingerprint so a new job is created. |
| LLM translation API returns errors / wrong JSON | Endpoint must implement OpenAI-compatible POST `/chat/completions`; Base URL may be a `/v1` root or full endpoint. The model is asked for `{"translations":[...]}` with exact line count; malformed/empty output raises and falls back to Edge if `fallback_to_edge=true`. Check network, quota, model name and key; never paste the key into logs. If `fallback_to_edge=false` a job errors instead of falling back. LLM is for subtitles only; danmaku remains free. |
| Accent set to US/UK but it still sounds like the old clone | Fixed in 0.3.4 by adding `jobs.settings_fingerprint()` to the dedupe key. Verify `/api/settings.tts` is actually `en-US`/`en-GB`, the job result reports `voice.engine="Edge TTS"` and a new job id. If an old completed job is still on screen, click “重新生成” or start a new range. |
| US/UK options disabled or Edge accent fails | Ensure `edge-tts==7.4.2` is installed (`pip install -r requirements.txt`) and network reaches Microsoft Edge TTS; `/api/settings.capabilities.edgeTts` should be true. If offline choose 原声克隆. Edge failures follow the existing per-cue retry/skip behavior (a cue may be skipped and counted in `failedSegments`). |
| Chinese appears in dubbed playback | First check whether `result.cues[].text` actually contains CJK (it should not), whether `failedSegments`/skip logs exist, and whether the mixed audio contains leaked original speech (ASR the block's `audio.wav`). On the reported job `j-0650047e`, all 29 cue texts were English, 0 failed, block 5 opening had no speech, block 7 was an English song, and isolated side-channel blocks 4/5/6 showed no Chinese speech — so block splitting/side-channel was not the source. Chinese visible on screen may be Bilibili's native CC/burned-in subtitles, which this tool does not remove; English overlay positioning/style is configurable in Settings → 字幕样式. Do not assume a seam bug without checking cue text and audio. |

## Publishing hygiene

- `.gitignore` ignores `.venv/`, `.tools/`, `.research/`, `models/`, `runtime*/` (including `runtime/settings.json`, which may hold a cloud API key), `*.lnk`, logs, env files, and most of `samples/` (only sanitized aggregate metrics whitelisted).
- Do not print or commit credentials. GitHub account in this workspace was `Ziarant`; publish only sanitized files. Do not add sample media/screenshots containing Bilibili video frames or raw subtitles — the source video may be unauthorized for redistribution.
- README should be usable without local-only files. The public `samples/stream-259-summary.json` contains timings/aggregate metrics and block boundaries, not cue text or audio.
