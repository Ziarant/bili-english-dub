"""End-to-end local dubbing pipeline for a Bilibili clip."""

from __future__ import annotations

import json
import re
import shutil
import time
import traceback
from pathlib import Path

import numpy as np
import soundfile as sf

from . import bili, config, media, transcribe, translate
from .tts import VoiceCloneEngine, get_shared_engine


SR = 24000


class PipelineError(RuntimeError):
    pass


def _choose_reference(
    segments: list[dict],
    clip_len: float,
    min_single: float = 2.5,
) -> tuple[float, float, float, str]:
    """Pick one clean-ish utterance as the speaker's voice prompt.

    Returns (relative_start, relative_end, duration, kind).
    """
    first = segments[:6]
    single = [
        seg for seg in first
        if min_single <= (seg["end"] - seg["start"]) <= 10.5
    ]
    if single:
        # Prefer the longest early utterance; it carries the most timbre detail.
        chosen = max(single, key=lambda seg: seg["end"] - seg["start"])
        start, end = chosen["start"], min(chosen["end"], chosen["start"] + 9.5)
        return start, end, end - start, "single"
    # Fall back to a continuous span covering the first few speech fragments.
    first_start = max(0.0, first[0]["start"])
    desired = max(min_single + 0.5, first[-1]["end"] - first_start)
    last_end = min(clip_len, first_start + min(9.5, desired))
    if last_end - first_start < min_single + 0.5:
        last_end = min(clip_len, first_start + 9.5)
    if last_end - first_start < 1.2 and len(segments) > len(first):
        last_end = min(clip_len, segments[min(len(segments) - 1, len(first))]["end"], first_start + 9.5)
    return first_start, last_end, max(0.5, last_end - first_start), "combined"


