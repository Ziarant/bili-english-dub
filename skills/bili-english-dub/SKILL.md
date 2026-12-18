---
name: bili-english-dub
description: Install, operate, verify, or extend Bili English Dub — a local Bilibili English dubbing pipeline with local or OpenAI-compatible cloud ASR, translation, zero-shot voice cloning with Chatterbox Turbo, seam-safe rolling block pre-generation, optional Demucs vocal/accompaniment separation, polyvoice speaker diarization, live danmaku translation, draggable subtitle styling, US/UK accent presets, optional LLM subtitle-translation settings, optional context-aware LLM subtitle-translation settings, and synchronized playback through the official Windows desktop client or a Chrome MV3 extension. Use when the user wants to dub a Bilibili video into English with this project, configure ASR, subtitle/danmaku style, and accent/voice options, set up or troubleshoot the backend/desktop bridge/extension, or modify the streaming dubbing pipeline and its tests.
---

# Bili English Dub

## What this project does

Turns a playing Bilibili video into **English speech + English subtitles** while keeping the original picture and approximate speaker timbre.

- Windows official Bilibili desktop client: local CDP injection (`desktop/bridge.mjs` + `desktop/adapter.js` + shared `extension/core.js`). `app.asar` is never modified.
- Chrome MV3 extension: same shared UI, backend fetched through the service worker and cached as `blob:` URLs.
- Local FastAPI backend: public Bilibili audio stream → faster-whisper → translation → Chatterbox voice clone → timeline alignment → background mix → blocks + subtitles.
- Long videos: **rolling pre-generation** (`stream=true`) publishes an audio block whenever it is ready; the player starts with the first block, keeps playing new blocks ahead, pauses automatically at `readyUntil` if it catches up, and resumes when a new block arrives.
- Runtime settings (persisted in `runtime/settings.json`, API `GET/PUT /api/settings`, UI panel "设置"): ASR provider (`local` or `cloud`), OpenAI-compatible base URL/model/key/fallback, background mode (`side_channel`, `demucs`, `off`), `diarization_mode` (`off`/`auto`), subtitle visibility, `danmaku.mode` (`off`/`bilingual`/`replace`), and subtitle overlay style/position (`subtitles.font_scale`, `color`, `background`, `x`, `y`), plus English accent presets (`tts.accent` = `clone`/`en-US`/`en-GB`, `tts.gender` = `female`/`male`) and subtitle translation settings (`translate.provider` = `auto`/`edge`/`llm`, LLM `base_url`/`model`/`api_key` masked, `fallback_to_edge`).
- Optional enhancements: Demucs separates vocals/accompaniment; polyvoice diarization can assign per-speaker voice references and switch model conditionals per cue. Both are experimental and selected per job; defaults keep old behavior.
- Live danmaku translation (0.3.1, experimental): `danmaku.mode` = `off` / `bilingual` (original + ` | ` + English) / `replace` (English only). Uses `POST /api/danmaku/translate` and the shared UI's DOM observer; independent of dubbing jobs and applies immediately after saving settings.
- Subtitle overlay style (0.3.2): drag the visible English subtitle directly on the video to reposition it; "设置 → 字幕样式" controls font size 60%–180%, text color, dark backdrop on/off, and "恢复默认样式". Position/size/color/background persist in `subtitles` and apply immediately; the overlay only covers the English captions, not burned-in/native subtitles.
- English accent presets (0.3.4): Settings → 英语口音 = 原声克隆（默认）/ 美音（US）/ 英音（UK） and 合成声音 = 女声/男声. Clone keeps Chatterbox + original speaker reference. US/UK use online Edge neural TTS voices (Aria/Guy/Sonia/Ryan) via `edge-tts==7.4.2` and do not clone the original timbre; network required. Results report `voice.engine="Edge TTS"`, `accent`, `voiceLabel`, `referenceMode="accent"`, `similarity=null`.
- Subtitle translation quality (0.3.5): Settings →「字幕翻译」choice auto / edge / llm; LLM (OpenAI-compatible `/chat/completions`) takes Base URL, model, API key (local file only, GET masked, explicit clear), fallback_to_edge, timeout. The LLM prompt demands natural spoken-English cues with consistent names/terms/tone, structured output `{"translations":[...]}` and receives up to 8 previous source/English pairs; streaming passes previous-block cue pairs as context. Free Edge remains literal and is the default when no LLM is configured. Only subtitle translation uses this setting; danmaku translation stays on the free path. Results include `translationProvider`/`translationModel`.
- Seam-safe streaming (0.3.3): streaming chunks are chosen near low-energy points, not at fixed timestamps. After ASR, if a recognized segment crosses the planned block end and ends within the padded ASR window (`STREAM_CONTEXT_PAD`, default 1.2s), extend the block end to that segment end (capped by analysis_end/clip_len), then select owned segments by the **unclipped raw midpoint** before shifting/clipping. This prevents a boundary-crossing sentence from appearing in both adjacent blocks (the 0.3.2 bug: clipping before the midpoint test put the clipped fragment in both blocks).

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
- In "设置": choose ASR provider/endpoint/model/key, background mode, speaker mode and subtitle visibility, then "保存设置" (applies to new jobs). "隐藏英文字幕 / 显示英文字幕" toggles the overlay immediately and persists; SRT remains downloadable.
- In "设置" → "弹幕翻译": choose 关闭 / 原文后追加英文（双语）/ 替换为英文 and save; it takes effect immediately without regenerating a dub. Only player DOM danmaku are handled; danmaku text is sent to the configured translation service while enabled.
- To fix overlapping English subtitles: drag the displayed English subtitle box anywhere inside the video (pause on a cue to make it easier), or expand "设置 → 字幕样式" and adjust the font size slider, text color picker, backdrop checkbox, or click "恢复默认样式". Changes preview live and auto-save (`subtitles.x/y/font_scale/color/background`).
- To change the sound from the cloned speaker: Settings →「英语口音」choose 美音（US）or 英音（UK）, optionally choose 合成声音 女声/男声, then 保存设置 and generate a new job. Choosing a US/UK preset replaces original-voice cloning with an online Edge voice (Aria/Guy/Sonia/Ryan) for a clear accent; choose 原声克隆 to return to local timbre cloning.
- To improve stiff/literal translations: Settings →「字幕翻译」choose「大模型（OpenAI 兼容，更自然）」, fill your LLM Base URL (e.g. `https://api.openai.com/v1` or a full `/chat/completions` URL), model and API key (local only), optionally keep 回退免费 Edge, save, then regenerate. `auto` uses your LLM when configured and free Edge otherwise; `edge` forces free translation. LLM applies to subtitles only, not danmaku.
- Never set `video.muted = true`: the official client zeroes `video.volume`. Use the existing Web Audio `GainNode`; English volume is separate.

