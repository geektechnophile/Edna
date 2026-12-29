#!/usr/bin/env python3
"""Format-appropriate text/structure extraction for corpus source files.

Every parser returns an ``ExtractedDoc``: a title, the full extracted text
(sections preserved where the format has them), and a ``meta`` dict with
format-specific structure (DXF layers/entities, CSV columns, image size,
EPUB spine/toc, PDF page count, ...).

Stdlib-first: TXT/MD/CSV/JSON/SVG/DXF/DOCX/EPUB parse with no third-party
deps. PDF uses PyMuPDF -> pypdf -> a minimal built-in text extractor.
YAML uses PyYAML when installed, else a small subset parser. Images use
Pillow when installed for dimensions; OCR is out of scope (no text layer
in, metadata record out) — see ingestion README.
"""
import csv
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

SUPPORTED_EXTENSIONS = {
    ".pdf", ".svg", ".dxf", ".json", ".yaml", ".yml", ".csv",
    ".txt", ".md", ".markdown", ".docx", ".epub",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}


@dataclass
class ExtractedDoc:
    title: str
    text: str
    meta: dict = field(default_factory=dict)
    sections: list = field(default_factory=list)  # [(heading, body), ...]


# ── helpers ──────────────────────────────────────────────────────────

def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _sections_from_headings(text: str):
    """Split markdown-ish text on ## / chapter headings -> [(heading, body)]."""
    parts = re.split(r"\n(?=#{1,3}\s)", text)
    out = []
    for part in parts:
        m = re.match(r"#{1,3}\s+([^\n]+)", part)
        if m:
            out.append((m.group(1).strip(), part[m.end():].strip()))
        elif part.strip():
            out.append(("Overview", part.strip()))
    return [(h, b) for h, b in out if b]


# ── plain text / markdown ────────────────────────────────────────────

def parse_text(path: Path, data: bytes) -> ExtractedDoc:
    text = _decode(data)
    m = re.match(r"^#\s+(.+?)\s*$", text, re.M)
    return ExtractedDoc(
        title=m.group(1).strip() if m else path.stem,
        text=text,
        meta={"encoding_hint": "utf-8"},
        sections=_sections_from_headings(text),
    )


# ── CSV ──────────────────────────────────────────────────────────────

def parse_csv(path: Path, data: bytes) -> ExtractedDoc:
    text = _decode(data)
    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        raise ValueError("CSV has no rows")
    header, body_rows = rows[0], rows[1:]
    lines = [f"CSV table: {path.name} ({len(body_rows)} data rows)"]
    lines.append(" | ".join(header))
    for r in body_rows:
        lines.append(" | ".join(r))
    return ExtractedDoc(
        title=path.stem,
        text="\n".join(lines),
        meta={"columns": header, "row_count": len(body_rows)},
        sections=[("Table", "\n".join(lines[1:]))],
    )


# ── JSON / YAML ──────────────────────────────────────────────────────

