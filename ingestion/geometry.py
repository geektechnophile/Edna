#!/usr/bin/env python3
"""Vector geometry parsing for SVG/DXF pattern files.

Extracts primitives (lines, polylines, curves, arcs, circles, text,
inserts), computes lengths / angles / bounding boxes / closed-outline
flags, and detects pattern-making features:

  * notches / drill holes   — notch labels or entities on notch-like layers
  * grainlines              — grain labels or long straight primitives
  * seam allowances         — SA-layer outlines and rough offset widths

Stdlib-first. DXF splines are approximated through their control/fit
points; SVG curves are flattened by sampling. An optional ezdxf-based
path can be added later without changing the output shape.
"""
import math
import re
from xml.etree import ElementTree as ET

MAX_POINTS_STORED = 240  # cap per primitive in stored geometry (metrics use full data)


def _r4(x):
    return round(float(x), 4)


def _clean_points(points):
    out = []
    for x, y in points:
        p = (_r4(x), _r4(y))
        if not out or out[-1] != p:
            out.append(p)
    return out


def _length(points, closed=False):
    pts = _clean_points(points)
    total = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
    if closed and len(pts) > 2:
        total += math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1])
    return _r4(total)


def _bbox(points):
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return {"x0": _r4(min(xs)), "y0": _r4(min(ys)),
            "x1": _r4(max(xs)), "y1": _r4(max(ys)),
            "width": _r4(max(xs) - min(xs)), "height": _r4(max(ys) - min(ys))}


def _angle_deg(p, q):
    """Direction of p->q normalized to [0, 180) — grainlines are undirected."""
    a = math.degrees(math.atan2(q[1] - p[1], q[0] - p[0])) % 180.0
    return _r4(a)


def _area(points):
    pts = _clean_points(points)
    if len(pts) < 3:
        return 0.0
    s = 0.0
    for a, b in zip(pts, pts[1:] + pts[:1]):
        s += a[0] * b[1] - b[0] * a[1]
    return _r4(abs(s) / 2.0)


def _primitive(kind, points, closed=False, layer="", label="", props=None):
    pts = _clean_points(points)
    full_length = _length(pts, closed)
    stored = pts
    truncated = False
    if len(pts) > MAX_POINTS_STORED:
        step = math.ceil(len(pts) / MAX_POINTS_STORED)
        stored = pts[::step]
        if stored[-1] != pts[-1]:
            stored.append(pts[-1])
        truncated = True
    prim = {
        "kind": kind,
        "layer": layer or "",
        "label": label or "",
        "closed": bool(closed),
        "points": [[x, y] for x, y in stored],
        "point_count": len(pts),
        "points_truncated": truncated,
        "length": full_length,
        "bbox": _bbox(pts),
        "angles_deg": [_angle_deg(a, b) for a, b in zip(pts, pts[1:])][:20],
        "area": _area(pts) if closed else 0.0,
        "properties": props or {},
    }
    return prim


def _is_notch(layer, label, prim=None):
    hay = f"{layer} {label}".lower()
    if any(k in hay for k in ("notch", "drill")):
        return True
    return bool(prim and prim["length"] > 0 and prim["length"] <= 6
                and ("notch" in hay or "drill" in hay))


def _is_grain(layer, label):
    hay = f"{layer} {label}".lower()
    return "grain" in hay


def _is_seam_allowance(layer, label):
    hay = f"{layer} {label}".lower()
    return ("seam" in hay and "allow" in hay) or "seam_allowance" in hay \
        or "seam allowance" in hay or re.search(r"\bsa\b", hay) is not None