For Chrome extension setup and API examples, see `references/operations.md`.

## Code map (where to look)

| Area | Files |
|---|---|
| FastAPI, job queue, cancellation | `backend/server.py`, `backend/jobs.py` |
| Bilibili metadata/audio download | `backend/bili.py`, `backend/media.py` |
| ASR / translation / TTS | `backend/transcribe.py`, `backend/translate.py`, `backend/tts.py` |
| Settings / cloud ASR | `backend/settings.py`, `backend/asr.py`, `backend/server.py` (`/api/settings`) |
| English accent TTS / cache fingerprint | `backend/tts.py` (`EdgeTTSEngine`, `get_tts_engine`), `backend/jobs.py` (`settings_fingerprint`), `backend/pipeline.py`, `backend/streaming.py` |
| Subtitle translation quality / LLM | `backend/translate.py` (`translate_texts`, `_llm_translate`, `_parse_llm_translations`), `backend/settings.py` (`translate`), `extension/core.js` (字幕翻译 settings), `backend/pipeline.py`/`streaming.py` (config + context) |
| Danmaku translation | `backend/danmaku.py`, `backend/server.py` (`POST /api/danmaku/translate`), observer/cache in `extension/core.js`, adapters in `desktop/adapter.js` + `extension/content.js`/`background.js` |
| Optional separation / diarization | `backend/separate.py`, `backend/diarize.py`; multi-reference cache in `backend/tts.py` |
| Short preview pipeline | `backend/pipeline.py` |
| Rolling long-video session | `backend/streaming.py` |
| Shared UI, playback, subtitle overlay/style/drag, buffering | `extension/core.js`, `extension/core.css` |
| Chrome MV3 adapter | `extension/content.js`, `extension/background.js` |
| Desktop injection / adapter | `desktop/bridge.mjs`, `desktop/adapter.js` |
| Setup, run, export, models | `scripts/*.ps1`, `scripts/download_models.py`, `scripts/export_demo.py` |
| Tests / metrics | `tests/test_units.py`, `samples/translation-quality-0.3.5.json`, `samples/accent-voices-0.3.4.json`, `samples/stream-seam-fix-0.3.3.json`, `samples/subtitle-style-0.3.2.json`, `samples/danmaku-0.3.1.json`, `samples/features-0.3.json`, `samples/stream-259-summary.json`, `samples/efficiency-bv1r119.json` |

