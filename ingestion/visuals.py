#!/usr/bin/env python3
"""Visual asset extraction, OCR, vision embeddings and captions.

Extracts every embedded image/diagram from PDF/EPUB/DOCX, treats
standalone images as visual knowledge, and keeps SVG/DXF originals as
vector assets (geometry is parsed separately in geometry.py). Optional
backends degrade gracefully: no PyMuPDF/pypdf -> no PDF visuals (logged);
no Tesseract/EasyOCR -> OCR skipped; no transformers -> no vision
embedding. Assets are recorded even when a backend fails.
"""
import base64
import hashlib
import io
import json
import logging
import mimetypes
import os
import re
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

import geometry as geom
from geometry_dxf import parse_dxf_geometry

log = logging.getLogger(__name__)
HERE = Path(__file__).resolve().parent

IMAGE_MIME_BY_EXT = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
    ".tif": "image/tiff", ".tiff": "image/tiff", ".svg": "image/svg+xml",
}
VISION_MODEL_DEFAULT = "openai/clip-vit-base-patch32"
VISION_DIM = 512
EXPORT_EXT_BY_MIME = {
    "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif",
    "image/webp": "webp", "image/bmp": "bmp", "image/tiff": "tif",
    "image/svg+xml": "svg", "application/dxf": "dxf",
    "application/octet-stream": "bin",
}


@dataclass
class VisualOptions:
    enabled: bool = True
    ocr: str = "auto"               # auto|off|tesseract|easyocr
    ocr_lang: str = "eng"
    vision_embed: bool = True
    caption: str = "off"            # off|ollama
    geometry: bool = True
    limit: int = 0                  # 0 = unlimited
    strict: bool = False
    store_artifacts: bool = True
    out_dir: Path = None


@dataclass
class VisualAsset:
    source_kind: str                # embedded_image|page_render|standalone_image|vector_file
    data: bytes
    mime_type: str
    locator: str = ""
    page_number: int = None
    caption_hint: str = None
    filename_hint: str = ""
    metadata: dict = field(default_factory=dict)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _mime_for(name_or_ext, default="application/octet-stream"):
    ext = name_or_ext.lower()
    if not ext.startswith("."):
        ext = Path(ext).suffix.lower()
    if ext in IMAGE_MIME_BY_EXT:
        return IMAGE_MIME_BY_EXT[ext]
    mime, _ = mimetypes.guess_type("file" + ext)
    return mime or default