def run_pipeline(
    job_id: str,
    request: dict,
    cookies,
    workdir: Path,
    progress,
    log,
    *,
    tts_engine: VoiceCloneEngine | None = None,
) -> dict:
    """Resolve, download audio, translate, clone voices, and align the final track.

    ``progress(status, percent, message, **extra)`` persists job state.
    """
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    def step(status: str, percent: int, message: str, **extra):
        log(message)
        progress(status, percent, message, **extra)

    bvid = request.get("bvid") or bili.extract_bvid(request.get("url"))
    if not bvid:
        raise PipelineError("没有找到 BV 号")
    page = int(request.get("page") or bili.page_from_url(request.get("url")) or 1)

    step("resolving", 3, "解析视频信息与音频流…")
    meta = bili.resolve_video(bvid, page, cookies, request.get("url"))
    video_duration = float(meta.get("duration") or 0.0)
    if video_duration <= 0.5:
        raise PipelineError("视频时长无效")
    start_req = max(0.0, float(request.get("start") or 0.0))
    clip_start = min(start_req, max(0.0, video_duration - 0.5))
    duration_req = request.get("duration")
    if duration_req is None or float(duration_req) <= 0:
        clip_end = video_duration
    else:
        clip_end = min(video_duration, clip_start + float(duration_req))
    planned_len = clip_end - clip_start
    if planned_len < 1.0:
        raise PipelineError("试译片段太短（至少需要 1 秒）")
    if planned_len > config.MAX_CLIP_SECONDS:
        raise PipelineError(
            f"片段长度 {planned_len:.0f}s 超过上限 {config.MAX_CLIP_SECONDS:.0f}s"
        )
    public_meta = {key: value for key, value in meta.items() if key != "stream"}
    public_meta["clipStart"] = round(clip_start, 3)
    public_meta["clipEnd"] = round(clip_end, 3)
    public_meta["plannedDuration"] = round(planned_len, 3)
    (workdir / "source.json").write_text(
        json.dumps(public_meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    progress("resolving", 5, "视频信息已解析", meta=public_meta)
    log(f"视频: {meta.get('title')} | {bvid} P{page} | {video_duration:.1f}s")
    log(
        f"片段: {clip_start:.2f}s - {clip_end:.2f}s ({planned_len:.1f}s) | "
        f"音频流 {meta['stream'].get('id')} {int(meta['stream'].get('bandwidth') or 0) / 1000:.0f}kbps"
    )

    step("downloading", 9, "下载原视频音频轨…")
    source_m4s = workdir / "source.m4s"
    bili.download_audio(meta["stream"], source_m4s, cookies, log)

    step("decoding", 16, "提取并解码原声音频…")
    source16k = workdir / "source16k.wav"
    source24k = workdir / "source24k.wav"
    media.extract_audio(
        source_m4s, source16k, sr=16000, channels=1,
        start=clip_start, duration=planned_len,
    )
    media.extract_audio(
        source_m4s, source24k, sr=SR, channels=2,
        start=clip_start, duration=planned_len,
    )
    actual_len = min(media.wav_duration(source16k), media.wav_duration(source24k))
    if actual_len < 0.8:
        raise PipelineError("原声片段为空，无法处理")
    clip_end = round(clip_start + actual_len, 3)
    clip_len = actual_len
    public_meta["clipEnd"] = clip_end
    public_meta["duration"] = round(clip_len, 3)
    progress("decoding", 19, "原声音频已就绪", meta=public_meta)

    step("transcribing", 23, "识别原声语音并切分字幕…")
    recognizer = transcribe.get_shared_recognizer(log=log)

    def asr_progress(fraction: float):
        progress(
            "transcribing",
            23 + int(max(0.0, min(1.0, fraction)) * 16),
            "识别原声语音并切分字幕…",
        )

    asr = recognizer.transcribe(
        source16k,
        language=request.get("source_lang") or None,
        progress=asr_progress,
        log=log,
    )
    segments = asr["segments"]
    if not segments:
        raise PipelineError("未识别到可配音的语音内容（可能是纯音乐或静音视频）")
    # A preview cut can land in the middle of a sentence. Dubbing a half
    # sentence produces misleading subtitles ("... is that SK is"), so drop
    # that trailing fragment when it touches the cut and has no closing mark.
    if (
        segments
        and segments[-1]["end"] >= clip_len - 0.35
        and not re.search(r"[。！？.!?…][\"'”’)\]]?$", segments[-1]["text"].strip())
    ):
        dropped_tail = segments.pop()
        log(
            f"末尾句被预览截断，已跳过 @{dropped_tail['start']:.2f}s: "
            f"{dropped_tail['text'][:48]}"
        )
    if not segments:
        raise PipelineError("试译片段内没有完整句子，请换一个起始时间或加长片段")

    fixed_texts = translate.apply_source_fixes([seg["text"] for seg in segments], log)
    for seg, fixed in zip(segments, fixed_texts):
        seg["source_text"] = seg["text"]
        seg["text"] = fixed

    step("translating", 43, f"翻译 {len(segments)} 条字幕为英语…")

    def tr_progress(fraction: float):
        progress(
            "translating",
            43 + int(max(0.0, min(1.0, fraction)) * 9),
            "翻译字幕为英语…",
        )

    translations = translate.translate_texts(
        [seg["text"] for seg in segments],
        asr["language"],
        progress=tr_progress,
        log=log,
    )
    paired = []
    for seg, english in zip(segments, translations):
        english = str(english or "").strip()
        if english:
            paired.append({**seg, "translation": english})
        else:
            log(f"跳过没有译文的片段 @{seg['start']:.2f}s: {seg['text'][:40]}")
    if not paired:
        raise PipelineError("所有片段翻译失败，请检查网络或翻译服务")
    segments = paired
    (workdir / "segments.translated.json").write_text(
        json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    step("synthesizing", 54, "加载声音克隆模型…")
    engine = tts_engine or get_shared_engine()
    engine.log = log
    engine.load()
    min_ref = 5.3 if engine.backend == "turbo" else 2.5
    ref_start, ref_end, ref_dur, ref_kind = _choose_reference(
        segments, clip_len, min_single=min_ref
    )
    ref_wav = workdir / "reference.wav"
    media.extract_audio(
        source16k, ref_wav, sr=16000, channels=1,
        start=ref_start, duration=ref_dur,
    )
    log(
        f"音色参考: 片段 {ref_start:.2f}-{ref_end:.2f}s ({ref_kind}, {ref_dur:.2f}s)"
    )
    engine.prepare_reference(ref_wav)
    progress(
        "synthesizing",
        57,
        f"用原说话人音色合成 {len(segments)} 句英语…",
        tts_device=engine.device,
    )

    tts_dir = workdir / "tts"
    tts_dir.mkdir(exist_ok=True)
    sims: list[float] = []
    synth_segments: list[dict] = []
    failed_count = 0
    for index, seg in enumerate(segments):
        seg["order"] = index
        raw_wav = tts_dir / f"seg_{index:04d}_raw.wav"
        try:
            engine.speak_robust(seg["translation"], raw_wav, retries=1, log=log)
        except Exception as exc:  # noqa: BLE001 - one bad cue must not kill the job
            failed_count += 1
            log(
                f"跳过无法合成的片段 @{seg['start']:.1f}s: "
                f"{str(exc)[:160]} | {seg['translation'][:80]}"
            )
            continue
        sims.append(engine.similarity_to_reference(raw_wav))
        seg["tts_raw_wav"] = raw_wav.name
        seg["tts_raw_duration"] = round(media.wav_duration(raw_wav), 3)
        seg["voice_similarity"] = round(sims[-1], 4)
        synth_segments.append(seg)
        log(
            f"TTS {index + 1}/{len(segments)} {seg['start']:.1f}-{seg['end']:.1f}s "
            f"raw={seg['tts_raw_duration']:.2f}s | {seg['translation'][:72]}"
        )
        progress(
            "synthesizing",
            57 + int(29 * (index + 1) / len(segments)),
            f"合成英语配音 {index + 1}/{len(segments)}…",
        )
    segments = synth_segments
    if not segments:
        raise PipelineError("所有片段均语音合成失败，请换一个视频片段重试")

    step("mixing", 88, "对齐时间轴并混合英语音轨…")
    n_samples = int(round(clip_len * SR))
    voice_track = np.zeros(n_samples, dtype=np.float32)
    cues: list[dict] = []
    stretch_count = 0
    for index, seg in enumerate(segments):
        raw_wav = tts_dir / seg["tts_raw_wav"]
        raw_duration = float(seg["tts_raw_duration"])
        seg_start, seg_end = float(seg["start"]), float(seg["end"])
        slot = max(0.2, seg_end - seg_start)
        next_start = (
            float(segments[index + 1]["start"]) if index + 1 < len(segments) else clip_len
        )
        allowed_end = min(clip_len, max(seg_start + 0.3, next_start - 0.03))
        allowed_dur = max(0.3, allowed_end - seg_start)
        fitted_wav = raw_wav
        if raw_duration > slot * 1.015:
            ratio = min(raw_duration / slot, config.MAX_STRETCH)
            if ratio > 1.015:
                fitted_wav = tts_dir / f"seg_{index:04d}_fit.wav"
                media.time_stretch(raw_wav, fitted_wav, ratio, SR)
                stretch_count += 1
                log(
                    f"对齐 {index + 1}: {raw_duration:.2f}s -> 槽 {slot:.2f}s，"
                    f"变速 x{ratio:.2f}"
                )
        fitted, _ = sf.read(str(fitted_wav), dtype="float32", always_2d=False)
        if fitted.ndim > 1:
            fitted = fitted.mean(axis=1)
        allowed_samples = int(allowed_dur * SR)
        was_truncated = len(fitted) > allowed_samples + int(0.02 * SR)
        cap = min(len(fitted), allowed_samples)
        fitted = fitted[:cap].copy()
        if was_truncated:
            log(
                f"对齐 {index + 1}: 最大变速后时长 {len(fitted) / SR:.2f}s 超过可用上限 "
                f"{allowed_dur:.2f}s，尾部已截断"
            )
        fade = min(240, len(fitted) // 4)
        if fade > 0:
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
            fitted[:fade] *= ramp
            fitted[-fade:] *= ramp[::-1]
        offset = int(round(seg_start * SR))
        write_n = min(len(fitted), max(0, n_samples - offset))
        if write_n > 0:
            voice_track[offset : offset + write_n] += fitted[:write_n]
        seg["tts_final_duration"] = round(write_n / SR, 3)
        seg["aligned_end"] = round(seg_start + write_n / SR, 3)
        cues.append(
            {
                "start": round(clip_start + seg_start, 3),
                "end": round(clip_start + seg_end, 3),
                "text": seg["translation"],
            }
        )
    # Avoid clipping in the voice-only track before mixing background.
    peak = float(np.max(np.abs(voice_track))) if voice_track.size else 0.0
    if peak > 0.98:
        voice_track *= 0.98 / peak
    (workdir / "segments.final.json").write_text(
        json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    step("mixing", 93, "混合原背景层并导出音轨…")
    stereo, _ = sf.read(str(source24k), dtype="float32", always_2d=True)
    mixed, bg_used = media.mix_voice_and_background(voice_track, stereo, sr=SR)
    dub_wav = workdir / "dub.wav"
    sf.write(str(dub_wav), mixed, SR, subtype="PCM_16")
    media.encode_m4a(dub_wav, workdir / "dub.m4a", bitrate="160k")
    media.write_srt(workdir / "en.srt", cues)

    mean_sim = float(np.mean(sims)) if sims else 0.0
    result = {
        "audioUrl": f"/api/jobs/{job_id}/audio",
        "subtitleUrl": f"/api/jobs/{job_id}/subtitles",
        "blocks": [
            {
                "index": 0,
                "start": round(clip_start, 3),
                "end": round(clip_end, 3),
                "duration": round(clip_len, 3),
                "audioUrl": f"/api/jobs/{job_id}/audio",
                "cues": cues,
            }
        ],
        "duration": round(clip_len, 3),
        "clipStart": round(clip_start, 3),
        "clipEnd": round(clip_end, 3),
        "cues": cues,
        "sourceLanguage": asr["language"],
        "targetLanguage": "en",
        "voice": {
            "backend": f"{engine.engine_name} (zero-shot voice clone)",
            "engine": engine.engine_name,
            "device": engine.device,
            "referenceStart": round(clip_start + ref_start, 3),
            "referenceEnd": round(clip_start + ref_end, 3),
            "similarity": round(mean_sim, 4),
        },
        "background": "side-channel" if bg_used else "none",
        "segments": len(segments),
        "failedSegments": failed_count,
        "timeStretchedSegments": stretch_count,
        "ttsDevice": engine.device,
        "asrDevice": asr.get("device"),
    }
    (workdir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log(
        f"完成: {len(cues)} 条字幕, 音轨 {clip_len:.2f}s, "
        f"音色相似度 {mean_sim:.3f}, 背景层={'side-channel' if bg_used else 'none'}"
    )
    progress("done", 100, "英语配音与英文字幕已生成", result=result)
    return result