def _finalize(primitives, labels, units, source_format, extra_meta=None):
    closed = [p for p in primitives if p["closed"] and p["point_count"] >= 3]
    notches, grainlines, seam_allowances = [], [], []

    all_pts = [tuple(pt) for p in primitives for pt in p["points"]]
    overall = _bbox(all_pts)
    max_dim = max(overall["width"], overall["height"]) if overall else 0.0

    for p in primitives:
        layer, label = p["layer"], p["label"]
        if _is_notch(layer, label, p):
            pt = p["points"][0] if p["points"] else None
            notches.append({"x": pt[0] if pt else None, "y": pt[1] if pt else None,
                            "layer": layer, "label": label, "kind": p["kind"]})
        if _is_grain(layer, label):
            pts = p["points"]
            angle = _angle_deg(tuple(pts[0]), tuple(pts[-1])) if len(pts) >= 2 else None
            grainlines.append({"angle_deg": angle, "length": p["length"],
                               "layer": layer, "label": label,
                               "points": pts[:2]})
        elif (len(p["points"]) == 2 and max_dim > 0
              and p["length"] >= 0.6 * max_dim and not p["closed"]):
            # Long straight primitive with no label: candidate grainline.
            grainlines.append({"angle_deg": _angle_deg(tuple(p["points"][0]),
                                                       tuple(p["points"][1])),
                               "length": p["length"], "layer": layer,
                               "label": label, "inferred": True,
                               "points": p["points"][:2]})
        if _is_seam_allowance(layer, label):
            seam_allowances.append({"bbox": p["bbox"], "area": p["area"],
                                    "length": p["length"], "layer": layer,
                                    "label": label, "closed": p["closed"]})

    for lab in labels:
        low = lab["text"].lower()
        if "notch" in low or "drill" in low:
            notches.append({"x": lab.get("x"), "y": lab.get("y"),
                            "layer": lab.get("layer", ""), "label": lab["text"],
                            "kind": "text"})
        if "grain" in low:
            grainlines.append({"angle_deg": None, "length": 0.0,
                               "layer": lab.get("layer", ""), "label": lab["text"],
                               "points": [], "x": lab.get("x"), "y": lab.get("y")})

    # Rough seam-allowance width: SA closed outline vs nearest main outline.
    sa_widths = []
    main_closed = [p for p in closed if not _is_seam_allowance(p["layer"], p["label"])]
    for sa in seam_allowances:
        if not sa.get("closed") or not sa.get("bbox"):
            continue
        sb = sa["bbox"]
        for m in main_closed:
            mb = m["bbox"]
            if not mb:
                continue
            contains = (sb["x0"] <= mb["x0"] and sb["y0"] <= mb["y0"]
                        and sb["x1"] >= mb["x1"] and sb["y1"] >= mb["y1"])
            inside = (mb["x0"] <= sb["x0"] and mb["y0"] <= sb["y0"]
                      and mb["x1"] >= sb["x1"] and mb["y1"] >= sb["y1"])
            if contains or inside:
                w = abs(sb["width"] - mb["width"]) / 2.0
                h = abs(sb["height"] - mb["height"]) / 2.0
                est = max(w, h)
                if est > 0:
                    sa_widths.append(_r4(est))
                break

    metrics = {
        "source_format": source_format,
        "units": units,
        "primitive_count": len(primitives),
        "closed_outline_count": len(closed),
        "total_length": _r4(sum(p["length"] for p in primitives)),
        "overall_bbox": overall,
        "label_count": len(labels),
        "notch_count": len(notches),
        "grainline_count": len(grainlines),
        "seam_allowance_count": len(seam_allowances),
        "seam_allowance_width_estimates": sa_widths,
        "layers": sorted({p["layer"] for p in primitives if p["layer"]}),
    }
    geometry = {
        "source_format": source_format,
        "units": units,
        "primitives": primitives,
        "labels": labels,
        "notches": notches,
        "grainlines": grainlines,
        "seam_allowances": seam_allowances,
        "metrics": metrics,
        "extra": extra_meta or {},
    }
    return geometry, metrics


# ── validation rules ─────────────────────────────────────────────────

