import json
import os
import sys
import tempfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

from backend import asr, bili, config, danmaku, diarize, jobs, media, settings, streaming, transcribe, translate, tts


class TestBilibiliParsing(unittest.TestCase):
    def test_bvid_from_various_urls(self):
        self.assertEqual(bili.extract_bvid("https://www.bilibili.com/video/BV1uAmDzcEft"), "BV1uAmDzcEft")
        self.assertEqual(bili.extract_bvid("看这个 BV1PkC7zSE2z?p=2 很好"), "BV1PkC7zSE2z")
        self.assertIsNone(bili.extract_bvid("https://example.com/no-id"))

    def test_page_from_url(self):
        self.assertEqual(bili.page_from_url("https://www.bilibili.com/video/BV1abc?p=3"), 3)
        self.assertEqual(bili.page_from_url("https://www.bilibili.com/video/BV1abc"), 1)
        self.assertEqual(bili.page_from_url("https://x/?p=not-a-number"), 1)

    def test_cookie_header_blocks_newlines(self):
        header = bili.cookie_header([{"name": "SESSDATA", "value": "a\r\nX-Evil: 1"}])
        self.assertNotIn("\n", header)
        self.assertNotIn("\r", header)
        self.assertEqual(header, "SESSDATA=aX-Evil: 1")

    def test_cookie_header_from_list(self):
        self.assertEqual(
            bili.cookie_header([{"name": "a", "value": "1"}, {"name": "b", "value": "2"}]),
            "a=1; b=2",
        )


class TestSubtitleHelpers(unittest.TestCase):
    def test_srt_time(self):
        self.assertEqual(media.srt_time(0), "00:00:00,000")
        self.assertEqual(media.srt_time(3661.2346), "01:01:01,235")
        self.assertEqual(media.srt_time(-3), "00:00:00,000")

    def test_atempo_chain(self):
        self.assertEqual(media.atempo_chain(1.5), "atempo=1.50000")
        self.assertEqual(media.atempo_chain(4), "atempo=2.00000")
        self.assertEqual(media.atempo_chain(0.1), "atempo=0.50000")


class TestTranscriptGrouping(unittest.TestCase):
    def _seg(self, start, end, text, words=None):
        if words is None:
            words = [{"word": ch, "start": start, "end": end} for ch in text]
        return {"start": start, "end": end, "text": text, "words": words}

    def test_short_fragments_merge_across_short_pause(self):
        raw = [
            self._seg(0.0, 1.0, "你好"),
            self._seg(1.1, 2.0, "世界"),
            self._seg(4.0, 6.0, "这是一个完整的句子。"),
        ]
        result = transcribe.group_transcript(raw)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["text"], "你好世界")
        self.assertEqual(result[0]["start"], 0.0)
        self.assertEqual(result[0]["end"], 2.0)
        self.assertEqual(result[1]["start"], 4.0)

    def test_long_gap_does_not_merge(self):
        raw = [self._seg(0.0, 1.0, "你好"), self._seg(3.0, 4.0, "世界")]
        result = transcribe.group_transcript(raw)
        self.assertEqual(len(result), 2)

    def test_long_segment_splits_on_words(self):
        words = [{"word": f"w{i}", "start": i * 1.0, "end": i * 1.0 + 0.9} for i in range(25)]
        raw = [{"start": 0.0, "end": 25.0, "text": " ".join(w["word"] for w in words), "words": words}]
        result = transcribe.split_long_segment(raw[0], max_dur=9.5, max_chars=150)
        self.assertGreaterEqual(len(result), 3)
        self.assertTrue(all(seg["end"] - seg["start"] <= 10.0 for seg in result))
        self.assertIn("w0", result[0]["text"])
        self.assertIn("w24", result[-1]["text"])


class TestGlossaryProtection(unittest.TestCase):
    def test_protect_and_restore_terms(self):
        terms = {"AG超玩会": "AG", "AG": "AG", "KPL": "KPL", "全局BP": "Global BP"}
        text = "AG超玩会拿到KPL冠军，靠的是全局BP。"
        protected, replacements = translate._protect_terms(text, terms)
        self.assertNotIn("超玩会", protected)
        self.assertIn("ZXQTERM", protected)
        restored = translate._restore_terms(protected, replacements)
        self.assertIn("AG", restored)
        self.assertIn("KPL", restored)
        self.assertIn("Global BP", restored)

    def test_restore_tolerates_spaced_tokens(self):
        token = "ZXQTERM0QZX"
        restored = translate._restore_terms("ZXQ TERM0 QZX works", [(token, "AG")])
        self.assertTrue(restored.startswith("AG"))

    def test_source_fixes_are_loaded_from_glossary(self):
        fixes = translate.load_glossary()["source_fixes"]
        # The shipped demo glossary includes common Whisper mistakes from the test clip.
        if fixes:
            fixed = translate.apply_source_fixes([next(iter(fixes))])
            self.assertEqual(fixed[0], next(iter(fixes.values())))