## Invariants and guardrails

- Backend binds **127.0.0.1:8766**; desktop CDP is **127.0.0.1:9229**. They are privileged local interfaces — never expose them, and never paste cookies/tokens into logs, issues, or commits.
- One GPU-safe worker thread handles both preview jobs and streaming sessions. The loaded TTS engine is cached for reuse; don't create competing GPU workers.
- Streaming defaults: first block target 22s (14–32s), later target 30s (18–45s), cut near the lowest-energy 50ms RMS frame. Blocks are contiguous; `result.readyUntil` is absolute video time. A worker only stops at cue/block boundaries when cancelled. After ASR, extend `block_end` to the end of any ASR segment crossing the boundary within the existing context window (`extend_block_end_for_segments`), update `block_len`/label before filtering and TTS, and use `select_block_segments` (raw midpoint ownership before clipping). Never calculate ownership from clipped segment times. Extension is capped at `min(clip_len, analysis_end)`; segments crossing beyond the 1.2s pad may still be clipped by fallback ownership, but must never be duplicated.
- Preview result compatibility: a preview result has one `blocks[0]` and `audioUrl`; stream result grows `blocks[]`, `cues[]`, `readyUntil`. Old persisted preview jobs (no `blocks`) are adapted client-side.
- TTS: `BILI_DUB_TTS=auto` prefers **Chatterbox Turbo**, falling back to Multilingual only if Turbo weights are missing or backend is explicitly `multilingual`. Turbo needs a reference >5s. One bad cue is split and retried; if it still fails it is skipped and counted (`failedSegments`) — it must not abort a whole long job.
- Settings: `runtime/settings.json` is local and gitignored. `GET /api/settings` must never return `api_key` (only `api_key_set`). New non-empty `asr.api_key` overwrites the stored key; omitted/blank keeps it; `asr.clear_api_key=true` clears it. Saving unrelated settings must not persist an env-only key. Settings are read once at job start; changes apply to new jobs, not a running one.
- Cloud ASR: OpenAI-compatible multipart `POST {base_url}/audio/transcriptions`, `response_format=verbose_json`, segments required. When `asr.fallback_to_local` is on, a cloud error falls back to local Whisper and sets `device=local-fallback`. Never log the API key. Verified only against a local mock, not a real cloud provider account.
- Demucs (`background_mode=demucs`) uses `demucs-infer` + htdemucs (weights in `models/demucs`, cache_dir). In preview it separates the clip once; in streaming it separates each padded block window. Use vocals for ASR/reference and the drums+bass+other sum as the accompaniment bed. Model download/VRAM/time are larger than the default side-channel; default remains `side_channel`.
- Diarization (`diarization_mode=auto`) uses `polyvoice` with the AHC clusterer and `models/polyvoice` cache; it is CPU-only and works on ≤1200s clips (longer falls back to single voice with a reason). Assign turns to cues by overlap; build concatenated references per speaker; Turbo needs a reference >5.0s (build threshold min_ref+0.1). Speakers without enough speech map to the primary speaker; if none qualify, fall back to the single-reference path. The diarization call itself must never fail the dubbing job.
- TTS multi-reference cache: `prepare_reference(wav, key=..., meta=...)` stores `model.conds` + embedding; `use_reference(key)` swaps `model.conds` before each cue. Verified with a synthetic two-speaker clip and real Turbo, not yet on a real multi-speaker Bilibili episode. Subtitle hide affects only the overlay (not SRT or audio).
- Danmaku translation must only touch `.bili-danmaku-x-dm` elements with direct text (no element children). It observes `childList` + `characterData`: Bilibili reuses these DOM nodes, so externally changed text must discard old per-node state and never restore an old `--translateX` over Bilibili's newly calculated value. Batch responses must be matched by original text key. Bilingual appends after original; replace shows English only; mode `off` restores original text and original motion variable. Pure Latin/number/emoji lines are left alone. Never require the dubbing job to be running.
- Danmaku backend: `POST /api/danmaku/translate` accepts at most 20 strings (300 chars each), normalizes whitespace, groups Chinese/Japanese/Korean separately through the existing translation provider/fallback, skips non-CJK text, dedupes and uses an in-memory LRU (2000). Never log raw danmaku or translated text with user identifiers; do not write danmaku content into public samples. Only DOM-rendered plain danmaku are supported; advanced/SVG/canvas danmaku and burned-in subtitles cannot be changed.
- Subtitle style/position: `subtitles` defaults are `show=true, font_scale=1.0, color="#FFFFFF", background=true, x=0.5, y=0.68`. Backend clamps font_scale 0.6–1.8, x 0.08–0.92, y 0.06–0.94, accepts only `#RRGGBB` colors and ignores non-finite numbers. Partial updates (for example only `show`) must not reset style fields. The overlay is centered at `(video.left + x*video.width, video.top + y*video.height)` with `translate(-50%,-50%)`; width = min(0.84*videoWidth, 2*min(x,1-x)*videoWidth − 14) so edge positions wrap instead of overflowing. Only `.bed-subtitle-text` gets pointer events; do not put pointer events on the full-width transparent outer box. Drag uses normalized deltas, only persists on pointerup if moved, keeps the overlay visible while dragging (hideSubtitle returns early if a drag is active), and saves automatically. Font size = clamp(videoWidth*0.0285*font_scale, 14, 96) px. Style inputs preview live and persist on `change`; `persistSubtitleStyle` must not overwrite concurrent newer local changes from a late response.
- Accent presets and job cache: `tts.accent` ∈ {clone, en-US, en-GB}, `tts.gender` ∈ {female, male}; default clone/female. Clone keeps Chatterbox + original reference. en-US/en-GB use `EdgeTTSEngine` (`edge-tts==7.4.2`) mapping Aria/Guy/Sonia/Ryan; they do not clone the original timbre and require network. Edge mode skips original reference/diarization (`reason=accent_mode`) and reports `engine="Edge TTS"`, `accent`, `voiceLabel`, `referenceMode="accent"`, `referenceStart/End=null`, `similarity=null`, `similarityApplicable=false`. Only English translated text is sent to Edge TTS. `jobs.settings_fingerprint()` is part of the job dedupe key and hashes ASR provider/base/model/fallback, background_mode, diarization_mode and tts.accent/gender; exclude API key and display-only subtitle/danmaku settings. Changing accent must create a new job even without force (observed bug: switching to US returned the old clone cache job).
- Subtitle translation settings: `translate.provider ∈ {auto, edge, llm}`; LLM `base_url`/`model`/`api_key` with local-key masking, explicit `clear_api_key`, `fallback_to_edge`, timeout 15–300. `llm` requires http(s) base_url + model; `auto` falls back to free Edge when unconfigured. Never log or return api_key; API key only in Authorization header to the configured endpoint. `provider=edge` still falls back to MyMemory on Edge failure; LLM with fallback_to_edge=false raises TranslationError. LLM prompt must request natural idiomatic spoken English, structured `{"translations":[...]}`, same length/order, preserve terms/placeholders, use previous_context (up to 8 source/English pairs) and all batch lines; streaming appends successful cue pairs to context across blocks. LLM applies only to subtitles; danmaku keeps the free path. `jobs.settings_fingerprint()` includes translate provider/base_url/model/fallback_to_edge but not API key or timeout/display settings.
- Keep subprocess calls / PowerShell scripts ASCII where possible (Windows PowerShell 5.1 without BOM misreads non-ASCII). The Chinese client process name is built with `[regex]::Unescape(...)`.
- Public repository hygiene: models and runtime artifacts are ignored; `samples/` media/screenshots/raw transcripts are ignored. Do not remove that boundary when publishing.