def validate_geometry(geometry: dict, metrics: dict, source_format: str) -> list:
    report = []

    def add(check, severity, message, evidence=None):
        report.append({"check": check, "severity": severity,
                       "message": message, "evidence": evidence or {}})

    units = (metrics.get("units") or "").lower()
    if source_format == "dxf":
        if units in ("", "unitless/unknown"):
            add("units", "warn", "DXF units missing or unknown; lengths are in drawing units",
                {"units": metrics.get("units")})
        else:
            add("units", "pass", f"DXF units reported: {units}", {"units": units})
    elif source_format == "svg":
        if any(u in units for u in ("mm", "cm", "in")):
            add("units", "pass", f"SVG physical units reported: {units}", {"units": units})
        else:
            add("units", "info", "SVG has no physical units (px/user units); "
                                 "treat measurements as relative, not absolute",
                {"units": metrics.get("units")})

    if metrics.get("primitive_count"):
        if metrics.get("closed_outline_count"):
            add("closed_outline", "pass",
                f"{metrics['closed_outline_count']} closed outline(s) detected",
                {"closed_outline_count": metrics["closed_outline_count"]})
        else:
            add("closed_outline", "warn", "No closed outline detected; "
                                          "pattern pieces should normally be closed")
    if metrics.get("grainline_count"):
        add("grainline", "pass", f"{metrics['grainline_count']} grainline candidate(s)",
            {"grainlines": geometry.get("grainlines", [])[:5]})
    else:
        add("grainline", "info", "No grainline detected from labels/layers/long lines")
    if metrics.get("notch_count"):
        add("notches", "pass", f"{metrics['notch_count']} notch/drill candidate(s)",
            {"notches": geometry.get("notches", [])[:10]})
    else:
        add("notches", "info", "No notch/drill labels or layers detected")
    if metrics.get("seam_allowance_count"):
        add("seam_allowance", "pass",
            f"{metrics['seam_allowance_count']} seam-allowance candidate(s); "
            f"width estimates={metrics.get('seam_allowance_width_estimates')}",
            {"seam_allowances": geometry.get("seam_allowances", [])[:5],
             "width_estimates": metrics.get("seam_allowance_width_estimates")})
    else:
        add("seam_allowance", "info", "No seam-allowance layer/label detected")
    if metrics.get("primitive_count", 0) >= 20 and not metrics.get("label_count"):
        add("labels", "info", "Many primitives but no text labels detected")
    return report


def validation_status(report: list) -> str:
    sev = {r.get("severity") for r in report}
    if "error" in sev:
        return "fail"
    if "warn" in sev:
        return "warn"
    if "info" in sev:
        return "info"
    return "pass" if report else "not_run"


# ── SVG ──────────────────────────────────────────────────────────────

_NUM = re.compile(r"-?\d*\.?\d+(?:e-?\d+)?")
_PATH_TOKEN = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])|(-?\d*\.?\d+(?:e-?\d+)?)")


def _sample_cubic(p0, p1, p2, p3, n=24):
    pts = []
    for i in range(1, n + 1):
        t = i / n
        mt = 1 - t
        x = mt**3 * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t**3 * p3[0]
        y = mt**3 * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t**3 * p3[1]
        pts.append((x, y))
    return pts


def _sample_quad(p0, p1, p2, n=24):
    pts = []
    for i in range(1, n + 1):
        t = i / n
        mt = 1 - t
        x = mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0]
        y = mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1]
        pts.append((x, y))
    return pts


