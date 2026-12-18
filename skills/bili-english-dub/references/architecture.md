# Architecture

## Process overview

```text
official Bilibili Electron client (CDP :9229)     Chrome Bilibili tab (MV3)
   preload core.js + adapter.js                        content.js → background.js → localhost
                         \                              /
                          v                            v
                    FastAPI backend 127.0.0.1:8766 (one GPU-safe worker)
                      ├─ bili.py       public view/playurl → DASH audio only
                      ├─ media.py      ffmpeg slicing, loud/quiet analysis, encode mux helpers
                      ├─ transcribe.py faster-whisper large-v3-turbo (CUDA float16), word timestamps, merge/split
                      ├─ settings.py   runtime/settings.json (ASR/background/diarization/subtitles, masked public GET)
                      ├─ asr.py        local/cloud dispatcher; OpenAI-compatible multipart verbose_json + fallback
                      ├─ separate.py   optional Demucs (demucs-infer/htdemucs) vocals + accompaniment
                      ├─ diarize.py    optional polyvoice speaker turns + per-speaker references
                      ├─ danmaku.py    batch danmaku translation, language grouping, in-memory LRU cache
                      ├─ translate.py  Edge batch endpoint (fallback MyMemory) / OpenAI-compatible LLM, glossary placeholders
                      ├─ tts.py        VoiceCloneEngine: Turbo/Multilingual, shared cache, multi-reference conditionals; EdgeTTSEngine for US/UK accents
                      ├─ pipeline.py   one-shot preview → dub.wav/m4a, en.srt, result.json
                      ├─ streaming.py  rolling block session → blocks/block_NNN/{audio.m4a,block.json}, growing result
                      └─ jobs.py       JSON-persisted FIFO jobs, cancelRequested flag, status transitions, settings_fingerprint dedupe
                         server.py      REST + CORS + /api/jobs/{id}/blocks/{n}/audio
```

## Short preview (`stream=false`)

1. Resolve video metadata, download the selected audio stream (whole track), slice `[start, start+duration]` to 16k mono and 24k stereo WAV.
2. Faster-whisper with VAD and word timestamps; merge short utterances (gap ≤0.5s, ≤9.5s, at least one <2.6s) / split long ones at word boundaries.
3. Translate via glossary-protected batches. Optional OpenAI-compatible LLM via env.
4. Settings are snapshotted at job start (`settings.load_settings()`): ASR provider, background mode, diarization mode. With `cloud`, `asr.transcribe_audio` posts the 16k WAV to `{base_url}/audio/transcriptions` (`model`, `response_format=verbose_json`); errors fall back to local Whisper when `fallback_to_local` is true. With `background_mode=demucs`, separate the 24k stereo clip once, resample vocals to 16k for ASR/reference and accompaniment to 24k for mixing; with `off`, no bed is mixed.
5. Engine singleton: `ChatterboxTurboTTS.from_local(models/chatterbox-turbo, device)` if available; else `ChatterboxMultilingualTTS.from_local`. Reference selection is early clean speech; Turbo requires >5s. `prepare_reference(wav)` fixes the speaker conditioning (or caches by `key="speaker:N"` in multi-speaker mode). With `diarization_mode=auto`, polyvoice runs on vocals/original source16k, assigns turns to cues by overlap, and builds per-speaker references (min_ref+0.1s; too-short speakers map to the primary one; none valid → single reference).
6. For every cue: if multi-speaker, `engine.use_reference("speaker:N")` swaps `model.conds` → synth → similarity → if raw longer than slot, pitch-preserving atempo up to `MAX_STRETCH` (1.5) → if still beyond the allowed gap, trim tail. Mix `accompaniment` (Demucs) or gain 0.55 side channel `(L-R)/2` as background, or none when off.
7. Write `dub.wav`, `dub.m4a` (160k), `en.srt`, `result.json`. A preview result contains `audioUrl`, `cues`, and a one-item `blocks` array with `audioUrl: /api/jobs/{id}/audio`; 0.3.0 adds `backgroundMode`, `background`, `asrProvider`, `diarization`, `speakers`, `voice.referenceMode`/`speakers`.