def image_dimensions(data: bytes):
    """(width, height, format) via Pillow when available, else PNG header."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            return im.width, im.height, (im.format or "").lower()
    except Exception:
        pass
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w = int.from_bytes(data[16:20], "big")
        h = int.from_bytes(data[20:24], "big")
        return w, h, "png"
    return None, None, ""


# ── extraction ───────────────────────────────────────────────────────

def _epub_assets(zf):
    names = zf.namelist()
    alt_by_src = {}
    for name in names:
        if not name.lower().endswith((".xhtml", ".html", ".htm")):
            continue
        try:
            html = zf.read(name).decode("utf-8", errors="replace")
        except KeyError:
            continue
        for tag in re.findall(r"(?is)<img\b[^>]*>", html):
            src_m = re.search(r"""\bsrc\s*=\s*["']([^"']+)["']""", tag, re.I)
            if not src_m:
                continue
            alt_m = re.search(r"""\balt\s*=\s*["']([^"']*)["']""", tag, re.I)
            title_m = re.search(r"""\btitle\s*=\s*["']([^"']*)["']""", tag, re.I)
            caption = ""
            if alt_m and alt_m.group(1).strip():
                caption = alt_m.group(1).strip()
            elif title_m and title_m.group(1).strip():
                caption = title_m.group(1).strip()
            if caption:
                src = src_m.group(1)
                alt_by_src[src] = caption
                alt_by_src[Path(src.split("#")[0]).name] = caption
    assets = []
    for name in names:
        ext = Path(name).suffix.lower()
        if ext not in IMAGE_MIME_BY_EXT or ext == ".svg":
            continue
        try:
            data = zf.read(name)
        except KeyError:
            continue
        caption = alt_by_src.get(name) or alt_by_src.get(Path(name).name)
        assets.append(VisualAsset(
            source_kind="embedded_image", data=data,
            mime_type=_mime_for(ext), locator=name,
            caption_hint=caption, filename_hint=Path(name).name,
            metadata={"epub_path": name}))
    # SVG images inside EPUBs are vector diagrams: keep them as vector assets.
    for name in names:
        if Path(name).suffix.lower() == ".svg":
            try:
                data = zf.read(name)
            except KeyError:
                continue
            assets.append(VisualAsset(
                source_kind="vector_file", data=data, mime_type="image/svg+xml",
                locator=name, caption_hint=alt_by_src.get(Path(name).name),
                filename_hint=Path(name).name, metadata={"epub_path": name}))
    return assets


def _docx_caption_map(zf):
    captions, targets = {}, {}
    try:
        rels_root = ET.fromstring(zf.read("word/_rels/document.xml.rels"))
    except Exception:
        rels_root = None
    if rels_root is not None:
        for rel in rels_root.iter():
            rid = rel.get("Id")
            target = rel.get("Target", "")
            if rid and target:
                targets[rid] = target
                targets[Path(target).name] = target
    try:
        root = ET.fromstring(zf.read("word/document.xml"))
    except Exception:
        return captions, targets
    parent = {child: par for par in root.iter() for child in par}
    for el in root.iter():
        if not el.tag.rsplit("}", 1)[-1] == "blip":
            continue
        rid = None
        for k, v in el.attrib.items():
            if k.rsplit("}", 1)[-1] == "embed":
                rid = v
        target = targets.get(rid, "")
        if not target:
            continue
        # Climb to the paragraph and look for docPr descr/title nearby.
        node, caption = el, ""
        for _ in range(8):
            node = parent.get(node)
            if node is None:
                break
            if node.tag.rsplit("}", 1)[-1] == "p":
                for sub in node.iter():
                    if sub.tag.rsplit("}", 1)[-1] == "docPr":
                        caption = (sub.get("descr") or sub.get("title") or "").strip()
                        if caption:
                            break
                break
        if caption:
            captions[target] = caption
            captions[Path(target).name] = caption
    return captions, targets


def _docx_assets(zf):
    captions, _ = _docx_caption_map(zf)
    assets = []
    for name in zf.namelist():
        if not name.startswith("word/media/"):
            continue
        ext = Path(name).suffix.lower()
        if ext not in IMAGE_MIME_BY_EXT:
            continue
        try:
            data = zf.read(name)
        except KeyError:
            continue
        kind = "vector_file" if ext == ".svg" else "embedded_image"
        assets.append(VisualAsset(
            source_kind=kind, data=data, mime_type=_mime_for(ext),
            locator=name, caption_hint=captions.get(name) or captions.get(Path(name).name),
            filename_hint=Path(name).name, metadata={"docx_path": name}))
    return assets


def _pdf_assets(data):
    assets = []
    try:
        import fitz  # PyMuPDF
    except ImportError:
        try:
            from pypdf import PdfReader
        except Exception as e:
            log.warning("PDF visual extraction unavailable (install PyMuPDF): %s", e)
            return assets
        try:
            reader = PdfReader(io.BytesIO(data))
            for pno, page in enumerate(reader.pages, 1):
                try:
                    images = list(page.images)
                except Exception:
                    continue
                for im in images:
                    assets.append(VisualAsset(
                        source_kind="embedded_image", data=im.data,
                        mime_type=getattr(im, "mime_type", None) or _mime_for(im.name),
                        locator=f"page {pno} {im.name}", page_number=pno,
                        filename_hint=im.name))
        except Exception as e:
            log.warning("pypdf visual extraction failed: %s", e)
        return assets

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as e:
        log.warning("PyMuPDF could not open PDF for visuals: %s", e)
        return assets
    zoom = 150 / 72.0
    for pno, page in enumerate(doc, 1):
        try:
            image_infos = page.get_images(full=True)
        except Exception:
            image_infos = []
        for img in image_infos:
            xref = img[0]
            try:
                info = doc.extract_image(xref)
            except Exception:
                continue
            img_bytes = info.get("image")
            if not img_bytes:
                continue
            ext = (info.get("ext") or "png").lower()
            assets.append(VisualAsset(
                source_kind="embedded_image", data=img_bytes,
                mime_type=_mime_for("." + ext.replace("jpg", "jpeg")),
                locator=f"page {pno} xref {xref}", page_number=pno,
                metadata={"xref": xref, "width": info.get("width"),
                          "height": info.get("height"), "colorspace": info.get("colorspace")}))
        try:
            drawings = page.get_drawings()
        except Exception:
            drawings = []
        if len(drawings) >= 20:  # vector-heavy page: likely a technical drawing
            try:
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                assets.append(VisualAsset(
                    source_kind="page_render", data=pix.tobytes("png"),
                    mime_type="image/png", locator=f"page {pno} render",
                    page_number=pno,
                    metadata={"render_dpi": 150, "drawing_count": len(drawings),
                              "width": pix.width, "height": pix.height}))
            except Exception as e:
                log.warning("PDF page %d render failed: %s", pno, e)
    return assets


def extract_visual_assets(path: Path, data: bytes) -> list:
    ext = path.suffix.lower()
    if ext in IMAGE_MIME_BY_EXT and ext != ".svg":
        return [VisualAsset(source_kind="standalone_image", data=data,
                            mime_type=_mime_for(ext), filename_hint=path.name)]
    if ext == ".svg":
        caption = None
        m = re.search(r"(?is)<title[^>]*>(.*?)</title>", data.decode("utf-8", "ignore"))
        if m:
            caption = re.sub(r"\s+", " ", m.group(1)).strip() or None
        return [VisualAsset(source_kind="vector_file", data=data,
                            mime_type="image/svg+xml", caption_hint=caption,
                            filename_hint=path.name)]
    if ext == ".dxf":
        return [VisualAsset(source_kind="vector_file", data=data,
                            mime_type="application/dxf", filename_hint=path.name)]
    if ext == ".epub":
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return _epub_assets(zf)
    if ext == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return _docx_assets(zf)
    if ext == ".pdf":
        return _pdf_assets(data)
    return []


# ── OCR ──────────────────────────────────────────────────────────────

_easyocr_reader = None


def _ocr_tesseract(data: bytes, lang: str):
    import pytesseract
    from PIL import Image
    img = Image.open(io.BytesIO(data))
    raw = pytesseract.image_to_data(img, lang=lang, output_type=pytesseract.Output.DICT)
    lines, order = {}, []
    n = len(raw.get("text", []))
    for i in range(n):
        txt = (raw["text"][i] or "").strip()
        if not txt:
            continue
        key = (raw["block_num"][i], raw["par_num"][i], raw["line_num"][i])
        if key not in lines:
            lines[key] = {"texts": [], "x0": 10**9, "y0": 10**9, "x1": 0, "y1": 0, "confs": []}
            order.append(key)
        entry = lines[key]
        entry["texts"].append(txt)
        try:
            x, y = int(raw["left"][i]), int(raw["top"][i])
            w, h = int(raw["width"][i]), int(raw["height"][i])
            c = float(raw["conf"][i])
        except Exception:
            continue
        entry["x0"] = min(entry["x0"], x)
        entry["y0"] = min(entry["y0"], y)
        entry["x1"] = max(entry["x1"], x + w)
        entry["y1"] = max(entry["y1"], y + h)
        if c >= 0:
            entry["confs"].append(c)
    blocks = []
    for no, key in enumerate(order):
        e = lines[key]
        conf = round(sum(e["confs"]) / len(e["confs"]) / 100.0, 4) if e["confs"] else None
        blocks.append({"block_no": no, "text": " ".join(e["texts"]),
                       "confidence": conf,
                       "bbox": {"x0": e["x0"], "y0": e["y0"], "x1": e["x1"], "y1": e["y1"]}})
    text = "\n".join(b["text"] for b in blocks)
    confs = [b["confidence"] for b in blocks if b["confidence"] is not None]
    return text, blocks, (round(sum(confs) / len(confs), 4) if confs else None)


def _ocr_easyocr(data: bytes, lang: str):
    global _easyocr_reader
    import easyocr
    langs = ["en"] + (["te"] if "tel" in lang or lang.startswith("te") else [])
    if _easyocr_reader is None:
        _easyocr_reader = easyocr.Reader(langs, gpu=False, verbose=False)
    from PIL import Image
    import numpy as np
    img = Image.open(io.BytesIO(data)).convert("RGB")
    results = _easyocr_reader.readtext(np.array(img))
    blocks = []
    for no, (bbox_pts, txt, conf) in enumerate(results):
        xs = [p[0] for p in bbox_pts]
        ys = [p[1] for p in bbox_pts]
        blocks.append({"block_no": no, "text": txt, "confidence": round(float(conf), 4),
                       "bbox": {"x0": round(min(xs)), "y0": round(min(ys)),
                                "x1": round(max(xs)), "y1": round(max(ys))}})
    confs = [b["confidence"] for b in blocks]
    return ("\n".join(b["text"] for b in blocks), blocks,
            round(sum(confs) / len(confs), 4) if confs else None)


def run_ocr(data: bytes, options: VisualOptions) -> dict:
    """OCR one raster asset. Returns status/text/blocks/confidence/engine/error."""
    if options.ocr == "off":
        return {"status": "skipped", "text": "", "blocks": [], "confidence": None,
                "engine": None, "error": "OCR disabled"}
    backends = []
    if options.ocr in ("auto", "tesseract"):
        backends.append(("tesseract", _ocr_tesseract))
    if options.ocr in ("auto", "easyocr"):
        backends.append(("easyocr", _ocr_easyocr))
    errors = []
    for name, fn in backends:
        try:
            text, blocks, conf = fn(data, options.ocr_lang)
            return {"status": "done", "text": text, "blocks": blocks,
                    "confidence": conf, "engine": name, "error": None}
        except Exception as e:
            errors.append(f"{name}: {e}")
            continue
    explicit = options.ocr in ("tesseract", "easyocr")
    return {"status": "failed" if explicit else "skipped", "text": "", "blocks": [],
            "confidence": None, "engine": None, "error": "; ".join(errors) or "no OCR backend"}


# ── vision embeddings / captions ─────────────────────────────────────

def coerce_image_features(out):
    """Normalize CLIP get_image_features outputs across transformers versions.

    Returns a tensor (or tensor-like) holding the 2D image embedding.
    Handles Tensor, dict, tuple/list, and BaseModelOutputWithPooling-style
    objects exposing image_embeds / pooler_output / last_hidden_state.
    """
    feats = out
    if hasattr(feats, "norm"):
        return feats
    candidates = []
    if isinstance(feats, dict):
        candidates = [feats.get(k) for k in
                      ("image_embeds", "pooler_output", "last_hidden_state", "logits")]
    elif isinstance(feats, (tuple, list)):
        candidates = [feats[0]] if feats else []
    else:
        candidates = [getattr(feats, k, None) for k in
                      ("image_embeds", "pooler_output", "last_hidden_state", "logits")]
    # NOTE: identity checks only — truthiness on a torch tensor raises.
    feats = next((c for c in candidates if c is not None), None)
    if feats is not None and getattr(feats, "ndim", None) == 3:
        feats = feats[:, 0]
    return feats


class VisionEmbedder:
    def __init__(self):
        self.model = None
        self.processor = None
        self.failed = False
        self.model_name = os.environ.get("CORPUS_VISION_MODEL", VISION_MODEL_DEFAULT)
        device = os.environ.get("CORPUS_EMBED_DEVICE", "cpu").lower()
        self.device = device if device in ("cpu", "cuda") else "cpu"

    def embed(self, data: bytes):
        if self.failed:
            return None
        try:
            if self.model is None:
                from transformers import CLIPModel, CLIPProcessor
                log.info("loading vision model %s on device=%s",
                         self.model_name, self.device)
                self.processor = CLIPProcessor.from_pretrained(self.model_name)
                self.model = CLIPModel.from_pretrained(self.model_name)
                self.model.to(self.device)
                self.model.eval()
            import torch
            from PIL import Image
            img = Image.open(io.BytesIO(data)).convert("RGB")
            inputs = self.processor(images=img, return_tensors="pt")
            inputs = {k: v.to(self.device) for k, v in inputs.items()}
            with torch.no_grad():
                out = self.model.get_image_features(**inputs)
            # transformers versions differ: get_image_features may return a
            # Tensor, a dict, or a BaseModelOutputWithPooling (whose
            # pooler_output/image_embeds holds the embedding). Normalize
            # all shapes to the 2D feature tensor before use.
            feats = coerce_image_features(out)
            import torch as _torch
            if not isinstance(feats, _torch.Tensor):
                raise TypeError(f"unexpected CLIP image feature output: {type(out).__name__}")
            feats = feats / feats.norm(dim=-1, keepdim=True).clamp_min(1e-12)
            vec = [float(x) for x in feats[0].tolist()]
            if len(vec) != VISION_DIM:
                log.warning("vision model dim %d != schema dim %d; skipping embedding",
                            len(vec), VISION_DIM)
                self.failed = True
                return None
            return vec
        except Exception as e:
            log.warning("vision embedding unavailable (%s) — asset stored without vector", e)
            self.failed = True
            return None


def ollama_caption(data: bytes, model: str = None) -> str:
    model = model or os.environ.get("CORPUS_VISION_CAPTION_MODEL", "llava:7b")
    host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    payload = json.dumps({
        "model": model,
        "prompt": ("Describe this garment/sewing technical image briefly: "
                   "what pattern piece or diagram is shown, any visible labels, "
                   "notches, grainlines, seam allowances, or measurements?"),
        "stream": False,
        "images": [base64.b64encode(data).decode("ascii")],
    }).encode()
    req = urllib.request.Request(host + "/api/generate", data=payload,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=180) as resp:
        out = json.loads(resp.read().decode("utf-8", "replace"))
    return ((out.get("message") or {}).get("content") or "").strip()


# ── per-file processing ──────────────────────────────────────────────

def geometry_summary_text(geometry: dict, metrics: dict) -> str:
    lines = [
        f"Vector geometry ({metrics.get('source_format')}): units={metrics.get('units')}, "
        f"primitives={metrics.get('primitive_count')}, "
        f"closed_outlines={metrics.get('closed_outline_count')}, "
        f"total_length={metrics.get('total_length')}, labels={metrics.get('label_count')}",
    ]
    if metrics.get("notch_count"):
        lines.append(f"Notches/drill holes: {metrics['notch_count']} — "
                     f"{geometry.get('notches', [])[:10]}")
    if metrics.get("grainline_count"):
        lines.append(f"Grainlines: {metrics['grainline_count']} — "
                     f"{geometry.get('grainlines', [])[:5]}")
    if metrics.get("seam_allowance_count"):
        lines.append(f"Seam allowances: {metrics['seam_allowance_count']} "
                     f"width_estimates={metrics.get('seam_allowance_width_estimates')}")
    labels = [l["text"] for l in geometry.get("labels", [])[:50]]
    if labels:
        lines.append("Labels: " + "; ".join(labels))
    return "\n".join(lines)


def process_visual_assets(name: str, data: bytes, source_sha256: str,
                          options: VisualOptions = None) -> list:
    """Extract + OCR/embed/caption/geometry for one source file.

    Returns index-ready record dicts (binary bytes are written to artifact
    storage and not retained in the records). Never raises: per-asset
    errors are recorded in metadata and `has_error`.
    """
    options = options or VisualOptions()
    if not options.enabled:
        return []
    path = Path(name)
    try:
        assets = extract_visual_assets(path, data)
    except Exception as e:
        log.warning("[%s] visual extraction failed: %s", name, e)
        return [{"source_sha256": source_sha256, "asset_sha256": source_sha256,
                 "ordinal": 1, "source_kind": "embedded_image",
                 "source_filename": name, "locator": "extraction_failed",
                 "mime_type": "application/octet-stream", "byte_size": len(data),
                 "storage_path": None, "ocr_status": "failed", "ocr_text": "",
                 "ocr_blocks": [], "ocr_confidence": None, "caption": None,
                 "caption_source": None, "embedding_model": None, "embedding": None,
                 "geometry": {}, "metrics": {}, "validation_status": "fail",
                 "validation_report": [{"check": "visual_extraction", "severity": "error",
                                        "message": str(e)}],
                 "metadata": {"errors": [f"visual_extraction: {e}"]}, "has_error": True}]
    if options.limit and len(assets) > options.limit:
        log.warning("[%s] visual assets %d exceed limit %d; keeping first %d",
                    name, len(assets), options.limit, options.limit)
        assets = assets[:options.limit]

    embedder = VisionEmbedder() if options.vision_embed else None
    out_base = Path(options.out_dir) if options.out_dir else (
        HERE / "out" / "visuals" / source_sha256[:12])
    records = []

    for ordinal, asset in enumerate(assets, 1):
        errors = []
        asset_sha = sha256_hex(asset.data)
        ext = (Path(asset.locator or asset.filename_hint or "").suffix.lower()
               or "." + EXPORT_EXT_BY_MIME.get(asset.mime_type, "bin")).lstrip(".")
        storage_path = None
        if options.store_artifacts:
            try:
                out_base.mkdir(parents=True, exist_ok=True)
                artifact = out_base / f"{ordinal:03d}-{asset_sha[:12]}.{ext}"
                artifact.write_bytes(asset.data)
                try:
                    storage_path = str(artifact.resolve().relative_to(HERE.parent.resolve()))
                except Exception:
                    storage_path = str(artifact)
            except Exception as e:
                errors.append(f"artifact_store: {e}")
                log.warning("[%s] visual artifact store failed: %s", name, e)

        width, height, img_fmt = (None, None, "")
        if asset.source_kind != "vector_file":
            width, height, img_fmt = image_dimensions(asset.data)
        if asset.metadata.get("width") and not width:
            width = asset.metadata["width"]
        if asset.metadata.get("height") and not height:
            height = asset.metadata["height"]

        record = {
            "source_sha256": source_sha256,
            "asset_sha256": asset_sha,
            "ordinal": ordinal,
            "source_kind": asset.source_kind,
            "source_filename": name,
            "page_number": asset.page_number,
            "locator": asset.locator or asset.filename_hint or "",
            "mime_type": asset.mime_type,
            "width_px": width, "height_px": height,
            "byte_size": len(asset.data),
            "storage_path": storage_path,
            "ocr_status": "skipped", "ocr_text": "", "ocr_blocks": [],
            "ocr_confidence": None, "caption": asset.caption_hint,
            "caption_source": "embedded" if asset.caption_hint else None,
            "embedding_model": embedder.model_name if embedder else None,
            "embedding": None,
            "geometry": {}, "metrics": {},
            "validation_status": "not_run", "validation_report": [],
            "metadata": {**asset.metadata, "image_format": img_fmt},
        }

        if asset.source_kind == "vector_file" and options.geometry:
            is_dxf = asset.mime_type == "application/dxf" or path.suffix.lower() == ".dxf" \
                or asset.locator.lower().endswith(".dxf")
            try:
                if is_dxf:
                    geometry, metrics = parse_dxf_geometry(asset.data)
                else:
                    geometry, metrics = geom.parse_svg_geometry(asset.data)
                report = geom.validate_geometry(geometry, metrics,
                                                "dxf" if is_dxf else "svg")
                record["geometry"] = geometry
                record["metrics"] = metrics
                record["validation_report"] = report
                record["validation_status"] = geom.validation_status(report)
                labels = [l["text"] for l in geometry.get("labels", [])]
                record["ocr_text"] = "\n".join(labels)
                record["ocr_status"] = "done" if labels else "skipped"
                record["metadata"]["ocr_engine"] = "geometry_labels"
                if not record["caption"]:
                    record["caption"] = geometry_summary_text(geometry, metrics)
                    record["caption_source"] = "geometry_summary"
                if record["validation_status"] == "fail":
                    errors.append("geometry validation failed")
            except Exception as e:
                errors.append(f"geometry: {e}")
                record["validation_status"] = "fail"
                record["validation_report"] = [
                    {"check": "geometry_parse", "severity": "error", "message": str(e)}]
                log.warning("[%s] geometry parse failed for %s: %s",
                            name, asset.locator, e)
        elif asset.source_kind != "vector_file":
            ocr = run_ocr(asset.data, options)
            record["ocr_status"] = ocr["status"]
            record["ocr_text"] = ocr["text"]
            record["ocr_blocks"] = ocr["blocks"]
            record["ocr_confidence"] = ocr["confidence"]
            if ocr["engine"]:
                record["metadata"]["ocr_engine"] = ocr["engine"]
            if ocr["status"] == "failed":
                errors.append(f"ocr: {ocr['error']}")
            if embedder is not None:
                vec = embedder.embed(asset.data)
                if vec is not None:
                    record["embedding"] = vec
                else:
                    record["embedding_model"] = None
                    errors.append("vision embedding unavailable")
            if not record["caption"] and options.caption == "ollama":
                try:
                    cap = ollama_caption(asset.data)
                    if cap:
                        record["caption"] = cap[:2000]
                        record["caption_source"] = "vlm"
                except Exception as e:
                    errors.append(f"vlm_caption: {e}")
                    log.warning("[%s] VLM caption failed: %s", name, e)
        else:  # vector_file but geometry disabled
            record["metadata"]["geometry"] = "disabled"

        if errors:
            record["metadata"]["errors"] = errors
        record["has_error"] = bool(errors)
        records.append(record)
    return records


def visual_summary(records: list) -> dict:
    """Aggregate registry-facing visual status from processed records."""
    if not records:
        return {"visual_count": 0, "visual_embedded": False, "ocr_status": "not_run",
                "geometry_status": "not_run", "validation_status": "not_run",
                "has_error": False}
    def _embedded(r):
        return r.get("embedding") is not None or r.get("source_kind") == "vector_file"
    ocr_states = {r.get("ocr_status") for r in records}
    ocr_status = ("done" if "done" in ocr_states
                  else "failed" if "failed" in ocr_states else "skipped")
    has_geometry = any(r.get("geometry") for r in records)
    order = {"fail": 4, "warn": 3, "info": 2, "pass": 1, "not_run": 0}
    worst = max(records, key=lambda r: order.get(r.get("validation_status"), 0))
    return {
        "visual_count": len(records),
        "visual_embedded": all(_embedded(r) for r in records),
        "ocr_status": ocr_status,
        "geometry_status": "done" if has_geometry else "not_run",
        "validation_status": worst.get("validation_status", "not_run"),
        "has_error": any(r.get("has_error") for r in records),
    }


def visual_chunk_text(record: dict):
    """(heading, body) for indexing OCR/caption/geometry as a text chunk."""
    loc = record.get("locator") or record.get("source_kind") or "image"
    if record.get("page_number"):
        loc = f"page {record['page_number']} {loc}".strip()
    lines = []
    if record.get("caption"):
        lines.append(f"Caption ({record.get('caption_source') or 'embedded'}): "
                     f"{record['caption']}")
    if record.get("ocr_text"):
        lines.append("OCR labels/text:\n" + record["ocr_text"][:4000])
    if record.get("geometry"):
        m = record.get("metrics", {})
        lines.append(
            f"Geometry: format={m.get('source_format')} units={m.get('units')} "
            f"primitives={m.get('primitive_count')} "
            f"closed_outlines={m.get('closed_outline_count')} "
            f"total_length={m.get('total_length')} notches={m.get('notch_count')} "
            f"grainlines={m.get('grainline_count')} "
            f"seam_allowances={m.get('seam_allowance_count')} "
            f"sa_widths={m.get('seam_allowance_width_estimates')}")
    issues = [r for r in record.get("validation_report", [])
              if r.get("severity") in ("warn", "error")]
    if issues:
        lines.append("Validation issues: " + "; ".join(
            f"[{r['severity']}] {r['message']}" for r in issues))
    if not lines:
        return None
    return f"Visuals — {loc}", "\n\n".join(lines)