def _parse_path_d(d: str):
    tokens = _PATH_TOKEN.findall(d)
    vals = []
    for cmd, num in tokens:
        vals.append(cmd if cmd else num)
    pts, closed, cur, start = [], False, (0.0, 0.0), (0.0, 0.0)
    cmd = None
    i = 0
    last_cubic_ctrl = None
    last_quad_ctrl = None

    def nums(n):
        nonlocal i
        out = []
        for _ in range(n):
            if i < len(vals) and not re.fullmatch(r"[A-Za-z]", str(vals[i])):
                out.append(float(vals[i]))
                i += 1
            else:
                out.append(0.0)
        return out

    def is_cmd(tok):
        return isinstance(tok, str) and re.fullmatch(r"[A-Za-z]", tok) is not None

    while i < len(vals):
        if is_cmd(vals[i]):
            cmd = vals[i]
            i += 1
            if cmd in ("Z", "z"):
                closed = True
                if pts and pts[-1] != start:
                    pts.append(start)
                cur = start
                continue
        if cmd is None:
            break
        rel = cmd.islower()
        c = cmd.upper()
        if c == "M":
            x, y = nums(2)
            cur = (cur[0] + x, cur[1] + y) if rel else (x, y)
            if not pts:
                start = cur
            pts.append(cur)
            cmd = "l" if rel else "L"  # subsequent pairs are lineto
        elif c == "L":
            x, y = nums(2)
            cur = (cur[0] + x, cur[1] + y) if rel else (x, y)
            pts.append(cur)
        elif c == "H":
            (x,) = nums(1)
            cur = (cur[0] + x, cur[1]) if rel else (x, cur[1])
            pts.append(cur)
        elif c == "V":
            (y,) = nums(1)
            cur = (cur[0], cur[1] + y) if rel else (cur[0], y)
            pts.append(cur)
        elif c == "C":
            x1, y1, x2, y2, x, y = nums(6)
            base = cur if rel else (0.0, 0.0)
            p1 = (base[0] + x1, base[1] + y1)
            p2 = (base[0] + x2, base[1] + y2)
            p3 = (base[0] + x, base[1] + y)
            pts.extend(_sample_cubic(cur, p1, p2, p3))
            last_cubic_ctrl = p2
            cur = p3
        elif c == "S":
            x2, y2, x, y = nums(4)
            base = cur if rel else (0.0, 0.0)
            p1 = (2 * cur[0] - last_cubic_ctrl[0], 2 * cur[1] - last_cubic_ctrl[1]) \
                if last_cubic_ctrl else cur
            p2 = (base[0] + x2, base[1] + y2)
            p3 = (base[0] + x, base[1] + y)
            pts.extend(_sample_cubic(cur, p1, p2, p3))
            last_cubic_ctrl = p2
            cur = p3
        elif c == "Q":
            x1, y1, x, y = nums(4)
            base = cur if rel else (0.0, 0.0)
            p1 = (base[0] + x1, base[1] + y1)
            p2 = (base[0] + x, base[1] + y)
            pts.extend(_sample_quad(cur, p1, p2))
            last_quad_ctrl = p1
            cur = p2
        elif c == "T":
            x, y = nums(2)
            base = cur if rel else (0.0, 0.0)
            p1 = (2 * cur[0] - last_quad_ctrl[0], 2 * cur[1] - last_quad_ctrl[1]) \
                if last_quad_ctrl else cur
            p2 = (base[0] + x, base[1] + y)
            pts.extend(_sample_quad(cur, p1, p2))
            last_quad_ctrl = p1
            cur = p2
        elif c == "A":
            rx, ry, rot, large, sweep, x, y = nums(7)
            p3 = (cur[0] + x, cur[1] + y) if rel else (x, y)
            # Coarse approximation: sample the chord bulge via a quadratic
            # through the midpoint offset perpendicular to the chord. Exact
            # arc length needs center parameterization; svgpathtools (if
            # installed) is used by _parse_svg when available.
            mid = ((cur[0] + p3[0]) / 2, (cur[1] + p3[1]) / 2)
            dx, dy = p3[0] - cur[0], p3[1] - cur[1]
            chord = math.hypot(dx, dy) or 1.0
            h = math.sqrt(max(rx * rx - (chord / 2) ** 2, 0.0))
            sign = 1 if sweep else -1
            ctrl = (mid[0] - sign * h * dy / chord, mid[1] + sign * h * dx / chord)
            pts.extend(_sample_quad(cur, ctrl, p3))
            cur = p3
        else:
            break
    return _clean_points(pts), closed