## Rolling session (`stream=true`)

- Inputs: `bvid/url`, `start`, optional `duration` (usually omitted → through end), `source_lang`, `force`.
- `clip_end = video_duration` or `min(video_duration, start+duration)`. Must be ≥6s; max `MAX_CLIP_SECONDS` (7200s).
- Initial steps: resolve → download audio → extract full source16k/source24k for the range. Publish an initial `result` skeleton (`blocks=[]`, `cues=[]`, `readyUntil=clipStart`) while `status` is `preparing`/early `streaming`.
- For each block:
  1. `choose_block_end`: read 16k mono, 50ms RMS, smooth 3 frames, pick the lowest-energy frame near target within `[min,max]` (`target=0.0009*abs(t-target)` penalty). First block target 22s (14–32), later 30s (18–45). If remaining is within block max +1.2s, use the range end.
  2. ASR a window padded by `STREAM_CONTEXT_PAD=1.2s`, raw segments only (`group=False`), via `asr.transcribe_audio` (cloud/local). In Demucs mode separate this padded stereo window first; write the resampled vocals window as ASR input and keep the resampled accompaniment to slice for this block's mix. Before filtering, call `extend_block_end_for_segments(...)`: if an ASR segment crosses the planned boundary and ends inside the existing padded window, extend `block_end` (and `block_len`/label) to that segment's end, capped at `min(clip_len, analysis_end)`; consecutive crossing segments are chained with a loop guard. Then `select_block_segments(...)` decides ownership using the **raw, unclipped absolute midpoint** in `[cursor, block_end)` — a segment from the previous block in the next block's padded window has its midpoint before the new cursor and is excluded — then shifts by `analysis_start - cursor` and clips to the final `block_len`. This prevents a boundary segment from being clipped into both adjacent blocks (the 0.3.2 seam-duplication bug exposed by job `j-0650047e` at 160.608s). Finally run the same short-sentence merge/split logic inside this block.
  3. Translate the block's groups.
  4. Before the first block, if `diarization_mode=auto`, polyvoice runs once on the full 16k source (≤1200s; longer or errors fall back to single voice) and its summary is stored in `result.diarization`. On first speech: load shared engine. For multi-speaker candidates, build one reference per speaker from full source16k and `prepare_reference(..., key=...)`; otherwise choose the single reference as before (Demucs mode chooses it from the current vocals window). With multi-speaker, tags each cue by `diarize.assign_speakers(..., offset=cursor)` and calls `engine.use_reference` before each cue; single reference never changes mid-session.
  5. TTS each cue with retries. `speak_robust` splits punctuation/long comma sentences on failure; if still failing, log and skip (`failedSegments`) rather than aborting. `result.speakers` counts retained cues per speaker at each block boundary.
  6. Align within this block: slot = cue duration, `allowed_end ≤ next_start - 0.03`, max 1.5x atempo, trim beyond allowed. Fade 10ms, sum into a zero track of block duration.
  7. For `background_mode=demucs`, slice the precomputed accompaniment window at `(cursor-analysis_start)`; for `off`, mix no bed (`mode="off"`); otherwise read the source24k slice and mix side-channel. Encode AAC `audio.m4a` (default 96kbps), write `blocks/block_NNN/block.json`.
  8. Append a block entry and its absolute cues to `result`; set `readyUntil = block.end`; rewrite `en.srt`; persist job (`progress` 4→~99%, message includes ready clock). Only then continue to the next block.
- Loop ends: `status=done`, `progress=100`, `complete=true`, result written; `blocksCount`, `segments`, `failedSegments`, `timeStretchedSegments`, `truncatedSegments`, `elapsedSeconds`, `voice.similarity`.
- Cancellation: `JobManager.cancel` sets `cancelRequested`. `should_cancel()` is checked before ASR, before each cue and before block work; a cancelled session keeps generated blocks and becomes `status=cancelled`. `should_cancel` between blocks may still finish the current TTS cue.
- On cancellation or restart, client gets no further updates; it must not hang waiting for auto-resume forever. Client clears auto-buffer state on `cancelled`/`error`.

