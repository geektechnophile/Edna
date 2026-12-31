#!/usr/bin/env python3
"""Tests for the corpus ingestion pipeline (parsers, extraction, states).

Run:  python tests/test_ingestion.py          (stdlib only)
  or: python -m pytest tests/test_ingestion.py
Embeddings are stubbed out so the suite stays offline and fast.
"""
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ingestion"))

import extract as gx          # noqa: E402
import geometry as geom       # noqa: E402
from geometry_dxf import parse_dxf_geometry  # noqa: E402
import indexer                # noqa: E402
import parsers                # noqa: E402
import visuals as vx          # noqa: E402
from registry import Registry, sha256_hex  # noqa: E402

indexer.embed_texts = lambda texts: None  # offline: chunks without vectors

GARMENT_MD = """# Tech pack — classic shirt

## Pattern notes
Ease of 4 cm at bust for comfort fit. Seam allowance 1 cm everywhere.
The grain line must run parallel to the centre front; mark every notch
and drill hole on the pattern pieces before cutting.

## Construction
Lockstitch seams at 8 SPI; overlock the side seams. Stitch type 401.
Buttonhole stitch density 28 stitches per inch on the placket.

## Fabric
Cotton shirting, 120 GSM, composition 100% cotton, fabric width 150 cm.
Shrinkage tolerance +/- 2%. Colour fastness grade 4 minimum.
"""


def dxf_bytes():
    pairs = [("0", "SECTION"), ("2", "ENTITIES"),
             ("0", "LINE"), ("8", "cut"),
             ("0", "TEXT"), ("8", "notes"), ("1", "Notch A 2cm from edge"),
             ("0", "ENDSEC"), ("0", "EOF")]
    return "\n".join(f"{c}\n{v}" for c, v in pairs).encode()


def docx_bytes():
    xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/'
           'wordprocessingml/2006/main"><w:body>'
           "<w:p><w:r><w:t>Pattern block with 2 cm ease at hip.</w:t></w:r></w:p>"
           "<w:p><w:r><w:t>Notch the armhole at the balance point.</w:t></w:r></w:p>"
           "</w:body></w:document>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def epub_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("OEBPS/content.opf",
                   '<package xmlns="http://www.idpf.org/2007/opf">'
                   '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                   "<dc:title>Pattern Cutting Basics</dc:title></metadata>"
                   '<manifest><item id="c1" href="c1.xhtml"/></manifest>'
                   '<spine><itemref idref="c1"/></spine></package>')
        z.writestr("OEBPS/c1.xhtml",
                   "<html><body><h1>Drafting the bodice</h1>"
                   "<p>Bust ease of 5 cm. Dart intake 9 cm at waist.</p>"
                   "</body></html>")
    return buf.getvalue()


def pdf_bytes():
    content = b"BT /F1 12 Tf (Bust ease 4 cm and seam allowance 1 cm) Tj ET"
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF").encode()
    return bytes(out)


def png_header_bytes(width=8, height=6):
    return (b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR"
            + width.to_bytes(4, "big") + height.to_bytes(4, "big")
            + b"\x08\x02\x00\x00\x00" + b"\x00\x00\x00\x00")


def svg_geometry_bytes():
    return (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50" width="100mm">'
            b'<path id="outline" d="M0 0 H100 V50 H0 Z"/>'
            b'<line id="grainline" x1="10" y1="25" x2="90" y2="25"/>'
            b'<text x="100" y="25">Notch A</text></svg>')


def dxf_pattern_bytes():
    def pairs(items):
        return "\n".join(f"{c}\n{v}" for c, v in items).encode()
    return pairs([
        ("0", "SECTION"), ("2", "HEADER"), ("9", "$INSUNITS"), ("70", "4"),
        ("0", "ENDSEC"),
        ("0", "SECTION"), ("2", "ENTITIES"),
        ("0", "LWPOLYLINE"), ("8", "cut"), ("70", "1"),
        ("10", "0"), ("20", "0"), ("10", "100"), ("20", "0"),
        ("10", "100"), ("20", "50"), ("10", "0"), ("20", "50"),
        ("0", "LINE"), ("8", "grainline"),
        ("10", "10"), ("20", "25"), ("11", "90"), ("21", "25"),
        ("0", "TEXT"), ("8", "notes"), ("10", "100"), ("20", "25"),
        ("1", "Notch A"),
        ("0", "ENDSEC"), ("0", "EOF"),
    ])