def _flatten_json(obj, prefix="", out=None):
    out = out if out is not None else []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            _flatten_json(v, key, out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _flatten_json(v, f"{prefix}[{i}]", out)
    else:
        out.append((prefix, obj))
    return out


def parse_json(path: Path, data: bytes) -> ExtractedDoc:
    obj = json.loads(_decode(data))
    flat = _flatten_json(obj)
    lines = [f"{k}: {v}" for k, v in flat]
    return ExtractedDoc(
        title=path.stem,
        text="\n".join(lines),
        meta={"leaf_count": len(flat), "top_level_type": type(obj).__name__},
        sections=[("Records", "\n".join(lines))],
    )


def _yaml_subset(text: str):
    """Tiny YAML subset reader (nested maps/lists of scalars) when PyYAML
    is unavailable. Handles the simple key: value shapes typical of
    corpus sidecar files; anything exotic falls back to raw text."""
    pairs, stack = [], [(0, "")]
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        line = raw.strip()
        while stack and indent <= stack[-1][0] and len(stack) > 1:
            stack.pop()
        if line.startswith("- "):  # list item
            pairs.append((stack[-1][1] + "[]", line[2:].strip()))
            continue
        if ":" not in line:
            return None  # unsupported shape -> caller falls back
        key, _, val = line.partition(":")
        cur = f"{stack[-1][1]}.{key.strip()}" if stack[-1][1] else key.strip()
        val = val.strip()
        if val:
            pairs.append((cur, val))
        else:
            stack.append((indent, cur))
    return pairs


def parse_yaml(path: Path, data: bytes) -> ExtractedDoc:
    text = _decode(data)
    try:
        import yaml  # optional
        obj = yaml.safe_load(text)
        flat = _flatten_json(obj) if obj is not None else []
        lines = [f"{k}: {v}" for k, v in flat]
        meta = {"leaf_count": len(flat), "parser": "pyyaml"}
    except ImportError:
        pairs = _yaml_subset(text)
        lines = [f"{k}: {v}" for k, v in (pairs or [])] or text.splitlines()
        meta = {"leaf_count": len(lines), "parser": "subset-fallback"}
    return ExtractedDoc(
        title=path.stem,
        text="\n".join(lines),
        meta=meta,
        sections=[("Records", "\n".join(lines))],
    )


# ── SVG ──────────────────────────────────────────────────────────────

def parse_svg(path: Path, data: bytes) -> ExtractedDoc:
    root = ET.fromstring(data)
    texts, ids = [], []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag in ("text", "tspan") and el.text and el.text.strip():
            texts.append(el.text.strip())
        if el.get("id"):
            ids.append(el.get("id"))
        for attr in ("aria-label", "title"):
            if el.get(attr):
                texts.append(el.get(attr))
    title_el = root.find(".//{*}title")
    title = title_el.text.strip() if title_el is not None and title_el.text else path.stem
    viewbox = root.get("viewBox", "")
    body = "\n".join(texts) or "(SVG with no text nodes — geometry only)"
    meta = {"viewBox": viewbox, "element_ids": ids[:50],
            "width": root.get("width", ""), "height": root.get("height", "")}
    return ExtractedDoc(title=title, text=f"{title}\n{body}", meta=meta,
                        sections=[("Labels", body)])


# ── DXF ──────────────────────────────────────────────────────────────

def parse_dxf(path: Path, data: bytes) -> ExtractedDoc:
    text = _decode(data)
    lines = text.splitlines()
    # DXF is group-code/value pairs.
    pairs = [(lines[i].strip(), lines[i + 1].strip())
             for i in range(0, len(lines) - 1, 2)]
    entities, layers, blocks = {}, set(), set()
    in_entities = in_blocks = False
    cur_type = None
    for code, val in pairs:
        if code == "2" and val == "ENTITIES":
            in_entities, in_blocks = True, False
        elif code == "2" and val == "BLOCKS":
            in_blocks, in_entities = True, False
        elif code == "2" and val == "HEADER":
            in_entities = in_blocks = False
        elif code == "0":
            cur_type = val
            if in_entities and val != "ENDSEC":
                entities[val] = entities.get(val, 0) + 1
            if in_blocks and val == "BLOCK":
                blocks.add("")  # name follows on code 2, recorded below
        elif code == "8" and val:
            layers.add(val)
        elif code == "2" and in_blocks and cur_type == "BLOCK" and val:
            blocks.add(val)
    m = re.search(r"\$INSUNITS\s*\n\s*70\s*\n\s*(\d+)", text)
    units = {"1": "inches", "2": "feet", "4": "mm", "5": "cm", "6": "m"}.get(
        m.group(1) if m else "", "unitless/unknown")
    summary = [
        f"DXF pattern file: {path.name}",
        f"Units: {units}",
        f"Entity counts: {entities or 'none'}",
        f"Layers: {', '.join(sorted(layers)) or 'none'}",
        f"Blocks: {', '.join(sorted(b for b in blocks if b)) or 'none'}",
    ]
    # Inline TEXT/MTEXT values carry size annotations / notch labels.
    labels, i = [], 0
    while i < len(pairs) - 1:
        if pairs[i][0] == "1" and pairs[i][1]:
            labels.append(pairs[i][1])
        i += 1
    if labels:
        summary.append("Text labels: " + "; ".join(labels[:100]))
    body = "\n".join(summary)
    return ExtractedDoc(
        title=path.stem, text=body,
        meta={"units": units, "entities": entities,
              "layers": sorted(layers), "labels": labels[:100]},
        sections=[("Geometry summary", body)])


# ── DOCX (zip + XML, stdlib) ─────────────────────────────────────────

def parse_docx(path: Path, data: bytes) -> ExtractedDoc:
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml")
    root = ET.fromstring(xml)
    paras = []
    for p in root.iter(f"{{{ns['w']}}}p"):
        t = "".join(n.text or "" for n in p.iter(f"{{{ns['w']}}}t"))
        if t.strip():
            paras.append(t.strip())
    text = "\n\n".join(paras)
    title = next((p for p in paras if p), path.stem)
    return ExtractedDoc(title=title[:200], text=text,
                        meta={"paragraphs": len(paras)},
                        sections=_sections_from_headings(text) or [("Body", text)])


# ── EPUB (zip + XHTML, stdlib) ───────────────────────────────────────

def _strip_html(xhtml: str) -> str:
    xhtml = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", xhtml)
    xhtml = re.sub(r"(?i)<br\s*/?>|</(p|div|h[1-6]|li|tr)>", "\n", xhtml)
    text = re.sub(r"<[^>]+>", " ", xhtml)
    text = re.sub(r"[ \t]+", " ", text)
    return "\n".join(l.strip() for l in text.splitlines() if l.strip())


def parse_epub(path: Path, data: bytes) -> ExtractedDoc:
    sections, meta = [], {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        # Read spine order from content.opf when present.
        ordered = []
        opf_name = next((n for n in names if n.endswith(".opf")), None)
        if opf_name:
            try:
                opf = ET.fromstring(z.read(opf_name))
                ns = {"opf": "http://www.idpf.org/2007/opf"}
                manifest = {el.get("id"): el.get("href")
                            for el in opf.iter("{http://www.idpf.org/2007/opf}item")}
                base = opf_name.rsplit("/", 1)[0] + "/" if "/" in opf_name else ""
                for ref in opf.iter("{http://www.idpf.org/2007/opf}itemref"):
                    href = manifest.get(ref.get("idref"), "")
                    if href:
                        ordered.append(base + href)
                title_el = opf.find(".//{http://purl.org/dc/elements/1.1/}title")
                if title_el is not None and title_el.text:
                    meta["book_title"] = title_el.text.strip()
            except ET.ParseError:
                ordered = []
        if not ordered:
            ordered = sorted(n for n in names
                             if n.lower().endswith((".xhtml", ".html", ".htm")))
        for name in ordered:
            try:
                raw = z.read(name)
            except KeyError:
                continue
            body = _strip_html(_decode(raw))
            if body:
                heading = names and name.rsplit("/", 1)[-1]
                sections.append((heading, body))
    if not sections:
        raise ValueError("EPUB: no readable spine documents found")
    text = "\n\n".join(f"## {h}\n{b}" for h, b in sections)
    meta["spine_documents"] = len(sections)
    return ExtractedDoc(title=meta.get("book_title", path.stem), text=text,
                        meta=meta, sections=sections)


# ── PDF ──────────────────────────────────────────────────────────────

def _pdf_fallback_text(data: bytes) -> str:
    """Last-resort: pull literal strings from uncompressed content streams.
    Works for simple generated PDFs; real books need pypdf/PyMuPDF."""
    out = []
    for m in re.finditer(rb"\((?:[^()\\]|\\.)*\)\s*(?:Tj|')", data):
        s = m.group(0)
        inner = s[1:s.rfind(b")")]
        inner = inner.replace(b"\\(", b"(").replace(b"\\)", b")").replace(b"\\\\", b"\\")
        out.append(inner.decode("latin-1", errors="replace"))
    return "\n".join(out)


def parse_pdf(path: Path, data: bytes) -> ExtractedDoc:
    text, meta, sections = "", {"parser": "fallback"}, []
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(stream=data, filetype="pdf")
        meta = {"parser": "pymupdf", "pages": len(doc)}
        for i, page in enumerate(doc):
            t = page.get_text().strip()
            if t:
                sections.append((f"Page {i + 1}", t))
        text = "\n\n".join(t for _, t in sections)
    except ImportError:
        try:
            from pypdf import PdfReader  # optional
            reader = PdfReader(io.BytesIO(data))
            meta = {"parser": "pypdf", "pages": len(reader.pages)}
            for i, page in enumerate(reader.pages):
                t = (page.extract_text() or "").strip()
                if t:
                    sections.append((f"Page {i + 1}", t))
            text = "\n\n".join(t for _, t in sections)
            if not text.strip():
                raise ValueError("pypdf extracted no text")
        except Exception:
            # pypdf missing OR choked on this file -> built-in fallback
            text = _pdf_fallback_text(data)
            meta = {"parser": "fallback"}
            sections = [("Body", text)] if text else []
    if not text.strip():
        raise ValueError("PDF: no extractable text layer (image-only scan? "
                         "OCR required — not attempted)")
    return ExtractedDoc(title=path.stem, text=text, meta=meta, sections=sections)


# ── Images (metadata record; OCR out of scope) ───────────────────────

def parse_image(path: Path, data: bytes) -> ExtractedDoc:
    meta = {"bytes": len(data)}
    try:
        from PIL import Image  # optional
        with Image.open(io.BytesIO(data)) as im:
            meta.update({"width": im.width, "height": im.height,
                         "mode": im.mode, "format": im.format})
            exif = im.getexif()
            meta["has_exif"] = bool(exif)
    except Exception:  # ImportError, UnidentifiedImageError, corrupt header...
        meta["parser"] = "header-only"
        meta["note"] = "Pillow could not read image header"
    body = (f"Image file: {path.name}. Dimensions/format recorded as "
            f"metadata; no OCR text layer exists in this file. "
            f"Metadata: {meta}")
    return ExtractedDoc(title=path.stem, text=body, meta=meta,
                        sections=[("Image metadata", body)])


# ── dispatch ─────────────────────────────────────────────────────────

_PARSERS = {
    ".txt": parse_text, ".md": parse_text, ".markdown": parse_text,
    ".csv": parse_csv, ".json": parse_json, ".yaml": parse_yaml, ".yml": parse_yaml,
    ".svg": parse_svg, ".dxf": parse_dxf, ".docx": parse_docx,
    ".epub": parse_epub, ".pdf": parse_pdf,
}


def parse_file(path: Path, data: bytes = None) -> ExtractedDoc:
    """Parse raw bytes (or read from path) by extension."""
    if data is None:
        data = path.read_bytes()
    ext = path.suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return parse_image(path, data)
    parser = _PARSERS.get(ext)
    if parser is None:
        raise ValueError(f"unsupported extension {ext!r} "
                         f"(supported: {sorted(SUPPORTED_EXTENSIONS)})")
    return parser(path, data)
