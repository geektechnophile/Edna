#!/usr/bin/env python3
"""Tests for the Edna MCP server's tool implementations (stdlib only).

The MCP transport itself needs the `mcp` SDK and is exercised manually
(see mcp_server/README.md); the tool logic is plain functions, tested here
with rag/agent.py, the avatar server and the ingestion registry stubbed in
sys.modules. Run: python3 tests/test_mcp_server.py
"""
import base64
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

# --- stub rag/agent.py (the brain) ---------------------------------------
fake_agent = types.ModuleType("agent")
fake_agent.answer_question = lambda q, lang=None, k=6: {
    "answer": f"stub answer to: {q}",
    "lang": lang or "en",
    "sources": ["https://example.com/doc"],
    "retrieved": [("doc-02", "BOM", 0.91)],
}
fake_agent.retrieve_rows = lambda q, lang=None, k=6: (
    [("doc-02", "en", "BOM", "chunk body https://example.com/doc", 0.91),
     ("doc-03", "en", "Seams", "more body", 0.55)],
    lang or "en",
)
sys.modules["agent"] = fake_agent

# --- stub the avatar server (image pipeline) ------------------------------
seen_images = []
fake_srv = types.ModuleType("edna_avatar_server")
fake_srv.decode_image = lambda payload: base64.b64decode(payload["base64"])
def _fake_analyze(data, question):
    seen_images.append((data, question))
    return ("stub image answer", "en")
fake_srv._analyze_image_sync = _fake_analyze
sys.modules["edna_avatar_server"] = fake_srv

# --- stub the ingestion registry ------------------------------------------
fake_reg = types.ModuleType("registry")
class _FakeRegistry:
    db_path = Path("/tmp/fake-registry.sqlite3")
    def stats(self):
        return {"completed": 3, "failed": 1}
    def all_failed(self):
        return [{"filename": "bad.pdf", "error": "boom", "updated_at": "2026-01-01"}]
    def close(self):
        pass
fake_reg.Registry = _FakeRegistry
sys.modules["registry"] = fake_reg

import edna_mcp_server as mcp_srv  # noqa: E402


class AskTests(unittest.TestCase):
    def test_ask_shapes_result(self):
        out = mcp_srv.tool_ask_edna("What seam allowance for denim jeans?")
        self.assertIn("stub answer", out["answer"])
        self.assertEqual(out["lang"], "en")
        self.assertEqual(out["sources"], ["https://example.com/doc"])
        self.assertEqual(out["retrieved"],
                         [{"slug": "doc-02", "heading": "BOM", "similarity": 0.91}])

    def test_ask_rejects_empty(self):
        with self.assertRaises(ValueError):
            mcp_srv.tool_ask_edna("  ")


class SearchTests(unittest.TestCase):
    def test_search_serializes_rows(self):
        out = mcp_srv.tool_search_corpus("BOM for a shirt", top_k=2)
        self.assertEqual(out["lang"], "en")
        self.assertEqual(len(out["results"]), 2)
        row = out["results"][0]
        self.assertEqual(row["slug"], "doc-02")
        self.assertEqual(row["heading"], "BOM")
        self.assertEqual(row["similarity"], 0.91)
        self.assertIn("chunk body", row["content"])

    def test_search_rejects_empty(self):
        with self.assertRaises(ValueError):
            mcp_srv.tool_search_corpus("")


class AnalyzeTests(unittest.TestCase):
    def test_analyze_decodes_and_delegates(self):
        b64 = base64.b64encode(b"\xff\xd8fake-jpeg").decode()
        out = mcp_srv.tool_analyze_image(b64, mime="image/jpeg",
                                          question="check the label")
        self.assertEqual(out, {"answer": "stub image answer", "lang": "en"})
        self.assertEqual(seen_images[-1], (b"\xff\xd8fake-jpeg", "check the label"))


class IngestionTests(unittest.TestCase):
    def test_status_from_registry(self):
        out = mcp_srv.tool_ingestion_status()
        self.assertEqual(out["counts"], {"completed": 3, "failed": 1})
        self.assertEqual(out["failed"][0]["filename"], "bad.pdf")
        self.assertEqual(out["failed"][0]["error"], "boom")

    def test_ingest_stub_short_circuits(self):
        with mock.patch.dict(os.environ, {"EDNA_MCP_STUB": "1"}):
            out = mcp_srv.tool_ingest_drive_pending(dry_run=True, limit=2)
        self.assertTrue(out["stub"])
        self.assertEqual(out["returncode"], 0)


class HealthAndStubTests(unittest.TestCase):
    def test_health_lists_tools_without_secrets(self):
        with mock.patch.dict(os.environ, {"SUPABASE_DB_URL": "postgresql://x"}):
            out = mcp_srv.tool_edna_health()
        self.assertEqual(out["tools"], mcp_srv.TOOL_NAMES)
        self.assertTrue(out["supabase_configured"])
        self.assertNotIn("postgresql://x", str(out))

    def test_stub_mode_needs_no_brain(self):
        with mock.patch.dict(os.environ, {"EDNA_MCP_STUB": "1"}):
            self.assertTrue(mcp_srv.tool_ask_edna("anything")["stub"])
            self.assertTrue(mcp_srv.tool_search_corpus("anything")["stub"])
            self.assertTrue(mcp_srv.tool_analyze_image("AAAA")["stub"])
            self.assertTrue(mcp_srv.tool_ingestion_status()["stub"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