## Settings and optional features (0.3.0)

- `settings.load_settings()` merges the saved file over env-derived defaults; `public_settings()` removes `api_key`, adds `api_key_set` and `capabilities`, and is what `GET /api/settings` returns. `PUT /api/settings` accepts partial updates. Blank API keys keep an existing file key; `clear_api_key=true` saves an empty key; a non-empty key overwrites. Saving unrelated settings must not persist an env-only key. Settings writes are atomic (`.tmp` then replace) under a lock and apply from the next job snapshot.
- Provider choices: `background_mode` ∈ `{off, side_channel, demucs}`, `diarization_mode` ∈ `{off, auto}`, ASR `provider` ∈ `{local, cloud}`. Selecting Demucs/polyvoice without the module or weights is rejected with a 400. Cloud requires an http(s) base URL and a non-empty model; `asr.timeout_seconds` is clamped 10–600s (default 120).
- Cloud ASR response must contain `segments` with `start/end/text` (optional `words`, `avg_logprob`, `no_speech_prob`); missing segments is a clear error. Language names like "chinese"/"english" normalize to `zh`/`en`. Requests never log headers; the key appears only in the Authorization header. Device is `cloud`; local fallback sets `device="local-fallback"`.
- TTS multi-reference: `VoiceCloneEngine._reference_cache[key]` stores `model.conds`, the reference embedding, path and meta; `use_reference(key)` swaps `model.conds` (and restores the matching embedding for similarity) without reloading the model. `prepare_conditionals` is called once per qualifying speaker; failures fall back to single voice rather than killing the job. This relies on Chatterbox `generate()` using `self.model.conds` at call time; conditions are not serialized to result JSON.
- UI: `core.js` loads settings on init/health recovery, builds a collapsed `<details class="bed-settings">`, applies capabilities by disabling unavailable options, shows cloud fields only for `provider=cloud`, and keeps `api_key` input blank with a placeholder; the subtitle button and settings checkbox both call `applySubtitleVisibility` and persist `{subtitles:{show}}`. Hiding calls `hideSubtitle()`; `showCue` returns early while `showSubtitles` is false. Desktop/extension adapters expose `getSettings`/`saveSettings`; extension background maps `BED_GET_SETTINGS`/`BED_SAVE_SETTINGS` to `GET/PUT /api/settings`.

### Stream result shape (public subset)

```json
{
  "streaming": true, "complete": false,
  "audioUrl": null, "subtitleUrl": "/api/jobs/{id}/subtitles",
  "duration": 259.088, "clipStart": 0.0, "clipEnd": 259.088,
  "readyUntil": 86.875,
  "blocks": [
    {"index": 2, "start": 60.2, "end": 86.875, "duration": 26.675,
     "audioUrl": "/api/jobs/{id}/blocks/2/audio", "cues": [], "segments": 5}
  ],
  "cues": [{"start": 0.0, "end": 4.2, "text": "..."}],
  "segments": 15, "failedSegments": 0,
  "voice": {"engine": "Chatterbox Turbo", "backend": "...", "device": "cuda",
            "referenceStart": 13.33, "referenceEnd": 22.12, "similarity": 0.739},
  "ttsDevice": "cuda", "asrDevice": "cuda"
}
```

`readyUntil` is absolute video time, not local. `blocks[].start`/`end` and `cues` are absolute too. The client computes local block time as `video.currentTime - block.start`.

## Frontend playback state (`extension/core.js`)

