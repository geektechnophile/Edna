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


class GroundingTests(unittest.TestCase):
    ROWS = [("embedded_image", "bodice.svg", "Size M, notch A", "", 0.83),
            ("page_render", "p12.png", "grainline", "", 0.42)]

    def test_format_neighbours_scores_and_weak_note(self):
        out = srv._format_neighbours(self.ROWS)
        self.assertIn("bodice.svg (similarity 0.83)", out)
        self.assertNotIn("No close corpus match", out)  # best match is strong
        weak = srv._format_neighbours([self.ROWS[1]])
        self.assertIn("No close corpus match", weak)

    def test_build_evidence_labels_and_order(self):
        ev = srv._build_evidence("A bodice block with grainline.", "Size M",
                                 self.ROWS, "corpus text here")
        self.assertLess(ev.index("Visual description"), ev.index("OCR"))
        self.assertLess(ev.index("OCR"), ev.index("similar corpus images"))
        self.assertLess(ev.index("similar corpus images"),
                        ev.index("Retrieved corpus context"))
        self.assertIn("corpus text here", ev)

    def test_grounding_instruction_forbids_invention(self):
        self.assertIn("Do not invent measurements", srv.IMAGE_GROUNDING_INSTRUCTION)
        self.assertIn("not visible or not verifiable", srv.IMAGE_GROUNDING_INSTRUCTION)

    def test_vision_describe_off(self):
        with mock.patch.dict(os.environ, {"EDNA_VISION_MODEL": "off"}):
            self.assertEqual(srv._vision_describe(b"\xff\xd8\xff", "q?"), "")

    def test_clean_drops_table_separator_rows(self):
        out = srv.clean_for_speech("| A | B |\n|---|---|\n| 1 | 2 |")
        self.assertNotIn("---", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