class TestRobustTTS(unittest.TestCase):
    def test_shared_recognizer_is_reused(self):
        first = transcribe.get_shared_recognizer()
        second = transcribe.get_shared_recognizer()
        self.assertIs(first, second)

    def test_shared_tts_engine_is_reused(self):
        original = tts._SHARED_ENGINE
        try:
            tts._SHARED_ENGINE = None
            first = tts.get_shared_engine()
            first.model = object()  # a loaded engine must be kept for the next job
            second = tts.get_shared_engine()
            self.assertIs(first, second)
        finally:
            tts._SHARED_ENGINE = original

    def test_split_problematic_text(self):
        parts = tts.split_tts_text("I have never studied this. I only studied engineering!")
        self.assertEqual(len(parts), 2)
        self.assertIn("engineering", parts[1])

    def test_split_long_comma_sentence(self):
        parts = tts.split_tts_text(
            "This is a long sentence with many words, and it has another part after the comma to make it hard."
        )
        self.assertGreaterEqual(len(parts), 2)
        self.assertTrue(all(part.strip() for part in parts))

    def test_split_empty_text(self):
        self.assertEqual(tts.split_tts_text("... !!!"), [])


class TestStreamingHelpers(unittest.TestCase):
    def test_choose_block_end_prefers_quiet_gap(self):
        sr = 16000
        seconds = 42.0
        t = np.arange(int(seconds * sr), dtype=np.float32) / sr
        signal = (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        gap = (t >= 24.8) & (t <= 25.2)
        signal[gap] *= 0.02
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tone.wav"
            sf.write(str(path), signal, sr, subtype="PCM_16")
            cut = streaming.choose_block_end(
                path, 0.0, seconds, target=22.0, min_block=14.0, max_block=32.0
            )
        self.assertGreater(cut, 24.7)
        self.assertLess(cut, 25.3)

    def test_choose_block_end_uses_remaining_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "short.wav"
            sf.write(str(path), np.zeros(16000 * 20, dtype=np.float32), 16000)
            cut = streaming.choose_block_end(
                path, 0.0, 20.0, target=22.0, min_block=14.0, max_block=32.0
            )
        self.assertEqual(cut, 20.0)

    def test_shift_segment_clips_to_block(self):
        seg = {
            "start": 0.2, "end": 2.0, "text": "hello",
            "words": [{"word": "hello", "start": 0.2, "end": 2.0}],
        }
        shifted = streaming._shift_segment(seg, -0.5, 1.0)
        self.assertEqual(shifted["start"], 0.0)
        self.assertEqual(shifted["end"], 1.0)
        self.assertIsNone(streaming._shift_segment(seg, -5.0, 1.0))

    def test_boundary_crossing_segment_extends_block_and_is_not_duplicated(self):
        # First block: A is fully inside, B crosses the planned boundary 130.0.
        first_raw = [
            {"start": 20.0, "end": 25.0, "text": "A", "words": []},
            {"start": 29.5, "end": 30.8, "text": "B", "words": []},
        ]
        extended = streaming.extend_block_end_for_segments(
            first_raw,
            analysis_start=100.0,
            cursor=120.0,
            block_end=130.0,
            analysis_end=131.2,
            clip_len=200.0,
        )
        self.assertAlmostEqual(extended, 130.8)
        first = streaming.select_block_segments(
            first_raw,
            analysis_start=100.0,
            cursor=120.0,
            block_end=extended,
            block_len=extended - 120.0,
        )
        self.assertEqual([seg["text"] for seg in first], ["A", "B"])
        self.assertAlmostEqual(first[-1]["end"], 10.8)
        # Next block's padded window also sees the tail of B, plus new speech C.
        next_analysis_start = 129.6
        second_raw = [
            {"start": -0.1, "end": 1.2, "text": "B", "words": []},
            {"start": 132.0 - next_analysis_start, "end": 134.0 - next_analysis_start, "text": "C", "words": []},
        ]
        second = streaming.select_block_segments(
            second_raw,
            analysis_start=next_analysis_start,
            cursor=130.8,
            block_end=140.0,
            block_len=9.2,
        )
        self.assertEqual([seg["text"] for seg in second], ["C"])

    def test_boundary_extension_respects_window_and_chains(self):
        # Never extend beyond the ASR analysis window (old block_end + pad).
        limited = streaming.extend_block_end_for_segments(
            [{"start": 29.5, "end": 33.0, "text": "long"}],
            analysis_start=100.0,
            cursor=120.0,
            block_end=130.0,
            analysis_end=131.2,
            clip_len=200.0,
        )
        self.assertAlmostEqual(limited, 131.2)
        # Two crossing segments: extend to the first end, then again to the second.
        chained = streaming.extend_block_end_for_segments(
            [
                {"start": 29.0, "end": 30.6, "text": "one"},
                {"start": 30.5, "end": 31.1, "text": "two"},
            ],
            analysis_start=100.0,
            cursor=120.0,
            block_end=130.0,
            analysis_end=131.2,
            clip_len=200.0,
        )
        self.assertAlmostEqual(chained, 131.1)
        # Segments ending at or starting at the boundary do not trigger extension.
        unchanged = streaming.extend_block_end_for_segments(
            [
                {"start": 28.0, "end": 30.0, "text": "ends at boundary"},
                {"start": 30.0, "end": 31.0, "text": "starts at boundary"},
            ],
            analysis_start=100.0,
            cursor=120.0,
            block_end=130.0,
            analysis_end=131.2,
            clip_len=200.0,
        )
        self.assertAlmostEqual(unchanged, 130.0)


class TestSettings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(
            config, "SETTINGS_FILE", Path(self.tmp.name) / "settings.json"
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        keys = [
            key
            for key in list(os.environ)
            if key.startswith("BILI_DUB_ASR_")
            or key.startswith("BILI_DUB_LLM_")
            or key in (
                "BILI_DUB_BACKGROUND_MODE", "BILI_DUB_DIARIZATION_MODE",
                "BILI_DUB_DANMAKU_MODE", "BILI_DUB_TTS_ACCENT", "BILI_DUB_TTS_GENDER",
                "BILI_DUB_TRANSLATOR",
            )
        ]
        saved = {key: os.environ.pop(key) for key in keys}
        self.addCleanup(os.environ.update, saved)

    def test_defaults_and_public_shape(self):
        public = settings.public_settings()
        self.assertEqual(public["asr"]["provider"], "local")
        self.assertNotIn("api_key", public["asr"])
        self.assertFalse(public["asr"]["api_key_set"])
        self.assertEqual(public["background_mode"], "side_channel")
        self.assertEqual(public["diarization_mode"], "off")
        self.assertTrue(public["subtitles"]["show"])
        self.assertEqual(public["subtitles"]["font_scale"], 1.0)
        self.assertEqual(public["subtitles"]["color"], "#FFFFFF")
        self.assertTrue(public["subtitles"]["background"])
        self.assertEqual((public["subtitles"]["x"], public["subtitles"]["y"]), (0.5, 0.68))
        self.assertEqual(public["danmaku"]["mode"], "off")
        self.assertEqual(public["tts"], {"accent": "clone", "gender": "female"})
        self.assertIn("edgeTts", public["capabilities"])
        self.assertEqual(public["translate"]["provider"], "auto")
        self.assertFalse(public["translate"]["api_key_set"])
        self.assertNotIn("api_key", public["translate"])
        self.assertIn("asrProviders", public["capabilities"])

    def test_tts_accent_persists_and_validates(self):
        saved = settings.update_settings({"tts": {"accent": "en-gb", "gender": "male"}})
        self.assertEqual(saved["tts"], {"accent": "en-GB", "gender": "male"})
        saved = settings.update_settings({"tts": {"accent": "en-au", "gender": "robot"}})
        self.assertEqual(saved["tts"], {"accent": "en-GB", "gender": "male"})
        saved = settings.update_settings({"subtitles": {"show": False}})
        self.assertEqual(saved["tts"], {"accent": "en-GB", "gender": "male"})

    def test_job_fingerprint_tracks_audio_settings_not_display_only_settings(self):
        base = jobs.settings_fingerprint()
        settings.update_settings({"tts": {"accent": "en-US", "gender": "female"}})
        us = jobs.settings_fingerprint()
        self.assertNotEqual(base, us)
        settings.update_settings({"subtitles": {"show": False}, "danmaku": {"mode": "bilingual"}})
        self.assertEqual(us, jobs.settings_fingerprint())
        settings.update_settings({"background_mode": "off"})
        self.assertNotEqual(us, jobs.settings_fingerprint())
        settings.update_settings({"tts": {"accent": "en-GB", "gender": "male"}})
        self.assertNotEqual(us, jobs.settings_fingerprint())
        before_translate = jobs.settings_fingerprint()
        settings.update_settings(
            {
                "translate": {
                    "provider": "llm",
                    "base_url": "https://llm.test/v1",
                    "model": "mock-llm",
                    "api_key": "sk-fingerprint-ignore",
                }
            }
        )
        after_translate = jobs.settings_fingerprint()
        self.assertNotEqual(before_translate, after_translate)
        settings.update_settings({"translate": {"api_key": "sk-another-key"}})
        self.assertEqual(after_translate, jobs.settings_fingerprint())
        settings.update_settings({"translate": {"model": "mock-llm-2"}})
        self.assertNotEqual(after_translate, jobs.settings_fingerprint())

    def test_translate_settings_mask_preserve_clear_and_validate(self):
        saved = settings.update_settings(
            {
                "translate": {
                    "provider": "llm",
                    "base_url": "https://llm.test/v1/",
                    "model": "mock-llm",
                    "api_key": "sk-llm-unit-secret",
                }
            }
        )
        self.assertEqual(saved["translate"]["provider"], "llm")
        self.assertEqual(saved["translate"]["base_url"], "https://llm.test/v1")
        self.assertEqual(saved["translate"]["model"], "mock-llm")
        self.assertTrue(saved["translate"]["api_key_set"])
        self.assertNotIn("api_key", saved["translate"])
        self.assertIn(
            "sk-llm-unit-secret",
            Path(config.SETTINGS_FILE).read_text(encoding="utf-8"),
        )
        saved = settings.update_settings({"translate": {"model": "mock-llm-2"}})
        self.assertTrue(saved["translate"]["api_key_set"])
        self.assertEqual(saved["translate"]["model"], "mock-llm-2")
        self.assertIn(
            "sk-llm-unit-secret",
            Path(config.SETTINGS_FILE).read_text(encoding="utf-8"),
        )
        cleared = settings.update_settings({"translate": {"clear_api_key": True}})
        self.assertFalse(cleared["translate"]["api_key_set"])
        self.assertNotIn(
            "sk-llm-unit-secret",
            Path(config.SETTINGS_FILE).read_text(encoding="utf-8"),
        )
        saved = settings.update_settings({"translate": {"provider": "bogus"}})
        self.assertEqual(saved["translate"]["provider"], "llm")
        with self.assertRaises(ValueError):
            settings.update_settings(
                {"translate": {"provider": "llm", "base_url": "", "model": "x"}}
            )

    def test_danmaku_mode_persists_and_ignores_invalid(self):
        saved = settings.update_settings({"danmaku": {"mode": "bilingual"}})
        self.assertEqual(saved["danmaku"]["mode"], "bilingual")
        saved = settings.update_settings({"danmaku": {"mode": "replace"}})
        self.assertEqual(saved["danmaku"]["mode"], "replace")
        saved = settings.update_settings({"danmaku": {"mode": "bogus"}})
        self.assertEqual(saved["danmaku"]["mode"], "replace")

    def test_subtitle_style_clamps_persists_and_keeps_fields(self):
        saved = settings.update_settings(
            {
                "subtitles": {
                    "font_scale": 9,
                    "color": "#00ffaa",
                    "background": False,
                    "x": -1,
                    "y": 0.99,
                }
            }
        )
        sub = saved["subtitles"]
        self.assertEqual(sub["font_scale"], 1.8)
        self.assertEqual(sub["color"], "#00FFAA")
        self.assertFalse(sub["background"])
        self.assertEqual(sub["x"], 0.08)
        self.assertEqual(sub["y"], 0.94)
        # Invalid values are ignored; a partial show update keeps the style.
        saved = settings.update_settings(
            {"subtitles": {"show": False, "color": "red", "font_scale": "NaN", "x": 0.4}}
        )
        sub = saved["subtitles"]
        self.assertFalse(sub["show"])
        self.assertEqual(sub["color"], "#00FFAA")
        self.assertEqual(sub["font_scale"], 1.8)
        self.assertEqual(sub["x"], 0.4)
        self.assertEqual(sub["y"], 0.94)

    def test_cloud_key_is_masked_preserved_and_cleared(self):
        saved = settings.update_settings(
            {
                "asr": {
                    "provider": "cloud",
                    "base_url": "https://example.test/v1",
                    "model": "mock-whisper",
                    "api_key": "sk-unit-secret",
                }
            }
        )
        self.assertTrue(saved["asr"]["api_key_set"])
        self.assertNotIn("api_key", saved["asr"])
        raw = Path(config.SETTINGS_FILE).read_text(encoding="utf-8")
        self.assertIn("sk-unit-secret", raw)
        # Saving an unrelated setting keeps the stored secret.
        settings.update_settings({"subtitles": {"show": False}})
        self.assertTrue(settings.public_settings()["asr"]["api_key_set"])
        self.assertIn("sk-unit-secret", Path(config.SETTINGS_FILE).read_text(encoding="utf-8"))
        # Explicit clear removes it.
        cleared = settings.update_settings({"asr": {"clear_api_key": True}})
        self.assertFalse(cleared["asr"]["api_key_set"])
        self.assertNotIn("sk-unit-secret", Path(config.SETTINGS_FILE).read_text(encoding="utf-8"))

    def test_cloud_requires_url(self):
        with self.assertRaises(ValueError):
            settings.update_settings({"asr": {"provider": "cloud", "base_url": ""}})

    def test_unavailable_optional_features_rejected(self):
        caps = settings.capabilities()
        caps.update(demucs=False, polyvoice=False)
        with mock.patch.object(settings, "capabilities", return_value=caps):
            with self.assertRaises(ValueError):
                settings.update_settings({"background_mode": "demucs"})
            with self.assertRaises(ValueError):
                settings.update_settings({"diarization_mode": "auto"})

    def test_env_key_not_persisted_when_saving_other_settings(self):
        os.environ["BILI_DUB_ASR_API_KEY"] = "sk-env-only"
        saved = settings.update_settings({"subtitles": {"show": False}})
        self.assertTrue(saved["asr"]["api_key_set"])
        raw = Path(config.SETTINGS_FILE).read_text(encoding="utf-8")
        self.assertNotIn("sk-env-only", raw)


class _MockAsrHandler(BaseHTTPRequestHandler):
    received: dict = {}

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        if self.path != "/v1/audio/transcriptions":
            data = json.dumps({"error": {"message": "not found"}}).encode("utf-8")
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        type(self).received = {
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "body": body,
        }
        payload = {
            "language": "chinese",
            "duration": 2.0,
            "segments": [
                {"start": 0.1, "end": 0.7, "text": "你好", "avg_logprob": -0.2},
                {"start": 0.9, "end": 1.6, "text": "世界", "avg_logprob": -0.2},
            ],
            "words": [{"start": 0.1, "end": 0.6, "word": "你好"}],
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class TestCloudAsr(unittest.TestCase):
    def setUp(self):
        _MockAsrHandler.received = {}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _MockAsrHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.wav = Path(self.tmp.name) / "sample.wav"
        sf.write(str(self.wav), np.zeros(16000, dtype=np.float32), 16000)
        self.port = self.server.server_address[1]
        self.cfg = {
            "provider": "cloud",
            "base_url": f"http://127.0.0.1:{self.port}/v1",
            "model": "mock-whisper",
            "api_key": "sk-test-123",
            "timeout_seconds": 20,
            "fallback_to_local": False,
        }

    def test_request_shape_and_parse(self):
        result = asr.transcribe_cloud(self.wav, self.cfg, group=False)
        received = _MockAsrHandler.received
        self.assertEqual(received["path"], "/v1/audio/transcriptions")
        self.assertEqual(received["authorization"], "Bearer sk-test-123")
        self.assertIn(b"mock-whisper", received["body"])
        self.assertIn(b"verbose_json", received["body"])
        self.assertIn(b"sample.wav", received["body"])
        self.assertEqual(result["language"], "zh")
        self.assertEqual(result["device"], "cloud")
        self.assertEqual(len(result["segments"]), 2)
        self.assertEqual(result["segments"][0]["text"], "你好")
        self.assertEqual(result["segments"][0]["words"][0]["word"], "你好")

    def test_grouped_request_and_http_error(self):
        grouped = asr.transcribe_cloud(self.wav, self.cfg, group=True)
        self.assertGreaterEqual(len(grouped["segments"]), 1)
        bad = dict(self.cfg, base_url=f"http://127.0.0.1:{self.port}/nope")
        with self.assertRaises(transcribe.TranscriptionError) as caught:
            asr.transcribe_cloud(self.wav, bad, group=False)
        self.assertIn("404", str(caught.exception))

    def test_cloud_failure_falls_back_to_local(self):
        fake = mock.Mock()
        fake.transcribe.return_value = {"segments": [], "language": "zh", "device": "cuda"}
        with mock.patch.object(asr, "transcribe_cloud", side_effect=RuntimeError("cloud down")):
            with mock.patch.object(transcribe, "get_shared_recognizer", return_value=fake):
                result = asr.transcribe_audio(
                    self.wav, config=dict(self.cfg, fallback_to_local=True), log=lambda m: None
                )
        self.assertEqual(result["device"], "local-fallback")
        fake.transcribe.assert_called_once()


class TestSeparationAndDiarizationHelpers(unittest.TestCase):
    def test_mix_modes(self):
        voice = np.full(2400, 0.1, dtype=np.float32)
        bed = np.column_stack([np.full(2400, 0.2), np.full(2400, -0.2)]).astype(np.float32)
        off, off_bg = media.mix_voice_and_background(voice, bed, mode="off")
        self.assertFalse(off_bg)
        self.assertTrue(np.allclose(off[:, 0], voice * config.VOICE_GAIN))
        mixed, bg = media.mix_voice_and_background(voice, bed, mode="accompaniment")
        self.assertTrue(bg)
        self.assertTrue(
            np.allclose(mixed[:, 0], voice * config.VOICE_GAIN + bed[:, 0] * config.BACKGROUND_GAIN)
        )

    def test_assign_speakers_and_totals(self):
        turns = [
            {"speaker": 0, "start": 0.0, "end": 4.0},
            {"speaker": 1, "start": 4.2, "end": 9.0},
            {"speaker": 0, "start": 9.2, "end": 12.0},
        ]
        segments = [
            {"start": 0.5, "end": 3.8},
            {"start": 4.4, "end": 8.5},
            {"start": 9.3, "end": 11.8},
        ]
        diarize.assign_speakers(turns, segments)
        self.assertEqual([seg["speaker"] for seg in segments], [0, 1, 0])
        totals = diarize.speaker_totals(turns)
        self.assertAlmostEqual(totals[0], 6.8)
        self.assertAlmostEqual(totals[1], 4.8)
        self.assertEqual(diarize.primary_speaker(turns), 0)

    def test_build_reference_threshold_and_file(self):
        sr = 16000
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "voice.wav"
            sf.write(str(wav), 0.1 * np.sin(np.arange(sr * 12) / 100.0).astype(np.float32), sr)
            turns = [
                {"speaker": 0, "start": 0.0, "end": 4.0},
                {"speaker": 1, "start": 4.2, "end": 9.0},
                {"speaker": 0, "start": 9.2, "end": 12.0},
            ]
            first = diarize.build_reference(wav, turns, 0, Path(tmp) / "s0.wav")
            second = diarize.build_reference(wav, turns, 1, Path(tmp) / "s1.wav")
        self.assertIsNotNone(first)
        self.assertGreaterEqual(first["duration"], 5.3)
        self.assertIsNone(second)


class TestDanmakuTranslation(unittest.TestCase):
    def setUp(self):
        danmaku.clear_cache()
        self.addCleanup(danmaku.clear_cache)

    def test_groups_deduplicates_and_caches(self):
        calls = []

        def fake(texts, source_lang="zh", **kwargs):
            calls.append((list(texts), source_lang, kwargs.get("provider")))
            return ["EN:" + text for text in texts]

        with mock.patch.object(danmaku.translate, "translate_texts", side_effect=fake):
            result = danmaku.translate_danmaku(
                ["你好", "hello", "こんにちは", "안녕", " 你好 ", "", "123 !!"]
            )
        self.assertEqual(
            result["translations"],
            ["EN:你好", "hello", "EN:こんにちは", "EN:안녕", "EN:你好", "", "123 !!"],
        )
        self.assertEqual(result["translated"], 3)
        self.assertEqual(result["cached"], 0)
        self.assertEqual(sorted(call[1] for call in calls), ["ja", "ko", "zh"])
        self.assertTrue(all(len(call[0]) == 1 for call in calls))
        with mock.patch.object(danmaku.translate, "translate_texts", side_effect=fake) as patched:
            cached = danmaku.translate_danmaku(["你好", "hello"])
        self.assertEqual(cached["translations"], ["EN:你好", "hello"])
        self.assertEqual(cached["translated"], 0)
        self.assertEqual(cached["cached"], 1)
        patched.assert_not_called()

    def test_validation(self):
        with self.assertRaises(ValueError):
            danmaku.translate_danmaku("not-a-list")
        with self.assertRaises(ValueError):
            danmaku.translate_danmaku([1])
        with self.assertRaises(ValueError):
            danmaku.translate_danmaku(["你好"] * 21)
        self.assertEqual(danmaku.translate_danmaku([])["translations"], [])


class _FakeVoiceEncoder:
    def embeds_from_wavs(self, wavs, sample_rate=16000):
        return np.array([[1.0, 0.0]], dtype=np.float32)


class _FakeConditionModel:
    def __init__(self):
        self.conds = None
        self.ve = _FakeVoiceEncoder()

    def prepare_conditionals(self, path, exaggeration=0.5):
        self.conds = "conds:" + str(path)


class TestMultiReferenceTts(unittest.TestCase):
    def test_reference_cache_switching(self):
        with tempfile.TemporaryDirectory() as tmp:
            one = Path(tmp) / "one.wav"
            two = Path(tmp) / "two.wav"
            sf.write(str(one), 0.1 * np.ones(16000, dtype=np.float32), 16000)
            sf.write(str(two), 0.2 * np.ones(16000, dtype=np.float32), 16000)
            engine = tts.VoiceCloneEngine(log=lambda m: None)
            engine.model = _FakeConditionModel()
            engine.backend = "multilingual"
            engine.device = "cpu"
            engine.prepare_reference(one, key="speaker:0")
            engine.prepare_reference(two, key="speaker:1")
            self.assertTrue(engine.model.conds.endswith("two.wav"))
            engine.use_reference("speaker:0")
            self.assertTrue(engine.model.conds.endswith("one.wav"))
            engine.use_reference("speaker:1")
            self.assertTrue(engine.model.conds.endswith("two.wav"))
            self.assertEqual(engine.active_reference_key, "speaker:1")
            with self.assertRaises(tts.TTSError):
                engine.use_reference("missing")


class TestAccentTts(unittest.TestCase):
    def test_engine_selection_and_voice_mapping(self):
        engine = tts.get_tts_engine({"accent": "en-GB", "gender": "male"})
        self.addCleanup(tts._SHARED_EDGE_ENGINES.pop, ("en-GB", "male"), None)
        self.assertIsInstance(engine, tts.EdgeTTSEngine)
        self.assertEqual(engine.voice, "en-GB-RyanNeural")
        self.assertEqual(engine.accent, "en-GB")
        self.assertEqual(engine.gender, "male")
        self.assertEqual(engine.backend, "edge")
        self.assertEqual(engine.sr, 24000)
        clone = tts.VoiceCloneEngine(log=lambda m: None)
        self.assertIs(tts.get_tts_engine({"accent": "clone"}, tts_engine=clone), clone)
        self.assertIs(tts.get_tts_engine({}, tts_engine=clone), clone)
        self.assertIs(tts.get_tts_engine({"accent": "auto"}, tts_engine=clone), clone)
        with self.assertRaises(tts.TTSError):
            tts.EdgeTTSEngine("en-AU", "female")

    def test_edge_speak_robust_with_fake_transport_and_decoder(self):
        saved = []
        fake_edge = types.SimpleNamespace()

        class FakeCommunicate:
            def __init__(self, text, voice, rate="+0%", volume="+0%"):
                self.text = text
                self.voice = voice
                self.rate = rate
                self.volume = volume

            async def save(self, path):
                saved.append((self.text, self.voice, self.rate, self.volume))
                Path(path).write_bytes(b"fake-mp3-bytes")

        fake_edge.Communicate = FakeCommunicate

        def fake_extract(source, output, *, sr=16000, channels=1, **kwargs):
            self.assertEqual(Path(source).suffix, ".mp3")
            self.assertEqual(sr, 24000)
            self.assertEqual(channels, 1)
            arr = 0.1 * np.ones(sr // 10, dtype=np.float32)
            sf.write(str(output), arr, sr, subtype="PCM_16")
            return Path(output)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "edge_test.wav"
            with mock.patch.dict(sys.modules, {"edge_tts": fake_edge}), mock.patch.object(
                media, "extract_audio", side_effect=fake_extract
            ):
                engine = tts.EdgeTTSEngine("en-US", "female", log=lambda m: None)
                arr = engine.speak_robust("Hello there.", out, retries=0, log=None)
            self.assertEqual(saved, [("Hello there.", "en-US-AriaNeural", "+0%", "+0%")])
            self.assertGreater(arr.size, 0)
            self.assertTrue(out.exists())
            self.assertFalse(out.with_suffix(".edge.mp3").exists())
            self.assertEqual(engine.similarity_to_reference(out), 0.0)
            self.assertEqual(engine.voice_label, "美音 · 女声（Aria）")


class TestTranslationQuality(unittest.TestCase):
    @staticmethod
    def _response(content):
        response = mock.Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"choices": [{"message": {"content": content}}]}
        return response

    def test_llm_prompt_context_structured_output_and_settings(self):
        cfg = {
            "provider": "llm",
            "base_url": "https://llm.test/v1",
            "model": "mock-llm",
            "api_key": "sk-test-llm",
            "fallback_to_edge": False,
            "timeout_seconds": 30,
        }
        content = '```json\n{"translations":["Natural line one.","Natural line two."]}\n```'
        with mock.patch.object(
            translate.requests, "post", return_value=self._response(content)
        ) as post:
            out = translate.translate_texts(
                ["原文一", "原文二"],
                "zh",
                config=cfg,
                context=[{"source": "前文", "english": "Previous line."}],
            )
        self.assertEqual(out, ["Natural line one.", "Natural line two."])
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://llm.test/v1/chat/completions")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer sk-test-llm")
        self.assertEqual(kwargs["json"]["model"], "mock-llm")
        system = kwargs["json"]["messages"][0]["content"]
        self.assertEqual(kwargs["json"]["messages"][0]["role"], "system")
        self.assertIn("natural, idiomatic, conversational English", system)
        self.assertIn("previous_context", system)
        user_payload = json.loads(kwargs["json"]["messages"][1]["content"])
        self.assertEqual(user_payload["previous_context"][0]["english"], "Previous line.")
        self.assertEqual(user_payload["lines"][0]["source"], "原文一")

    def test_llm_fallback_and_parse_contract(self):
        self.assertEqual(
            translate._parse_llm_translations('[{"id":0,"text":"Good."}]', 1),
            ["Good."],
        )
        with self.assertRaises(translate.TranslationError):
            translate._parse_llm_translations('{"translations":["only one"]}', 2)
        cfg = {
            "provider": "llm",
            "base_url": "https://llm.test/v1",
            "model": "mock-llm",
            "api_key": "k",
            "fallback_to_edge": True,
            "timeout_seconds": 30,
        }
        with mock.patch.object(
            translate, "_llm_translate", side_effect=RuntimeError("down")
        ) as llm, mock.patch.object(
            translate, "_edge_batch", return_value=["Fallback OK"]
        ) as edge:
            out = translate.translate_texts(["你好"], "zh", config=cfg)
        self.assertEqual(out, ["Fallback OK"])
        llm.assert_called_once()
        edge.assert_called_once()
        with mock.patch.object(
            translate, "_llm_translate", side_effect=RuntimeError("down")
        ), mock.patch.object(translate, "_edge_batch") as edge:
            with self.assertRaises(translate.TranslationError):
                translate.translate_texts(
                    ["你好"], "zh", config=dict(cfg, fallback_to_edge=False)
                )
            edge.assert_not_called()

    def test_auto_provider_without_llm_config_uses_free_edge(self):
        cfg = {
            "provider": "auto",
            "base_url": "",
            "model": "",
            "api_key": "",
            "fallback_to_edge": True,
            "timeout_seconds": 30,
        }
        with mock.patch.object(
            translate.requests, "post"
        ) as post, mock.patch.object(
            translate, "_edge_batch", return_value=["Free OK"]
        ) as edge:
            out = translate.translate_texts(["你好"], "zh", config=cfg)
        self.assertEqual(out, ["Free OK"])
        edge.assert_called_once()
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
