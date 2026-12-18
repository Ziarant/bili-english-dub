import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from backend import bili, media, streaming, transcribe, translate, tts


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


if __name__ == "__main__":
    unittest.main()