- State fields: `chunks` (current `result.blocks`), `readyUntil`, `appliedJobId`, `audioChunkKey`, `autoPausedForBuffer`, `resumeAfterBuffer`, `resumeAfterFirstChunk`, `bufferNote`, `cues`, `clipStart/clipEnd/clipDuration`.
- `chunksForJob` uses result.blocks if present, otherwise adapts legacy preview jobs via `result.audioUrl` (one synthetic block).
- `renderJob` refreshes cues/blocks whenever `job.result` exists (including `streaming`/`cancelled` partial results), toggles the cancel button for active stream jobs, and shows `已预生成至` progress. It does not require `status=done` to show controls when there are blocks.
- `startPolling` (900ms): when a stream job first has blocks, calls `applyDubbing(job, true)`; on `done` stops polling; on `cancelled/error` clears auto-buffer waiting and stops.
- `startJobFromControls`: stream ranges set `stream=true`; `stream_full` seeks to 0 before pausing, `stream_current` captures current time. It remembers whether the video was playing (`resumeAfterFirstChunk`) so the first block can resume playback; a user-paused video stays paused.
- `syncPlayback` every 100ms: selects `chunkAt(t)`. If the range is active but no block covers `t`, pauses video, sets `autoPausedForBuffer` only while the job is active, shows the note and toolbar `buffering`. If a block is available it sets original gain 0, loads `adapter.audioUrl(job, chunk)` if the chunk key changed, seeks local `t - chunk.start`, and plays/pauses with the video. Crossing a boundary swaps the audio source. `refreshFromJob` will call `syncPlayback` when new blocks arrive and auto-resume is pending.
- `stopDubbing` restores original audio and clears buffer-wait flags; `cancelActiveJob` POSTs `/cancel`; `handleIdentityChange` cancels an active server session before loading another page's saved job.
- Desktop adapter `audioUrl(job, block)` → `apiBase + block.audioUrl`; extension adapter returns cached blob URLs keyed `jobId:blockIndex`. `extension/content.js` asks the worker to GET `/api/jobs/...` audio (worker whitelists `/api/jobs/{id}/audio` and `/blocks/{n}/audio`) and turns base64 into `blob:`.

## Engine configuration and performance notes

- `BILI_DUB_TTS=auto`: Turbo first if `TURBO_REQUIRED` files exist; if Turbo loading raises, tries Multilingual if files exist. Forced `turbo` does not silently switch to Multilingual.
- Reference constraints: Turbo >5.05s; Multilingual can use shorter. `VoiceCloneEngine.prepare_reference` caches `reference_embedding` via `model.ve.embeds_from_wavs` (resampled to 16k). Similarity is cosine, not human MOS.
- Runtime patches: bypass Chinese Cangjie segmentation by replacing `ChineseCangjieConverter`; use Perth `DummyWatermarker` if `PerthImplicitWatermarker` unavailable (local prototype; output has no official watermark).
- On RTX 3060 12GB: Turbo microbenchmark RTF ~0.49; warmed rolling block RTF 0.21–0.44 on the 259s video and 0.69–0.76 on the first 120s of BV1R119zgEAs (after 0.2.1 warmup, 16.5s first block, 88.5s total for 120s). Turbo cold load was 100s+ after a long idle period before 0.2.1, which is why startup prewarm exists. Multilingual is ~3x slower and had 0.87 vs Turbo ~0.83 similarity in the earlier 45s preview comparison. Do not generalize these numbers to other GPUs.
- `pipeline` and `streaming` share both engines: `tts.get_shared_engine()` caches the TTS model and `transcribe.get_shared_recognizer()` caches Whisper. `JobManager` has one worker thread; before taking jobs it calls `_warmup_models()` (unless `BILI_DUB_PREWARM=0`) to load Whisper and Turbo. `/health.warmup` reports `starting|loading|ready|error|disabled`. Warmup failures are logged and do not stop the worker.

## Compatibility details worth preserving

- API `POST /api/jobs` accepts both preview and `stream: true`; old saved jobs without `kind` are preview jobs (code uses `job.kind=="stream" || result.streaming`).
- `GET /api/jobs/{id}/subtitles` and `/manifest` may return partial data as soon as result cues exist; `/audio` and `/wav` still require `done`.
- `audioUrl` for preview remains valid; stream blocks use the `/blocks/{index}/audio` endpoint.
- `progress` for a stream means coverage percent, not "job time"; do not interpret 100% progress while status is streaming as completed.

## English accent presets and job cache fingerprint (0.3.4)