def epub_with_image_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("OEBPS/content.opf",
                   '<package xmlns="http://www.idpf.org/2007/opf">'
                   '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                   "<dc:title>Pattern Cutting Basics</dc:title></metadata>"
                   '<manifest><item id="c1" href="c1.xhtml"/></manifest>'
                   '<spine><itemref idref="c1"/></spine></package>')
        z.writestr("OEBPS/c1.xhtml",
                   '<html><body><h1>Drafting the bodice</h1>'
                   '<img src="images/bodice.png" alt="Bodice front diagram"/>'
                   "<p>Bust ease of 5 cm. Dart intake 9 cm at waist.</p>"
                   "</body></html>")
        z.writestr("OEBPS/images/bodice.png", png_header_bytes())
    return buf.getvalue()


def docx_with_image_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml",
                   '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                   'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'
                   "Bodice block diagram.</w:t></w:r></w:p></w:body></w:document>")
        z.writestr("word/media/image1.png", png_header_bytes())
    return buf.getvalue()


class ParserTests(unittest.TestCase):
    def test_markdown(self):
        doc = parsers.parse_file(Path("pack.md"), GARMENT_MD.encode())
        self.assertIn("Tech pack", doc.title)
        self.assertTrue(doc.sections)

    def test_csv(self):
        doc = parsers.parse_file(Path("pom.csv"), b"point,cm\nbust,96\nwaist,80\n")
        self.assertEqual(doc.meta["row_count"], 2)
        self.assertIn("bust", doc.text)

    def test_json(self):
        data = json.dumps({"bust_cm": 96, "ease_cm": 4}).encode()
        doc = parsers.parse_file(Path("spec.json"), data)
        self.assertIn("bust_cm: 96", doc.text)

    def test_yaml(self):
        doc = parsers.parse_file(Path("spec.yaml"), b"bust_cm: 96\nease_cm: 4\n")
        self.assertIn("bust_cm", doc.text)

    def test_svg(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">' \
              b"<title>Bodice front</title><text>Notch A</text></svg>"
        doc = parsers.parse_file(Path("bodice.svg"), svg)
        self.assertEqual(doc.title, "Bodice front")
        self.assertIn("Notch A", doc.text)

    def test_dxf(self):
        doc = parsers.parse_file(Path("bodice.dxf"), dxf_bytes())
        self.assertIn("LINE", str(doc.meta["entities"]))
        self.assertIn("cut", doc.meta["layers"])
        self.assertIn("Notch A", doc.text)

    def test_docx(self):
        doc = parsers.parse_file(Path("block.docx"), docx_bytes())
        self.assertIn("2 cm ease", doc.text)

    def test_epub(self):
        doc = parsers.parse_file(Path("book.epub"), epub_bytes())
        self.assertEqual(doc.title, "Pattern Cutting Basics")
        self.assertIn("Bust ease of 5 cm", doc.text)

    def test_pdf(self):
        doc = parsers.parse_file(Path("draft.pdf"), pdf_bytes())
        self.assertIn("ease", doc.text.lower())

    def test_image(self):
        doc = parsers.parse_file(Path("photo.png"), b"\x89PNG\r\n\x1a\n" + b"0" * 32)
        self.assertIn("Image file", doc.text)


class ExtractTests(unittest.TestCase):
    def test_facts_and_category(self):
        doc = parsers.parse_file(Path("pack.md"), GARMENT_MD.encode())
        ext = gx.extract(doc)
        kinds = {f["kind"] for f in ext.facts}
        self.assertIn("pattern_geometry", kinds)
        self.assertIn("stitch_pair", kinds)
        self.assertIn("fabric_spec", kinds)
        self.assertIn("ease_formula", kinds)
        self.assertEqual(ext.language, "en")
        self.assertEqual(gx.validate(ext), [])

    def test_telugu_detection(self):
        ext = gx.extract(parsers.parse_file(
            Path("x.md"), "# శీర్షిక\n\nఇది తెలుగు వచనం. ".encode()))
        self.assertEqual(ext.language, "te")


class VisualTests(unittest.TestCase):
    def test_svg_geometry(self):
        geometry, metrics = geom.parse_svg_geometry(svg_geometry_bytes())
        self.assertGreaterEqual(metrics["closed_outline_count"], 1)
        self.assertAlmostEqual(metrics["total_length"], 380.0, delta=0.1)
        self.assertGreaterEqual(metrics["grainline_count"], 1)
        self.assertGreaterEqual(metrics["notch_count"], 1)
        report = geom.validate_geometry(geometry, metrics, "svg")
        self.assertIn("units", {r["check"] for r in report})
        self.assertNotEqual(geom.validation_status(report), "fail")

    def test_dxf_geometry(self):
        geometry, metrics = parse_dxf_geometry(dxf_pattern_bytes())
        self.assertEqual(metrics["units"], "mm")
        self.assertGreaterEqual(metrics["closed_outline_count"], 1)
        self.assertAlmostEqual(metrics["total_length"], 380.0, delta=0.1)
        self.assertIn("Notch A", {l["text"] for l in geometry["labels"]})
        self.assertGreaterEqual(metrics["grainline_count"], 1)
        self.assertGreaterEqual(metrics["notch_count"], 1)

    def test_epub_embedded_image_extraction(self):
        assets = vx.extract_visual_assets(Path("book.epub"), epub_with_image_bytes())
        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0].source_kind, "embedded_image")
        self.assertEqual(assets[0].caption_hint, "Bodice front diagram")

    def test_docx_embedded_image_extraction(self):
        assets = vx.extract_visual_assets(Path("block.docx"), docx_with_image_bytes())
        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0].locator, "word/media/image1.png")

    def test_standalone_image_processing(self):
        with tempfile.TemporaryDirectory() as td:
            opts = vx.VisualOptions(ocr="off", vision_embed=False,
                                    out_dir=Path(td) / "visuals")
            records = vx.process_visual_assets(
                "diagram.png", png_header_bytes(8, 6), "a" * 64, opts)
            self.assertEqual(len(records), 1)
            rec = records[0]
            self.assertEqual(rec["source_kind"], "standalone_image")
            self.assertEqual((rec["width_px"], rec["height_px"]), (8, 6))
            self.assertTrue(Path(rec["storage_path"]).exists()
                            or Path(td, "visuals").exists())

    def test_clip_output_coercion(self):
        class Out:
            pooler_output = [[0.1, 0.2]]

            def __bool__(self):  # avoid `or` short-circuit surprises in test fakes
                return True

        class WithEmbeds:
            image_embeds = [[0.3, 0.4]]

        self.assertEqual(vx.coerce_image_features(Out()), [[0.1, 0.2]])
        self.assertEqual(vx.coerce_image_features(WithEmbeds()), [[0.3, 0.4]])
        self.assertEqual(vx.coerce_image_features({"image_embeds": [[1.0]]}), [[1.0]])
        self.assertEqual(vx.coerce_image_features(([[2.0]],)), [[2.0]])

    def test_schema_has_visual_tables(self):
        # Regression guard: the visual DDL must live in schema.sql itself,
        # not only in the cloud migration — otherwise `psql -f schema.sql`
        # on a local Supabase silently creates no visual tables.
        sql = (ROOT / "ingestion" / "schema.sql").read_text(encoding="utf-8").lower()
        self.assertIn("create table if not exists garment_knowledge_visual_assets", sql)
        self.assertIn("create table if not exists garment_knowledge_visual_ocr_blocks", sql)
        self.assertIn("embedding vector(512)", sql)
        self.assertIn("unique (source_sha256, ordinal)", sql)
        self.assertIn("add column if not exists visual_count", sql)
        self.assertIn("pg_trgm", sql)

    def test_dxf_visual_processing_geometry(self):
        with tempfile.TemporaryDirectory() as td:
            opts = vx.VisualOptions(ocr="off", vision_embed=False,
                                    out_dir=Path(td) / "visuals")
            records = vx.process_visual_assets(
                "bodice.dxf", dxf_pattern_bytes(), "b" * 64, opts)
            self.assertEqual(len(records), 1)
            rec = records[0]
            self.assertEqual(rec["source_kind"], "vector_file")
            self.assertEqual(rec["metrics"]["units"], "mm")
            self.assertIn("Vector geometry", rec["caption"])
            self.assertIn("Notch A", rec["ocr_text"])
            self.assertNotEqual(rec["validation_status"], "fail")
            heading, body = vx.visual_chunk_text(rec)
            self.assertIn("Visuals", heading)
            self.assertIn("Notches", body)


