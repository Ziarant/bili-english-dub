"""Rolling long-video dubbing: prepare one independent audio block at a time.

Each block ends at a quiet point and is published as soon as it is ready, so a
player can start after the first block while the rest is generated ahead of
playback. The result JSON grows incrementally (blocks, cues, readyUntil).
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from . import asr as asr_provider, bili, config, diarize, media, separate, settings, transcribe, translate
from .pipeline import PipelineError
from .tts import TTSError, VoiceCloneEngine, get_tts_engine


SR = 24000
ASR_SR = 16000


class _Cancelled(Exception):
    pass


def _read_slice(path: str | Path, sr: int, start_s: float, dur_s: float) -> np.ndarray:
    info = sf.info(str(path))
    start_i = max(0, int(round(start_s * sr)))
    frames = max(0, min(info.frames - start_i, int(round(dur_s * sr))))
    if frames <= 0:
        return np.zeros(0, dtype=np.float32)
    data, _ = sf.read(
        str(path), start=start_i, frames=frames, dtype="float32", always_2d=False
    )
    return np.asarray(data, dtype=np.float32)


def choose_block_end(
    source16k: Path,
    cursor: float,
    clip_len: float,
    *,
    target: float,
    min_block: float,
    max_block: float,
) -> float:
    """Pick a block end near ``target`` at the lowest-energy point available."""
    remaining = clip_len - cursor
    if remaining <= max_block + 1.2:
        return clip_len
    window = min(max_block, remaining)
    data = _read_slice(source16k, ASR_SR, cursor, window)
    frame = int(0.05 * ASR_SR)  # 50 ms
    n = len(data) // frame
    if n < 5:
        return min(clip_len, cursor + max(min_block, min(target, remaining)))
    rms = np.sqrt(np.mean(data[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    smooth = np.convolve(rms, np.ones(3) / 3.0, mode="same")
    times = (np.arange(n) + 0.5) * 0.05
    lo = min(min_block, max(1.0, remaining - 0.5))
    hi = min(max_block, remaining - 0.5)
    mask = (times >= lo) & (times <= hi)
    if not mask.any():
        return min(clip_len, cursor + hi)
    indices = np.flatnonzero(mask)
    score = smooth[indices] + 0.0009 * np.abs(times[indices] - target)
    chosen = float(times[indices[int(np.argmin(score))]])
    return cursor + min(max(chosen, lo), hi)


def _shift_segment(seg: dict, offset: float, block_len: float) -> dict | None:
    start = float(seg["start"]) + offset
    end = float(seg["end"]) + offset
    if end <= 0.04 or start >= block_len - 0.06:
        return None
    start = max(0.0, start)
    end = min(block_len, end)
    if end - start < 0.12:
        return None
    words = []
    for word in seg.get("words") or []:
        ws = max(0.0, float(word["start"]) + offset)
        we = min(block_len, float(word["end"]) + offset)
        if we > 0:
            words.append({"word": word["word"], "start": ws, "end": max(ws + 0.01, we)})
    return {**seg, "start": start, "end": end, "words": words}


def extend_block_end_for_segments(
    segments: list[dict],
    analysis_start: float,
    cursor: float,
    block_end: float,
    analysis_end: float,
    clip_len: float,
) -> float:
    """Extend a block boundary to the end of any ASR segment crossing it.

    The ASR window already contains ``STREAM_CONTEXT_PAD`` seconds beyond the
    planned end. Using that tail avoids cutting a sentence in half (and then
    dubbing it twice in adjacent blocks).
    """
    boundary = max(float(block_end), float(cursor) + 0.1)
    limit = max(boundary, min(float(clip_len), float(analysis_end)))
    changed = True
    guard = 0
    while changed and guard < 64:
        changed = False
        guard += 1
        for seg in segments:
            try:
                start = float(analysis_start) + float(seg["start"])
                end = float(analysis_start) + float(seg["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if end <= float(cursor) + 0.01 or start >= boundary - 0.001:
                continue
            if end > boundary + 0.001:
                candidate = min(end, limit)
                if candidate > boundary + 0.001:
                    boundary = candidate
                    changed = True
    return boundary


def select_block_segments(
    segments: list[dict],
    analysis_start: float,
    cursor: float,
    block_end: float,
    block_len: float,
) -> list[dict]:
    """Select and shift segments owned by this block using the raw midpoint.

    Ownership is decided before clipping. A segment crossing a boundary must
    never have its clipped midpoint fall inside both adjacent blocks.
    """
    offset = float(analysis_start) - float(cursor)
    selected: list[dict] = []
    for seg in segments:
        try:
            start = float(analysis_start) + float(seg["start"])
            end = float(analysis_start) + float(seg["end"])
        except (KeyError, TypeError, ValueError):
            continue
        midpoint = (start + end) / 2.0
        if midpoint < float(cursor) or midpoint >= float(block_end):
            continue
        shifted = _shift_segment(seg, offset, block_len)
        if shifted:
            selected.append(shifted)
    return selected


def _fmt_clock(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _align_block(
    cues: list[dict],
    block_len: float,
    out_dir: Path,
    log,
) -> tuple[np.ndarray, list[dict], int, int]:
    """Place synthesized local cues into a block track. Cues must be sorted."""
    n_samples = int(round(block_len * SR))
    track = np.zeros(n_samples, dtype=np.float32)
    aligned: list[dict] = []
    stretch_count = 0
    truncated_count = 0
    for index, cue in enumerate(cues):
        raw_wav = Path(cue["raw_wav"])
        raw_duration = float(cue["raw_duration"])
        start = float(cue["start"])
        end = float(cue["end"])
        slot = max(0.2, end - start)
        next_start = (
            float(cues[index + 1]["start"]) if index + 1 < len(cues) else block_len
        )
        allowed_end = min(block_len, max(start + 0.3, next_start - 0.03))
        allowed_dur = max(0.3, allowed_end - start)
        fitted_wav = raw_wav
        if raw_duration > slot * 1.015:
            ratio = min(raw_duration / slot, config.MAX_STRETCH)
            if ratio > 1.015:
                fitted_wav = out_dir / f"cue_{index:03d}_fit.wav"
                media.time_stretch(raw_wav, fitted_wav, ratio, SR)
                stretch_count += 1
                log(
                    f"  对齐 {index + 1}: {raw_duration:.2f}s -> 槽 {slot:.2f}s，"
                    f"变速 x{ratio:.2f}"
                )
        fitted, fitted_sr = sf.read(str(fitted_wav), dtype="float32", always_2d=False)
        if fitted.ndim > 1:
            fitted = fitted.mean(axis=1)
        if fitted_sr != SR:
            import librosa  # noqa: PLC0415

            fitted = librosa.resample(fitted, orig_sr=fitted_sr, target_sr=SR)
        fitted = np.asarray(fitted, dtype=np.float32)
        allowed_samples = int(allowed_dur * SR)
        was_truncated = len(fitted) > allowed_samples + int(0.02 * SR)
        fitted = fitted[: min(len(fitted), allowed_samples)].copy()
        if was_truncated:
            truncated_count += 1
            log(
                f"  对齐 {index + 1}: 最大变速后 {len(fitted) / SR:.2f}s "
                f"超过上限 {allowed_dur:.2f}s，尾部截断"
            )
        fade = min(240, len(fitted) // 4)
        if fade > 0:
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
            fitted[:fade] *= ramp
            fitted[-fade:] *= ramp[::-1]
        offset = int(round(start * SR))
        write_n = min(len(fitted), max(0, n_samples - offset))
        if write_n > 0:
            track[offset : offset + write_n] += fitted[:write_n]
        aligned.append(
            {
                **cue,
                "tts_final_duration": round(write_n / SR, 3),
                "aligned_end": round(start + write_n / SR, 3),
            }
        )
    peak = float(np.max(np.abs(track))) if track.size else 0.0
    if peak > 0.98:
        track *= 0.98 / peak
    return track, aligned, stretch_count, truncated_count


def _choose_reference(
    source16k: Path,
    clip_len: float,
    cursor: float,
    cues: list[dict],
    engine: VoiceCloneEngine,
    dest: Path,
) -> tuple[float, float, float]:
    min_ref = 5.3 if engine.backend == "turbo" else 2.5
    single = [
        cue for cue in cues
        if min_ref <= float(cue["end"]) - float(cue["start"]) <= 10.5
    ]
    if single:
        chosen = max(single, key=lambda c: float(c["end"]) - float(c["start"]))
        ref_start = cursor + float(chosen["start"])
        ref_dur = min(9.5, max(min_ref + 0.2, float(chosen["end"]) - float(chosen["start"])))
    else:
        ref_start = cursor + max(0.0, float(cues[0]["start"]) - 0.1)
        ref_dur = min(9.5, clip_len - ref_start)
        if ref_dur < (5.4 if engine.backend == "turbo" else 1.5):
            ref_start = max(0.0, min(ref_start, clip_len - (6.5 if engine.backend == "turbo" else 3.0)))
            ref_dur = min(9.5, clip_len - ref_start)
    ref_dur = max(0.5, min(ref_dur, clip_len - ref_start))
    data = _read_slice(source16k, ASR_SR, ref_start, ref_dur)
    media.write_wav(dest, data, ASR_SR)
    return ref_start, ref_start + len(data) / ASR_SR, len(data) / ASR_SR


def run_stream_session(
    job_id: str,
    request: dict,
    cookies,
    workdir: Path,
    progress,
    log,
    *,
    should_cancel=None,
) -> dict:
    """Prepare a long clip and publish blocks as they become ready."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    should_cancel = should_cancel or (lambda: False)
    session_t0 = time.time()

    bvid = request.get("bvid") or bili.extract_bvid(request.get("url"))
    if not bvid:
        raise PipelineError("没有找到 BV 号")
    page = int(request.get("page") or bili.page_from_url(request.get("url")) or 1)
    job_settings = settings.load_settings()
    job_asr = job_settings["asr"]
    job_translate = job_settings.get("translate") or {}
    bg_mode = job_settings["background_mode"]
    diar_mode = job_settings["diarization_mode"]
    tts_cfg = job_settings.get("tts") or {}
    accent = str(tts_cfg.get("accent") or "clone")
    progress("preparing", 2, "解析视频信息与音频流…")
    meta = bili.resolve_video(bvid, page, cookies, request.get("url"))
    video_duration = float(meta.get("duration") or 0.0)
    if video_duration <= 1.0:
        raise PipelineError("视频时长无效")
    clip_start = min(
        max(0.0, float(request.get("start") or 0.0)), max(0.0, video_duration - 0.5)
    )
    duration_req = request.get("duration")
    clip_end = (
        video_duration
        if duration_req is None
        else min(video_duration, clip_start + float(duration_req))
    )
    planned_len = clip_end - clip_start
    if planned_len < 6.0:
        raise PipelineError("离视频结尾不足 6 秒，无法建立流式配音；请从更早位置开始，或使用短片段试听")
    if planned_len > config.MAX_CLIP_SECONDS:
        raise PipelineError(
            f"片段长度 {planned_len:.0f}s 超过上限 {config.MAX_CLIP_SECONDS:.0f}s"
        )
    meta_public = {key: value for key, value in meta.items() if key != "stream"}
    meta_public.update(
        clipStart=round(clip_start, 3),
        clipEnd=round(clip_end, 3),
        plannedDuration=round(planned_len, 3),
        streaming=True,
    )
    (workdir / "source.json").write_text(
        json.dumps(meta_public, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    result = {
        "streaming": True,
        "complete": False,
        "audioUrl": None,
        "subtitleUrl": f"/api/jobs/{job_id}/subtitles",
        "duration": round(planned_len, 3),
        "clipStart": round(clip_start, 3),
        "clipEnd": round(clip_end, 3),
        "readyUntil": round(clip_start, 3),
        "blocks": [],
        "cues": [],
        "sourceLanguage": None,
        "targetLanguage": "en",
        "voice": None,
        "background": None,
        "backgroundMode": bg_mode,
        "speakers": [],
        "diarization": {"mode": diar_mode, "enabled": False},
        "asrProvider": job_asr.get("provider"),
        "translationProvider": job_translate.get("provider"),
        "translationModel": job_translate.get("model") or None,
        "segments": 0,
        "failedSegments": 0,
        "timeStretchedSegments": 0,
        "truncatedSegments": 0,
        "ttsDevice": None,
        "asrDevice": None,
    }
    progress(
        "preparing", 4, "视频信息已解析，下载整段原声音频…",
        meta=meta_public, result=result,
    )
    log(
        f"流式会话: {bvid} P{page} | 原片 {video_duration:.1f}s | "
        f"生成范围 {clip_start:.1f}s → {clip_end:.1f}s ({planned_len:.1f}s)"
    )

    source_m4s = workdir / "source.m4s"
    bili.download_audio(meta["stream"], source_m4s, cookies, log)
    progress("preparing", 6, "解码原声音轨…", result=result)
    source16k = workdir / "source16k.wav"
    source24k = workdir / "source24k.wav"
    media.extract_audio(
        source_m4s, source16k, sr=ASR_SR, channels=1,
        start=clip_start, duration=planned_len,
    )
    media.extract_audio(
        source_m4s, source24k, sr=SR, channels=2,
        start=clip_start, duration=planned_len,
    )
    clip_len = min(media.wav_duration(source16k), media.wav_duration(source24k))
    if clip_len < 6.0:
        raise PipelineError("实际音频不足 6 秒，无法建立流式配音")
    clip_end = round(clip_start + clip_len, 3)
    result.update(
        duration=round(clip_len, 3),
        clipEnd=clip_end,
        readyUntil=round(clip_start, 3),
    )
    meta_public["clipEnd"] = clip_end
    meta_public["duration"] = round(clip_len, 3)
    log(f"整段音频就绪: {clip_len:.1f}s；开始按块预生成（首块目标约 {config.STREAM_FIRST_TARGET:.0f}s，之后约 {config.STREAM_TARGET:.0f}s）")

    speaker_info: dict = {"enabled": False, "num_speakers": 1, "turns": []}
    if diar_mode == "auto" and accent == "clone":
        progress(
            "preparing", 7, "分析说话人（polyvoice）…",
            result=result, meta=meta_public,
        )
        try:
            speaker_info = diarize.diarize_file(source16k, log=log)
            result["diarization"] = {
                "mode": diar_mode,
                **{
                    key: speaker_info.get(key)
                    for key in ("enabled", "num_speakers", "engine", "elapsed", "reason")
                    if key in speaker_info
                },
            }
        except Exception as exc:  # noqa: BLE001 - optional analysis must not fail the dub
            log(f"说话人区分失败，回退单音色: {str(exc)[:220]}")
            speaker_info = {
                "enabled": False,
                "num_speakers": 1,
                "turns": [],
                "error": str(exc)[:220],
            }
            result["diarization"] = {
                "mode": diar_mode,
                "enabled": False,
                "error": str(exc)[:220],
            }
    elif diar_mode == "auto":
        result["diarization"] = {
            "mode": diar_mode,
            "enabled": False,
            "reason": "accent_mode",
        }

    engine: VoiceCloneEngine | None = None
    accent_mode = False
    reference_ready = False
    ref_abs_start = ref_abs_end = 0.0
    use_multi = False
    speaker_key_by_id: dict[int, str] = {}
    speaker_summary: list[dict] = []
    primary_speaker = 0
    sims: list[float] = []
    failed_count = 0
    total_stretch = 0
    total_truncated = 0
    translation_context: list[dict] = []
    cursor = 0.0
    block_index = 0

    def publish(result_value: dict, status: str, percent: int, message: str):
        progress(
            status,
            max(0, min(100, int(percent))),
            message,
            result=result_value,
            meta=meta_public,
        )

    try:
        while cursor < clip_len - 0.1:
            if should_cancel():
                raise _Cancelled()
            is_first = block_index == 0
            target = config.STREAM_FIRST_TARGET if is_first else config.STREAM_TARGET
            min_block = config.STREAM_FIRST_MIN if is_first else config.STREAM_MIN
            max_block = config.STREAM_FIRST_MAX if is_first else config.STREAM_MAX
            block_end = choose_block_end(
                source16k, cursor, clip_len,
                target=target, min_block=min_block, max_block=max_block,
            )
            block_len = block_end - cursor
            if block_len < 0.1:
                break
            if clip_len - block_end < 0.65 and clip_len - cursor <= max_block + 1.5:
                block_end = clip_len
                block_len = block_end - cursor
            bdir = workdir / "blocks" / f"block_{block_index:03d}"
            bdir.mkdir(parents=True, exist_ok=True)
            block_started = time.time()
            label = f"{_fmt_clock(clip_start + cursor)}–{_fmt_clock(clip_start + block_end)}"
            publish(
                result, "streaming",
                int(4 + 94 * cursor / clip_len),
                f"准备 {label} 的英语配音（识别原声）…",
            )
            log(f"[块 {block_index}] {label} ({block_len:.1f}s): 识别与翻译")

            # --- ASR on a padded window. In Demucs mode separate this window first.
            pad = config.STREAM_CONTEXT_PAD
            analysis_start = max(0.0, cursor - pad)
            analysis_end = min(clip_len, block_end + pad)
            accomp_window = None
            if bg_mode == "demucs":
                publish(
                    result, "streaming",
                    int(4 + 94 * cursor / clip_len),
                    f"分离 {label} 的人声与伴奏（Demucs）…",
                )
                window_stereo = _read_slice(
                    source24k, SR, analysis_start, analysis_end - analysis_start
                )
                if window_stereo.ndim != 2 or window_stereo.shape[1] < 2:
                    mono_window = window_stereo.mean(axis=1) if window_stereo.ndim > 1 else window_stereo
                    window_stereo = np.column_stack([mono_window, mono_window])
                stems = separate.separate_stereo(window_stereo, SR, log=log)
                vocals16 = separate.resample_mono(
                    stems["vocals"].mean(axis=1), stems["sr"], ASR_SR
                )
                accomp_window = separate.resample_stereo(
                    stems["accompaniment"], stems["sr"], SR
                )
                analysis_wav = bdir / "vocals_window16k.wav"
                media.write_wav(analysis_wav, vocals16, ASR_SR)
                window_voice_ref = analysis_wav
            else:
                analysis_data = _read_slice(
                    source16k, ASR_SR, analysis_start, analysis_end - analysis_start
                )
                analysis_wav = bdir / "analysis.wav"
                media.write_wav(analysis_wav, analysis_data, ASR_SR)
                window_voice_ref = source16k
            asr = asr_provider.transcribe_audio(
                analysis_wav,
                language=request.get("source_lang") or None,
                log=log,
                group=False,
                config=job_asr,
            )
            planned_block_end = block_end
            block_end = extend_block_end_for_segments(
                asr.get("segments") or [],
                analysis_start=analysis_start,
                cursor=cursor,
                block_end=block_end,
                analysis_end=analysis_end,
                clip_len=clip_len,
            )
            if block_end > planned_block_end + 0.001:
                block_len = block_end - cursor
                label = f"{_fmt_clock(clip_start + cursor)}–{_fmt_clock(clip_start + block_end)}"
                log(
                    f"[块 {block_index}] 句尾跨过切块点，块尾延后 "
                    f"{block_end - planned_block_end:.2f}s 至 {_fmt_clock(clip_start + block_end)}"
                )
            raw_local = select_block_segments(
                asr.get("segments") or [],
                analysis_start=analysis_start,
                cursor=cursor,
                block_end=block_end,
                block_len=block_len,
            )
            segments = transcribe.group_transcript(raw_local, max_dur=9.5)
            result["sourceLanguage"] = asr.get("language") or result.get("sourceLanguage")
            result["asrDevice"] = asr.get("device") or result.get("asrDevice")
            if segments and not should_cancel():
                fixed = translate.apply_source_fixes([s["text"] for s in segments], log)
                for seg, fixed_text in zip(segments, fixed):
                    seg["source_text"] = seg["text"]
                    seg["text"] = fixed_text
                translations = translate.translate_texts(
                    [s["text"] for s in segments],
                    asr.get("language") or "zh",
                    config=job_translate,
                    context=translation_context,
                    log=log,
                )
                local_cues: list[dict] = []
                for seg, english in zip(segments, translations):
                    english = str(english or "").strip()
                    if english:
                        local_cues.append(
                            {
                                "start": float(seg["start"]),
                                "end": float(seg["end"]),
                                "text": english,
                                "source_text": seg["text"],
                            }
                        )
                        translation_context.append(
                            {"source": seg["text"], "english": english}
                        )
                translation_context = translation_context[-8:]
            else:
                local_cues = []
            log(f"[块 {block_index}] 语音段 {len(segments)} 个，可配音 {len(local_cues)} 句")
            if diar_mode == "auto" and speaker_info.get("turns"):
                diarize.assign_speakers(speaker_info["turns"], local_cues, offset=cursor)

            # --- Synthesize this block's cues. An engine load happens once per process.
            if local_cues and not should_cancel():
                if engine is None:
                    publish(
                        result, "streaming",
                        int(4 + 94 * cursor / clip_len),
                        "加载更快的英语语音引擎（Turbo）…"
                        if accent == "clone" else "加载英语口音语音…",
                    )
                    engine = get_tts_engine(tts_cfg, log=log)
                    engine.log = log
                    engine.load()
                    accent_mode = engine.backend == "edge"
                    result["ttsDevice"] = engine.device
                    result["voice"] = {
                        "backend": (
                            f"{engine.engine_name} ({engine.voice_label})"
                            if accent_mode else f"{engine.engine_name} (zero-shot voice clone)"
                        ),
                        "engine": engine.engine_name,
                        "device": engine.device,
                        "accent": engine.accent if accent_mode else "clone",
                        "voiceLabel": engine.voice_label if accent_mode else None,
                        "referenceStart": None,
                        "referenceEnd": None,
                        "referenceMode": "accent" if accent_mode else "single",
                        "speakers": 1,
                        "similarity": 0.0,
                        "similarityApplicable": not accent_mode,
                    }
                if not reference_ready and accent_mode:
                    reference_ready = True
                    log(
                        f"英语口音: {engine.voice_label}（Edge 在线语音；"
                        "跳过原声参考与多说话人音色）"
                    )
                if not reference_ready:
                    min_ref = 5.3 if engine.backend == "turbo" else 2.5
                    if (
                        diar_mode == "auto"
                        and speaker_info.get("enabled")
                        and speaker_info.get("turns")
                        and int(speaker_info.get("num_speakers") or 0) > 1
                    ):
                        totals = diarize.speaker_totals(speaker_info["turns"])
                        ref_dir = workdir / "refs"
                        ref_dir.mkdir(exist_ok=True)
                        valid: dict[int, dict] = {}
                        for sid in sorted(totals):
                            built = diarize.build_reference(
                                source16k,
                                speaker_info["turns"],
                                sid,
                                ref_dir / f"speaker_{sid}.wav",
                                min_duration=min_ref + 0.1,
                            )
                            if built is None:
                                log(
                                    f"说话人 S{sid} 的有效语音不足 {min_ref + 0.1:.1f}s，"
                                    "将使用主说话人音色"
                                )
                                continue
                            key = f"speaker:{sid}"
                            engine.prepare_reference(built["path"], key=key, meta=built)
                            valid[sid] = {"key": key, "info": built}
                            speaker_key_by_id[sid] = key
                        if valid:
                            primary_speaker = max(
                                valid, key=lambda sid: totals.get(sid, 0.0)
                            )
                            for sid in list(totals):
                                speaker_key_by_id.setdefault(
                                    sid, speaker_key_by_id[primary_speaker]
                                )
                            for cue in local_cues:
                                sid = int(cue.get("speaker", primary_speaker))
                                cue["speaker"] = sid if sid in valid else primary_speaker
                            use_multi = True
                            ref_abs_start = clip_start + float(
                                valid[primary_speaker]["info"]["start"]
                            )
                            ref_abs_end = clip_start + float(
                                valid[primary_speaker]["info"]["end"]
                            )
                            speaker_summary = [
                                {
                                    "speaker": sid,
                                    "label": f"SPEAKER_{sid:02d}",
                                    "referenceStart": round(
                                        clip_start + float(info["info"]["start"]), 3
                                    ),
                                    "referenceEnd": round(
                                        clip_start + float(info["info"]["end"]), 3
                                    ),
                                    "referenceSeconds": info["info"]["duration"],
                                    "speechSeconds": round(totals.get(sid, 0.0), 2),
                                    "cues": 0,
                                }
                                for sid, info in valid.items()
                            ]
                            result["speakers"] = speaker_summary
                            result["voice"].update(
                                referenceMode="multi-speaker",
                                speakers=len(speaker_summary),
                                referenceStart=round(ref_abs_start, 3),
                                referenceEnd=round(ref_abs_end, 3),
                                referenceDuration=round(
                                    float(valid[primary_speaker]["info"]["duration"]), 3
                                ),
                            )
                            engine.use_reference(speaker_key_by_id[primary_speaker])
                            log(
                                "多说话人音色: "
                                + ", ".join(f"S{sid}" for sid in valid)
                                + f"（主说话人 S{primary_speaker}）"
                            )
                        else:
                            log("没有足够长的分说话人参考，回退单音色")
                    if not use_multi:
                        if engine.backend == "turbo" and clip_len < 5.6:
                            raise PipelineError("剩余音频不足 6 秒，无法让 Turbo 建立音色参考")
                        ref_wav = workdir / "reference.wav"
                        if bg_mode == "demucs":
                            window_len = analysis_end - analysis_start
                            shift = cursor - analysis_start
                            shifted = [
                                {
                                    "start": float(c["start"]) + shift,
                                    "end": float(c["end"]) + shift,
                                }
                                for c in local_cues
                            ]
                            rs, re_, ref_dur = _choose_reference(
                                analysis_wav,
                                window_len,
                                0.0,
                                shifted,
                                engine,
                                ref_wav,
                            )
                            ref_abs_start = clip_start + analysis_start + rs
                            ref_abs_end = clip_start + analysis_start + re_
                        else:
                            ref_start, ref_end, ref_dur = _choose_reference(
                                source16k, clip_len, cursor, local_cues, engine, ref_wav
                            )
                            ref_abs_start = clip_start + ref_start
                            ref_abs_end = clip_start + ref_end
                        engine.prepare_reference(ref_wav, key="default")
                        result["voice"].update(
                            referenceStart=round(ref_abs_start, 3),
                            referenceEnd=round(ref_abs_end, 3),
                            referenceDuration=round(ref_dur, 3),
                            referenceMode="single",
                            speakers=1,
                        )
                        log(
                            f"音色参考固定为 {_fmt_clock(ref_abs_start)}–{_fmt_clock(ref_abs_end)} "
                            f"({ref_dur:.2f}s)，引擎 {engine.engine_name}/{engine.device}"
                        )
                        for cue in local_cues:
                            cue.pop("speaker", None)
                    reference_ready = True

                tts_dir = bdir / "tts"
                tts_dir.mkdir(exist_ok=True)
                total_cues = len(local_cues)
                for cue_index, cue in enumerate(local_cues):
                    if should_cancel():
                        raise _Cancelled()
                    raw_wav = tts_dir / f"cue_{cue_index:03d}_raw.wav"
                    cue_t0 = time.time()
                    try:
                        if use_multi:
                            sid = int(cue.get("speaker", primary_speaker))
                            engine.use_reference(speaker_key_by_id[sid])
                        arr = engine.speak_robust(
                            cue["text"], raw_wav, retries=1, log=log
                        )
                    except Exception as exc:  # noqa: BLE001
                        failed_count += 1
                        log(
                            f"  [块 {block_index}] 跳过无法合成的句子 "
                            f"@{clip_start + cursor + cue['start']:.1f}s: "
                            f"{str(exc)[:140]} | {cue['text'][:70]}"
                        )
                        continue
                    raw_dur = len(arr) / float(engine.sr)
                    current_sim = engine.similarity_to_reference(raw_wav)
                    sims.append(current_sim)
                    cue.update(
                        raw_wav=str(raw_wav),
                        raw_duration=round(raw_dur, 3),
                        voice_similarity=round(current_sim, 4),
                    )
                    log(
                        f"  [块 {block_index} · {cue_index + 1}/{total_cues}] "
                        f"生成 {time.time() - cue_t0:.2f}s / 音频 {raw_dur:.2f}s "
                        f"(RTF {(time.time() - cue_t0) / max(0.01, raw_dur):.2f}, "
                        f"相似度 {current_sim:.3f}) | {cue['text'][:70]}"
                    )
                    cue_frac = (cue_index + 1) / max(1, total_cues)
                    publish(
                        result, "streaming",
                        int(4 + 94 * (cursor + block_len * cue_frac) / clip_len),
                        f"生成 {label} 的英语语音 {cue_index + 1}/{total_cues}…",
                    )
                local_cues = [cue for cue in local_cues if cue.get("raw_wav")]
            else:
                if should_cancel():
                    raise _Cancelled()

            # --- Align, mix with the original background bed, encode and publish the block.
            publish(
                result, "streaming",
                int(4 + 94 * cursor / clip_len),
                f"对齐并封装 {label}…",
            )
            if local_cues:
                voice_track, aligned_cues, stretched, truncated = _align_block(
                    local_cues, block_len, bdir, log
                )
                total_stretch += stretched
                total_truncated += truncated
            else:
                voice_track = np.zeros(int(round(block_len * SR)), dtype=np.float32)
                aligned_cues = []
            if bg_mode == "demucs":
                offset_samples = int(round((cursor - analysis_start) * SR))
                block_samples = int(round(block_len * SR))
                if accomp_window is None:
                    stereo = np.zeros((block_samples, 2), dtype=np.float32)
                else:
                    stereo = accomp_window[offset_samples : offset_samples + block_samples]
                    if len(stereo) < block_samples:
                        stereo = np.vstack(
                            [
                                stereo,
                                np.zeros(
                                    (block_samples - len(stereo), 2), dtype=np.float32
                                ),
                            ]
                        )
                    stereo = np.asarray(stereo[:block_samples], dtype=np.float32)
                mix_mode = "accompaniment"
            elif bg_mode == "off":
                stereo = np.zeros((int(round(block_len * SR)), 2), dtype=np.float32)
                mix_mode = "off"
            else:
                stereo = _read_slice(source24k, SR, cursor, block_len)
                if stereo.ndim != 2 or stereo.shape[1] < 2:
                    mono_stereo = (
                        stereo.mean(axis=1) if stereo.ndim > 1 else stereo
                    )
                    stereo = np.column_stack([mono_stereo, mono_stereo]).astype(np.float32)
                mix_mode = "side_channel"
            mixed, bg_used = media.mix_voice_and_background(
                voice_track, stereo, sr=SR, mode=mix_mode
            )
            if mix_mode == "off":
                result["background"] = "none"
            elif bg_used:
                result["background"] = (
                    "demucs-accompaniment"
                    if mix_mode == "accompaniment"
                    else "side-channel"
                )
            elif result.get("background") is None:
                result["background"] = "none"
            audio_wav = bdir / "audio.wav"
            audio_m4a = bdir / "audio.m4a"
            sf.write(str(audio_wav), mixed, SR, subtype="PCM_16")
            media.encode_m4a(audio_wav, audio_m4a, bitrate=config.STREAM_CHUNK_BITRATE)

            absolute_block_start = round(clip_start + cursor, 3)
            absolute_block_end = round(clip_start + block_end, 3)
            block_cues_abs = []
            for cue in aligned_cues:
                entry = {
                    "start": absolute_block_start + float(cue["start"]),
                    "end": min(absolute_block_end, absolute_block_start + float(cue["end"])),
                    "text": cue["text"],
                }
                if use_multi and "speaker" in cue:
                    entry["speaker"] = int(cue["speaker"])
                block_cues_abs.append(entry)
            for cue in block_cues_abs:
                cue["start"] = round(cue["start"], 3)
                cue["end"] = round(min(absolute_block_end, cue["end"]), 3)
            block_entry = {
                "index": block_index,
                "start": absolute_block_start,
                "end": absolute_block_end,
                "duration": round(block_len, 3),
                "audioUrl": f"/api/jobs/{job_id}/blocks/{block_index}/audio",
                "cues": block_cues_abs,
                "segments": len(block_cues_abs),
            }
            result["blocks"].append(block_entry)
            result["cues"].extend(block_cues_abs)
            result["readyUntil"] = absolute_block_end
            result["segments"] = len(result["cues"])
            result["failedSegments"] = failed_count
            result["timeStretchedSegments"] = total_stretch
            result["truncatedSegments"] = total_truncated
            if sims and result.get("voice"):
                result["voice"]["similarity"] = None if accent_mode else round(float(np.mean(sims)), 4)
                result["voice"]["samples"] = len(sims)
            if use_multi and speaker_summary:
                for entry in speaker_summary:
                    entry["cues"] = sum(
                        1
                        for cue in result["cues"]
                        if int(cue.get("speaker", -1)) == entry["speaker"]
                    )
                result["speakers"] = speaker_summary
            media.write_srt(workdir / "en.srt", result["cues"])
            (bdir / "block.json").write_text(
                json.dumps(block_entry, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            cursor = block_end
            block_index += 1
            elapsed = time.time() - block_started
            log(
                f"[块 {block_index - 1} 已完成] 原声 {block_len:.1f}s，耗时 {elapsed:.1f}s "
                f"(块 RTF {elapsed / max(0.1, block_len):.2f})，累计已生成至 "
                f"{_fmt_clock(absolute_block_end)}，共 {result['segments']} 句"
            )
            publish(
                result, "streaming",
                min(99, int(round(4 + 95 * cursor / clip_len))),
                f"已预生成至 {_fmt_clock(absolute_block_end)} · {result['segments']} 句英语配音",
            )
        if should_cancel():
            raise _Cancelled()
        result["readyUntil"] = round(clip_start + clip_len, 3)
        result["complete"] = True
        result["streaming"] = True
        result["elapsedSeconds"] = round(time.time() - session_t0, 1)
        result["blocksCount"] = len(result["blocks"])
        if sims and result.get("voice"):
            result["voice"]["similarity"] = None if accent_mode else round(float(np.mean(sims)), 4)
            result["voice"]["samples"] = len(sims)
        if use_multi and speaker_summary:
            for entry in speaker_summary:
                entry["cues"] = sum(
                    1
                    for cue in result["cues"]
                    if int(cue.get("speaker", -1)) == entry["speaker"]
                )
            result["speakers"] = speaker_summary
        media.write_srt(workdir / "en.srt", result["cues"])
        (workdir / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if accent_mode and result.get("voice"):
            similarity_text = f"英语口音 {engine.voice_label}（非音色克隆）"
        else:
            similarity_text = (
                f"平均音色相似度 "
                f"{result['voice']['similarity'] if result.get('voice') else 0:.3f}"
            )
        log(
            f"流式完成: {len(result['blocks'])} 块 / {result['segments']} 句，"
            f"总耗时 {result['elapsedSeconds']:.1f}s，{similarity_text}，"
            f"跳过 {failed_count} 句"
        )
        progress(
            "done", 100,
            f"英语配音已全部生成 · {result['segments']} 句 / {result['blocksCount']} 块",
            result=result,
        )
        return result
    except _Cancelled:
        result["elapsedSeconds"] = round(time.time() - session_t0, 1)
        result["blocksCount"] = len(result["blocks"])
        result["complete"] = False
        if result.get("voice") == {}:
            result["voice"] = None
        (workdir / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        log(f"流式会话已停止；已生成 {len(result['blocks'])} 块 / {result['segments']} 句，仍可播放已生成部分")
        progress(
            "cancelled", max(1, int(round(4 + 95 * cursor / max(0.1, clip_len)))),
            "已停止生成 · 已预生成的部分仍可播放",
            result=result,
        )
        return result