- Settings: `tts = {accent: "clone"|"en-US"|"en-GB", gender: "female"|"male"}`, defaults `clone`/`female`. Env defaults `BILI_DUB_TTS_ACCENT` / `BILI_DUB_TTS_GENDER`. UI rows “英语口音” and “合成声音”; the gender select is disabled for clone or when `capabilities.edgeTts` is false. `settings.normalize_accent` canonicalizes `en-us`/`en-gb`; invalid accents/genders are ignored on merge.
- Clone path (default): `get_tts_engine(tts_settings, log, tts_engine)` returns the supplied/shared `VoiceCloneEngine`; pipeline/streaming reference selection and multi-speaker logic are unchanged.
- Edge path: `EdgeTTSEngine` subclasses `VoiceCloneEngine` and inherits `speak_robust` (split sentences/retry). `EDGE_VOICES` maps en-US/female→en-US-AriaNeural (Aria), en-US/male→en-US-GuyNeural (Guy), en-GB/female→en-GB-SoniaNeural (Sonia), en-GB/male→en-GB-RyanNeural (Ryan). `load()` imports `edge_tts` (requirements pin `edge-tts==7.4.2`) or raises a clear TTSError. `speak()` runs `asyncio.run(Communicate(clean, voice, rate="+0%", volume="+0%").save(tmp .mp3))`, decodes with `media.extract_audio` to 24k mono WAV, removes the temp mp3 in `finally`, peak-limits to 0.985. `prepare_reference`/`use_reference` are no-ops; `similarity_to_reference` returns 0.0 internally because VoiceEncoder similarity is not applicable.
- Pipeline/streaming: when accent is en-US/en-GB, skip diarization (`result.diarization.enabled=false`, `reason="accent_mode"`) and skip original-reference/multi-speaker setup; do not require ≥6s remaining audio for a reference. Result voice: `engine="Edge TTS"`, `backend="Edge TTS (label)"`, `accent`, `voiceLabel`, `referenceMode="accent"`, `referenceStart=null`, `referenceEnd=null`, `similarity=null`, `similarityApplicable=false`. Logs show the selected accent instead of a cosine score. The default clone path still uses Chatterbox and local reference audio. Only translated English text is sent to Edge TTS (no source audio, no API key).
- Cache fingerprint: `jobs.settings_fingerprint()` hashes ASR provider/base_url/model/fallback_to_local, background_mode, diarization_mode, tts.accent and tts.gender (sha256, first 16 hex chars) and is appended to `JobManager._dedupe_key`. It must never include API keys or display-only settings (subtitles/danmaku/style), so changing accent/background/diarization/ASR creates a new task even when the UI sends `force=false`, while subtitle/danmaku styling does not invalidate generated audio. Observed bug: before 0.3.4, switching to US via the extension and clicking generate reused an old clone job (3s “done”) because the dedupe key lacked settings.
- Verification: 42 unit tests (accent settings/validation, engine mapping/selection, Edge speak with a fake transport+decoder and temp mp3 cleanup, settings fingerprint audio-vs-display fields). UI Chromium extension: initial clone/female with disabled gender, saved en-US/female via UI, backend persisted and gender enabled. Real previews: `j-061a9fed` en-US/female Aria (20s, 2 cues, 0 failed, ttsDevice=edge, similarity null, diarization accent_mode); switching to en-GB/male and submitting the same request with `force=false` created new `j-def362c1` (Ryan, 20s, 2 cues, 0 failed). After tests, tts was restored to clone/female; other user settings were not overwritten.
- Limits: US/UK use online Edge TTS voices and do not preserve the original speaker timbre; network is required. Edge failures follow existing per-cue retry/skip behavior. Clone remains the offline/original-timbre option. `similarity` is null for accent presets.

## Danmaku translation (0.3.1)