class PipelineTests(unittest.TestCase):
    def test_registry_dedup(self):
        with tempfile.TemporaryDirectory() as td:
            reg = Registry(Path(td) / "r.sqlite3")
            sha = sha256_hex(b"hello")
            reg.upsert(sha, "a.txt")
            reg.set_status(sha, "completed")
            self.assertTrue(reg.is_done(sha))
            reg.close()

    def test_local_end_to_end(self):
        import ingest as pipeline

        class Args:  # minimal namespace
            verbose = False
            strict = False
            require_embeddings = False
            supabase_url = None
            limit = 0

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "corpus"
            pending = root / pipeline.PENDING_DIRNAME
            pending.mkdir(parents=True)
            (pending / "pack.md").write_text(GARMENT_MD, encoding="utf-8")
            (pending / "bad.txt").write_text("x", encoding="utf-8")
            (pending / "pack-copy.md").write_text(GARMENT_MD, encoding="utf-8")

            reg = Registry(Path(td) / "r.sqlite3")
            pipe = pipeline.LocalPipeline(type("A", (), {
                "local_root": str(root), "verbose": False, "strict": False,
                "require_embeddings": False, "supabase_url": None,
                "limit": 0})(), reg)
            pipeline.setup_logging(False)
            stats = pipe.run_pass()
            self.assertEqual(stats["completed"], 2)   # pack + duplicate copy
            self.assertEqual(stats["failed"], 1)      # bad.txt
            self.assertTrue((root / pipeline.COMPLETED_DIRNAME / "pack.md").exists())
            self.assertTrue((root / pipeline.COMPLETED_DIRNAME / "pack-copy.md").exists())
            self.assertTrue((root / pipeline.FAILED_DIRNAME / "bad.txt").exists())
            self.assertTrue((root / pipeline.FAILED_DIRNAME / "bad.txt.error.log").exists())
            self.assertEqual(reg.stats().get("completed"), 1)  # one distinct hash
            self.assertEqual(reg.stats().get("failed"), 1)
            # second pass: nothing left pending -> resumable no-op
            self.assertEqual(pipe.run_pass()["seen"], 0)
            reg.close()

    def test_local_dry_run_changes_nothing(self):
        import ingest as pipeline

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "corpus"
            pending = root / pipeline.PENDING_DIRNAME
            pending.mkdir(parents=True)
            (pending / "pack.md").write_text(GARMENT_MD, encoding="utf-8")
            (pending / "notes.txt").write_text("hello", encoding="utf-8")

            reg = Registry(Path(td) / "r.sqlite3")
            pipe = pipeline.LocalPipeline(type("A", (), {
                "local_root": str(root), "verbose": False, "strict": False,
                "require_embeddings": False, "supabase_url": None,
                "limit": 0, "dry_run": True})(), reg)
            pipeline.setup_logging(False)
            stats = pipe.run_pass()
            self.assertEqual(stats["seen"], 2)
            self.assertEqual(stats["completed"], 0)
            self.assertEqual(stats["failed"], 0)
            self.assertTrue((pending / "pack.md").exists())  # untouched
            self.assertEqual(list((root / pipeline.COMPLETED_DIRNAME).iterdir()), [])
            reg.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
