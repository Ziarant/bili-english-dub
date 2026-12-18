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
                      ├─ translate.py  Edge batch endpoint (fallback MyMemory) / OpenAI-compatible LLM, glossary placeholders
                      ├─ tts.py        VoiceCloneEngine: Turbo/Multilingual, shared cache, multi-reference conditionals
                      ├─ pipeline.py   one-shot preview → dub.wav/m4a, en.srt, result.json
                      ├─ streaming.py  rolling block session → blocks/block_NNN/{audio.m4a,block.json}, growing result
                      └─ jobs.py       JSON-persisted FIFO jobs, cancelRequested flag, status transitions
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
  2. ASR a window padded by `STREAM_CONTEXT_PAD=1.2s`, raw segments only (`group=False`), via `asr.transcribe_audio` (cloud/local). In Demucs mode separate this padded stereo window first; write the resampled vocals window as ASR input and keep the resampled accompaniment to slice for this block's mix. Shift times to block-local, keep raw segments whose midpoint is in this block, then run the same short-sentence merge/split logic inside this block.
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
