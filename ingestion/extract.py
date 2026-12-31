#!/usr/bin/env python3
"""Structured garment-knowledge extraction from extracted document text.

Heuristic, dependency-free extractors for the fact kinds the corpus
needs — pattern geometry, measurement ratios, ease formulas, stitch
pairs, fabric specifications, construction notes — plus language
detection (en/te, matching the bilingual corpus) and category guessing
against the existing garment_knowledge_documents categories.
"""
import re
from dataclasses import dataclass, field

from parsers import ExtractedDoc

# Sentence-ish splitter that keeps short fragments intact.
_SENT = re.compile(r"(?<=[.!?])\s+|\n+")

CATEGORIES = {
    "design": ["design brief", "concept", "silhouette", "mood board", "trend", "collection"],
    "technical": ["tech pack", "specification", "bom", "bill of materials",
                  "measurement chart", "points of measure", "POM"],
    "materials": ["fabric", "gsm", "composition", "weave", "yarn", "lining",
                  "interfacing", "button", "zipper", "trim"],
    "pattern": ["pattern", "grading", "dart", "notch", "grain line",
                "seam allowance", "block", "ease", "armhole", "collar stand"],
    "sampling": ["sample", "prototype", "fit session", "toile", "mock-up", "mockup"],
    "production": ["production", "cutting", "lay plan", "marker", "spreading",
                   "sewing line", "workflow"],
    "quality": ["quality", "AQL", "inspection", "defect", "testing",
                "shrinkage", "colour fastness", "color fastness", "tolerance"],
    "costing": ["cost", "price", "FOB", "CMT", "margin", "quotation"],
    "persona": ["solution architect", "enterprise", "stakeholder"],
}

_FACT_PATTERNS = [
    ("ease_formula", re.compile(
        r"[^.!?\n]*\bease\b[^.!?\n]*?(?:cm|mm|inch|in\b|\"|%|=|\+)[^.!?\n]*", re.I)),
    ("measurement_ratio", re.compile(
        r"[^.!?\n]*\d+\s*[:/]\s*\d+[^.!?\n]*", re.I)),
    ("measurement_spec", re.compile(
        r"[^.!?\n]*\b(?:bust|chest|waist|hip|neck|shoulder|armhole|sleeve|"
        r"length|width|circumference)\b[^.!?\n]*?(?:cm|mm|inch|in\b|\")[^.!?\n]*", re.I)),
    ("pattern_geometry", re.compile(
        r"[^.!?\n]*\b(?:notch|grain ?line|dart|seam allowance|curve|balance mark|"
        r"drill hole|centre line|center line|fold line)\b[^.!?\n]*", re.I)),
    ("stitch_pair", re.compile(
        r"[^.!?\n]*\b(?:lockstitch|chainstitch|overlock|flatlock|coverstitch|"
        r"bartack|backstitch|stitch type|stitches per inch|SPI|stitch density)\b[^.!?\n]*", re.I)),
    ("fabric_spec", re.compile(
        r"[^.!?\n]*\b(?:GSM|g/m|composition|% cotton|% polyester|% wool|% viscose|"
        r"weave|knit|width of fabric|fabric width)\b[^.!?\n]*", re.I)),
    ("construction_note", re.compile(
        r"[^.!?\n]*\b(?:hem|facing|interfacing|buttonhole|placket|yoke|cuff|"
        r"waistband|lining|zipper|seam finish|topstitch)\b[^.!?\n]*", re.I)),
]


@dataclass
class GarmentExtract:
    title: str
    language: str            # 'en' | 'te'
    category: str
    facts: list = field(default_factory=list)   # [{kind, text}]
    sections: list = field(default_factory=list)
    text: str = ""
    source_meta: dict = field(default_factory=dict)


def detect_language(text: str) -> str:
    telugu = sum(1 for ch in text if "\u0c00" <= ch <= "\u0c7f")
    letters = sum(1 for ch in text if ch.isalpha())
    return "te" if letters and telugu / max(letters, 1) > 0.3 else "en"


def guess_category(text: str, fallback: str = "technical") -> str:
    low = text.lower()
    scores = {cat: sum(low.count(kw.lower()) for kw in kws)
              for cat, kws in CATEGORIES.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else fallback


def extract_facts(text: str, cap_per_kind: int = 25) -> list:
    facts, seen = [], set()
    sentences = [s.strip(" \t\r") for s in _SENT.split(text) if s.strip()]
    counts = {}
    for kind, rx in _FACT_PATTERNS:
        counts[kind] = 0
        for sent in sentences:
            if counts[kind] >= cap_per_kind:
                break
            if rx.search(sent):
                key = (kind, sent[:160])
                if key not in seen and 12 <= len(sent) <= 400:
                    seen.add(key)
                    facts.append({"kind": kind, "text": sent})
                    counts[kind] += 1
    return facts


def facts_section(facts: list) -> str:
    lines = ["Structured garment-knowledge facts extracted from this source:"]
    current = None
    for f in facts:
        if f["kind"] != current:
            current = f["kind"]
            lines.append(f"\n[{current}]")
        lines.append(f"- {f['text']}")
    return "\n".join(lines)


def extract(doc: ExtractedDoc, filename: str = "") -> GarmentExtract:
    lang = detect_language(doc.text)
    category = guess_category(doc.text)
    facts = extract_facts(doc.text)
    sections = list(doc.sections)
    if facts:
        sections.insert(0, ("Structured facts", facts_section(facts)))
    return GarmentExtract(
        title=doc.title or filename,
        language=lang,
        category=category,
        facts=facts,
        sections=sections,
        text=doc.text,
        source_meta=dict(doc.meta or {}),
    )


def validate(ext: GarmentExtract, min_chars: int = 40) -> list:
    """Return a list of validation problems (empty = valid)."""
    problems = []
    if len(ext.text.strip()) < min_chars:
        problems.append(f"extracted text too short ({len(ext.text.strip())} chars < {min_chars})")
    if not ext.sections:
        problems.append("no sections produced")
    if not ext.facts:
        problems.append("no structured garment facts found "
                        "(pattern/ease/stitch/fabric/construction/measurement)")
    return problems