## Verify changes

```powershell
$env:PYTHONIOENCODING = 'utf-8'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Currently **46 unit tests** cover subtitle-translation settings masking/validation, LLM natural-English prompt/context and structured JSON parsing, LLM fallback behavior, auto-without-LLM free path, plus accent presets (settings, voice mapping/selection, fake Edge transport/decoder), job cache fingerprinting, streaming boundary extension/ownership (no seam duplication), subtitle style clamping/persistence, danmaku settings validation, language grouping/dedupe/cache, request limits, plus settings/key masking, cloud ASR request parsing against a local mock with fallback, mix modes, speaker assignment/reference building, TTS conditional switching, cookie header safety, glossary protection, text splitting, block choice and segment clipping — no GPU needed. End-to-end evidence for 0.3.0 is in `samples/features-0.3.json`; 0.3.1 danmaku evidence is in `samples/danmaku-0.3.1.json`; 0.3.2 subtitle style evidence is in `samples/subtitle-style-0.3.2.json`; 0.3.3 seam-fix regression is in `samples/stream-seam-fix-0.3.3.json`; 0.3.4 accent E2E and cache-fingerprint evidence is in `samples/accent-voices-0.3.4.json`; 0.3.5 translation-quality evidence is in `samples/translation-quality-0.3.5.json` (same video/start rerun: 8 blocks/24 cues/116.8s, 7 seams with zero word overlap, observed +1.17s block-end extension; one TTS cue skipped and music-heavy block ASR variation are recorded as existing limitations, not seam duplication).

For changes to streaming/playback, run a real streaming job (public video, e.g. `stream=true,start=0`) and verify in the extension or desktop page:

1. While `preparing`: video paused, progress < 100%, no audio source yet.
2. At first block: `result.blocks.length >= 1`, audio starts, subtitle overlay appears, toolbar shows `已预生成至`.
3. Jump beyond `readyUntil`: video auto-pauses, buffer note visible, toolbar `等待下一段…`.
4. When backend `readyUntil` covers the jump target: video resumes automatically, audio chunk URL switches, subtitle updates.
5. Cancel: backend job becomes `cancelled`; UI shows `已停止生成` and `重新生成`; no later blocks are produced.

For settings/features, also verify: UI "设置" saves and backend `/api/settings` reflects masked keys; provider `cloud` shows/hides endpoint fields; subtitle button hides/shows overlay and persists `subtitles.show`; `demucs` job result reports `backgroundMode=demucs`; diarization fallback is recorded in `result.diarization`/`speakers`.

For danmaku translation, verify: UI select offers `off`/`bilingual`/`replace` and persists `danmaku.mode`; real `.bili-danmaku-x-dm` nodes show original + ` | ` + English in bilingual mode (and adjust `--translateX` for longer text), English-only in replace mode, and original text + original `--translateX` after switching off; simulate node reuse by replacing a translated node's text and `--translateX` and confirm the new text is translated and later restored to the new values, not the old bullet. Also exercise at least one mode from the real browser tab since desktop live playback may be in use by the user.

For subtitle styling, verify on a cue that is actually visible: baseline center equals `(video.left + 0.5*w, video.top + 0.68*h)` and default font size is `clamp(w*0.0285,17,40)`; adjusting the slider to 150 changes font size ×1.5; color/background controls update computed color and `.bed-subtitle[data-background="off"]`; a real pointer drag (or CDP mouse events) changes the overlay center, position readout, and backend `subtitles.x/y` consistently; "恢复默认样式" resets font/color/background/position; a fresh profile or reload loads saved custom values and applies them when a cue renders. Avoid leaving test styles in the user's settings: snapshot settings first and restore them afterwards.

For seam changes, unit-test `extend_block_end_for_segments` and `select_block_segments` with a segment crossing the planned boundary and its tail also present in the next block's padded ASR window: the first block must include the full segment, the next block must exclude its tail by raw midpoint, and later segments must remain. For a real stream, compare the last cue text of each block with the first cue of the next block (word suffix/prefix overlap) — there should be no repeated sentence at seams; logs report `句尾跨过切块点，块尾延后 ...` when a boundary was extended. Pure music/no-speech blocks (0 cues) are normal; don't "fix" them by dubbing music. When a user reports Chinese in dubbed playback, check `cues[].text` for CJK, cue skip counts, and mixed-audio ASR first; do not assume it comes from chunk splitting.

For accent presets, verify: Settings shows clone/female defaults with the gender selector disabled, US/UK options enabled when `capabilities.edgeTts`; saving en-US/female persists in `/api/settings.tts`. A preview job must report `voice.engine="Edge TTS"`, correct `accent`/`voiceLabel`, `referenceMode="accent"`, `referenceStart/refEnd=null`, `similarity=null`, `ttsDevice="edge"`, and diarization disabled with reason `accent_mode`; logs show the accent and no `音色参考`. After switching en-GB/male, submit the same request without `force` and verify a **different job id** is created (cache fingerprint) and uses Ryan. Unit-test `EdgeTTSEngine` with a fake edge_tts transport + fake decoder since the online service may be down; keep the clone/default path as regression. Never send source audio or API key to Edge TTS.

For translation quality, verify: settings default translate provider=auto with empty base/model and `api_key_set=false`; saving provider=llm requires http(s) base_url/model, stores the key masked, preserves it on unrelated updates, clears on `clear_api_key`; UI shows/hides LLM fields for edge/auto and restores the saved provider. Unit-test `_llm_translate` with a mocked HTTP response: natural spoken-English system prompt, JSON user payload with lines and previous_context, Authorization only when key set, structured `{"translations":[...]}`/bare array parsing, wrong-count/empty rejection, LLM failure fallback to Edge when enabled and TranslationError when disabled, auto-without-config goes to free Edge. For real integration use a local mock OpenAI-compatible server: preview and stream jobs must report translationProvider=llm/translationModel, cues equal mock outputs, 0 failed; the second streamed block request must carry `previous_context_count>0`. Never use a real vendor key in tests or print it; restore the user's translate settings after testing.

If testing the live desktop, remember that a user-paused video is intentionally not auto-played; use the play button (or a trusted click) if you need to check desktop playback. All reusable commands and expected results are in `references/operations.md`.

## Reference map

- `references/architecture.md` — pipeline, block state machine, result/API shapes, playback state, tuning parameters.
- `references/operations.md` — install, model download, start/stop, extension setup, configuration, API examples, troubleshooting.

License: MIT (code). Third-party models, Bilibili content, and network translation endpoints keep their own terms; do not redistribute third-party sample media.