- Scope: Bilibili's modern bpx player renders ordinary danmaku as DOM `.bili-danmaku-x-dm` elements inside `.bpx-player-row-dm-wrap` (verified in the desktop client and Chromium web player). A processable bullet has direct text only (no element children). Advanced/SVG-rich bullets, canvas-rendered danmaku and burned-in subtitles cannot be edited by this mechanism.
- Setting: `settings["danmaku"]["mode"] ∈ {off, bilingual, replace}` (default `off`; env default `BILI_DUB_DANMAKU_MODE`). It is independent from dubbing jobs; `applySettingsToUi` writes the select, calls `setDanmakuMode()`, and saving settings makes it take effect immediately without regenerating audio.
- Backend: `POST /api/danmaku/translate` takes `{"texts": [...]}` (list of strings, max 20, normalized to max 300 chars each). `backend/danmaku.py` skips pure Latin/digits/symbols, groups Chinese (`zh`), Japanese (`ja`, kana present) and Korean (`ko`, Hangul) lines, calls the existing `translate.translate_texts` provider chain, dedupes identical texts, and caches results in an in-memory `OrderedDict` LRU (2000 entries). Response: `translations` (same order/length), `provider`, `translated`, `cached`. ValueError → 400; provider failure → 502. It never writes danmaku to job records.
- Frontend observer (`extension/core.js`): `setDanmakuMode()` creates a `MutationObserver` on `document.documentElement` with `childList`, `subtree`, and `characterData`. New elements matching `.bili-danmaku-x-dm` are processed; added text nodes trigger processing of their danmaku parent; characterData mutations are checked. Nodes are keyed by normalized source text; to translate a batch the queue collects 12 unique keys, pending nodes per key, and flushes to `adapter.translateDanmaku(keys)`. Cached translations apply immediately and are limited to 600 per page. Failures set a 15s cooldown per key, then rescan.
- Text modes: bilingual result = `original + " | " + english`; replace result = `english` (only if it contains an ASCII letter and is non-empty). Untranslatable or failed lines stay original. The per-node state keeps original text, `originalTx`, applied `finalText`, `appliedTx`, queued/applied flags in a WeakMap; an applied-node set (pruned when large) supports restore.
- Animation: rolling bullets animate `--translateX` from 0; the original final value already includes the original width and a margin. When text becomes wider, after measuring widths the code sets `--translateX = originalTx - (newWidth - oldWidth)` so the longer text fully exits. Fixed/top bullets keep position variables untouched.
- Node reuse (critical): Bilibili recycles `.bili-danmaku-x-dm` DOM nodes for later bullets, replacing text via characterData or new text nodes. `resetDanmakuStateIfExternal()` compares current text with expected (`finalText` when applied, otherwise `original`); on mismatch it drops the old WeakMap state and removes the node from the applied set. It restores the old `--translateX` only if the current inline value still equals `appliedTx` (ours); if Bilibili has already recalculated it, the new value is preserved. In-flight batch completion checks the node's current `state.key === key`, so old translations are never applied to reused nodes.
- Restore/off: `setDanmakuMode` cancels flush/retry timers, clears pending/queue, restores applied nodes to their original text and original `--translateX` (dropping state if the DOM already changed externally), disconnects when `off`, and otherwise rescans existing nodes (so switching bilingual ↔ replace reuses the translation cache).
- Adapters: desktop `adapter.translateDanmaku(texts)` → POST with 30s timeout; extension `content.js` sends `BED_TRANSLATE_DANMAKU`, `background.js` forwards to the backend. The UI row is labelled 弹幕翻译 with options off / bilingual / replace and a hint that text is sent to the translation service and only DOM danmaku are supported.
- Validation evidence: 9 real Chinese danmaku translated via module in ~1.09s with second-call cache hits; HTTP 3 lines ~0.5s, cache call 26ms; Chromium extension had 4/4 frozen visible nodes bilingual, 5/5 English-only after replace, original texts and `--translateX` restored after off; simulated node reuse was re-translated and restored to the new text/new tx. Desktop client was read-only checked for the UI and same DOM class while its playback was in use.

## Subtitle overlay style and drag (0.3.2)

