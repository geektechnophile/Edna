#!/usr/bin/env python3
"""Tests for the Edna avatar server's pure helpers (stdlib only).

The WebSocket transport itself needs the `websockets` package and is
exercised manually; segmentation/timings/fallback text are pure and
covered here. Run: python3 tests/test_avatar_server.py
"""
import asyncio
import base64
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "avatar-ui" / "server"))

import edna_avatar_server as srv  # noqa: E402


class SegmentationTests(unittest.TestCase):
    def test_split_and_clean(self):
        text = ("**Bold** intro line.\n\n- see https://example.com/x for details. "
                "Mr. Aldrich recommends 1.5cm seam allowance!")
        parts = srv.split_sentences(text)
        self.assertEqual(len(parts), 3)
        self.assertEqual(parts[0], "Bold intro line.")
        self.assertNotIn("http", parts[1])
        self.assertTrue(parts[2].startswith("Mr. Aldrich"))  # abbreviation kept intact

    def test_segments_shape(self):
        segs = srv.build_segments("Hello there. General Kenobi!", "r7")
        self.assertEqual([s["index"] for s in segs], [0, 1])
        for s in segs:
            self.assertEqual(s["replyId"], "r7")
            self.assertIsNone(s["audioUrl"])          # captions/mime mode
            self.assertEqual(s["visemes"], [])
            self.assertGreater(s["duration"], 0)
            for word, t0, t1 in s["words"]:
                self.assertLessEqual(t0, t1)
        self.assertEqual(segs[0]["gesture"], {"name": "explain", "word": 0})
        self.assertNotIn("gesture", segs[1])

    def test_long_answer_truncates_with_pointer(self):
        long = " ".join(f"Sentence number {i} about seam allowances." for i in range(60))
        segs = srv.build_segments(long, "r9", max_chars=200)
        self.assertLess(sum(len(s["text"]) for s in segs), 400)
        self.assertIn("chat text above", segs[-1]["text"])

    def test_unavailable_text_hides_db_url(self):
        text = srv._unavailable_text(
            RuntimeError("failed: postgresql://postgres:secret@127.0.0.1:54322/db refused"))
        self.assertNotIn("secret", text)
        self.assertIn("database url hidden", text)
        self.assertIn("Ollama", text)


class ImageAndTtsTests(unittest.TestCase):
    def test_decode_image_ok_and_rejections(self):
        raw = b"\xff\xd8\xff\xe0fake-jpeg"
        payload = {"mime": "image/jpeg",
                   "base64": base64.b64encode(raw).decode()}
        self.assertEqual(srv.decode_image(payload), raw)
        with self.assertRaises(ValueError):
            srv.decode_image({"mime": "application/pdf", "base64": "AAAA"})
        with self.assertRaises(ValueError):
            srv.decode_image({"mime": "image/png", "base64": ""})
        with self.assertRaises(ValueError):
            srv.decode_image(None)
        big = base64.b64encode(b"\0" * (srv.MAX_IMAGE_BYTES + 1)).decode()
        with self.assertRaises(ValueError):
            srv.decode_image({"mime": "image/png", "base64": big})

    def test_segment_for_sentence(self):
        seg = srv.segment_for_sentence("Hello there world", "r3", 2)
        self.assertEqual(seg["index"], 2)
        self.assertNotIn("gesture", seg)  # gesture only on index 0
        ends = [w[2] for w in seg["words"]]
        self.assertEqual(ends, sorted(ends))
        self.assertAlmostEqual(ends[-1], seg["duration"], delta=0.01)

    def test_tts_off_returns_none(self):
        with mock.patch.dict(os.environ, {"EDNA_TTS": "off"}):
            self.assertIsNone(asyncio.run(srv._synthesize("hello", "en", "x.mp3")))

    def test_analyze_requires_supabase_url(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError) as cm:
                srv._analyze_image_sync(b"\xff\xd8\xff", "what is this?")
        self.assertIn("SUPABASE_DB_URL", str(cm.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