def _float_attr(el, name, default=0.0):
    try:
        return float(el.get(name, default))
    except (TypeError, ValueError):
        return default


def parse_svg_geometry(data: bytes):
    """Return (geometry, metrics) for SVG bytes."""
    try:
        from svgpathtools import parse_path as _sp_parse  # optional, precise arcs
        have_svgpathtools = True
    except Exception:
        have_svgpathtools = False

    root = ET.fromstring(data)
    units = ""
    for attr in ("width", "height"):
        v = root.get(attr, "")
        m = re.search(r"(mm|cm|in|px)$", v or "")
        if m:
            units = m.group(1)
            break
    if not units:
        units = "user units (px)"

    primitives, labels = [], []

    def text_of(el):
        return "".join(el.itertext()).strip()

    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1].lower()
        layer = el.get("id", "") or el.get("class", "") or el.get("data-layer", "")
        label = el.get("aria-label", "") or el.get("title", "") or ""
        if tag in ("text", "tspan") and text_of(el):
            labels.append({"text": text_of(el),
                           "x": _r4(_float_attr(el, "x")), "y": _r4(_float_attr(el, "y")),
                           "layer": layer})
            continue
        if tag == "path":
            d = el.get("d", "")
            if not d:
                continue
            if have_svgpathtools:
                try:
                    path = _sp_parse(d)
                    pts = [(pt.real, pt.imag) for pt in path]
                    # densify curve segments a little for length accuracy
                    dense = []
                    for a, b in zip(pts, pts[1:]):
                        dense.append(a)
                        for k in range(1, 8):
                            dense.append((a[0] + (b[0] - a[0]) * k / 8,
                                          a[1] + (b[1] - a[1]) * k / 8))
                    if pts:
                        dense.append(pts[-1])
                    primitives.append(_primitive("path", dense, path.isclosed(),
                                                 layer, label, {"d_commands": len(path)}))
                    continue
                except Exception:
                    pass
            pts, closed = _parse_path_d(d)
            if len(pts) >= 2:
                primitives.append(_primitive("path", pts, closed, layer, label))
        elif tag in ("polyline", "polygon"):
            nums = [float(x) for x in _NUM.findall(el.get("points", ""))]
            pts = list(zip(nums[0::2], nums[1::2]))
            if len(pts) >= 2:
                primitives.append(_primitive(tag, pts, tag == "polygon", layer, label))
        elif tag == "line":
            primitives.append(_primitive(
                "line",
                [(_float_attr(el, "x1"), _float_attr(el, "y1")),
                 (_float_attr(el, "x2"), _float_attr(el, "y2"))],
                False, layer, label))
        elif tag == "rect":
            x, y = _float_attr(el, "x"), _float_attr(el, "y")
            w, h = _float_attr(el, "width"), _float_attr(el, "height")
            primitives.append(_primitive(
                "rect", [(x, y), (x + w, y), (x + w, y + h), (x, y + h)],
                True, layer, label))
        elif tag in ("circle", "ellipse"):
            cx, cy = _float_attr(el, "cx"), _float_attr(el, "cy")
            rx = _float_attr(el, "r") or _float_attr(el, "rx")
            ry = _float_attr(el, "ry") or rx
            pts = [(cx + rx * math.cos(2 * math.pi * k / 72),
                    cy + ry * math.sin(2 * math.pi * k / 72)) for k in range(72)]
            primitives.append(_primitive(tag, pts, True, layer, label))

    geometry, metrics = _finalize(primitives, labels, units, "svg",
                                  {"viewBox": root.get("viewBox", ""),
                                   "width": root.get("width", ""),
                                   "height": root.get("height", "")})
    return geometry, metrics