- Settings shape: `subtitles = {show, font_scale, color, background, x, y}`. Defaults: `show=true, font_scale=1.0, color="#FFFFFF", background=true, x=0.5, y=0.68` (matches the old overlay position/look). Backend clamps `font_scale` 0.6–1.8, `x` 0.08–0.92, `y` 0.06–0.94; accepts only `#RRGGBB` (stored uppercase) and finite numbers, ignores invalid values, and merges partial updates (show-only never resets style). `applySettingsToUi` normalizes into `S.subtitleStyle`, fills the controls and repositions an already-visible overlay; `persistSubtitleStyle(patch)` saves full style fields and does not overwrite newer local state from a late response.
- Geometry (`positionSubtitle(rect)`): the overlay's normalized **center** is `(rect.left + x*rect.width, rect.top + y*rect.height)`, CSS `.bed-subtitle` uses `transform: translate(-50%,-50%)`. Width is `max(120, min(0.84*rect.width, 2*min(x,1-x)*rect.width - 14))`, so at the default x=0.5 it equals the old 0.84w; toward edges it narrows and wraps instead of overflowing. Font px = `clamp(rect.width*0.0285*font_scale, 14, 96)`; text color from style.color; `data-background="off"` makes `.bed-subtitle-text` background/border/shadow transparent. Default font at 872px video width is 24.852px.
- Pointer interaction: `.bed-subtitle` has `pointer-events:none`; only `.bed-subtitle-text` is auto/cursor-move/touch-action:none, so the wide transparent container never blocks clicks on the video. Pointer listeners live on the container (events bubble from the text). `onSubtitlePointerDown` records pointerId, start clientX/Y, start normalized x/y and video rect; calls `setPointerCapture` in try/catch and sets drag state/class. `onSubtitlePointerMove` converts client deltas to normalized deltas, clamps to x 0.08–0.92 / y 0.06–0.94, updates `S.subtitleStyle`, controls and calls positionSubtitle. `onSubtitlePointerEnd` always clears drag/class/capture; if moved it auto-saves x/y via `persistSubtitleStyle`, otherwise just repositions. `hideSubtitle()` returns early while a drag is active so a cue boundary cannot hide the overlay mid-drag; the next tick restores normal show/hide. `dragstart` is prevented.
- Settings UI (inside the collapsed “设置” details, after “显示英语字幕”): sub-header “字幕样式”, range input `.bed-range` 60–180 step 5 with live percentage label, color input `.bed-color` (value lowercased by browser), checkbox “显示半透明深色字幕底”, readout “水平 xx% · 垂直 yy%”, hint that the subtitle can be dragged on the video and saves automatically, and button “恢复默认样式” resetting `font_scale=1.0,color=#FFFFFF,background=true,x=0.5,y=0.68`. `input` events preview live; `change` events call persistSubtitleStyle. The existing “保存设置” payload includes the full subtitle style plus show.
- CSS additions: `.bed-subtitle.dragging .bed-subtitle-text` highlight; `.bed-subtitle[data-background="off"] .bed-subtitle-text` transparent background/border/shadow; `.bed-settings-subhead`, `.bed-setting-inline`, `.bed-setting-value`, `.bed-range`, `.bed-color`, `.bed-reset-style`.
- Desktop loading nuance: after a bridge restart, a plain `location.reload()` on an existing Electron player page may be restored from cache with the old `__biliEnDubCore`; bridge `ensureInjected` sees the old core and skips injection (config CSS updates separately). A real navigation (e.g. adding a harmless cache-busting query param) loads the new core. This was observed while moving from 0.3.1 to 0.3.2; not a normal UX flow, but useful when validating updates on a live desktop client.
- Validation evidence (Chromium extension + CDP real mouse events, 30s preview with 5 cues): baseline 24.852px/rgb(255,255,255)/rgba(6,9,17,0.8), center (493.5,501.9) on 872×491 video; UI 150% slider → 37.278px, color #FFD400 → rgb(255,212,0), backdrop off → transparent; drag to (319.1,305.5) = normalized (0.30,0.28), readout and backend x/y 0.3/0.28; reset returns 24.852px/#FFFFFF/dark backdrop/(0.5,0.68) and backend defaults. Fresh profile loaded saved 120%/#00FFAA/no backdrop/(0.25,0.30); after enabling subtitles.show in UI, rendered 29.8224px/rgb(0,255,170)/transparent at expected center (275.5,315.3). Desktop 0.3.2 UI/controls were read-only verified after real navigation; user settings were restored from a snapshot (show=false, danmaku=replace, default style).
