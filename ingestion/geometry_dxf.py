#!/usr/bin/env python3
"""DXF vector geometry parsing (stdlib group-code parser).

Extracts LINE / LWPOLYLINE / POLYLINE / SPLINE / ARC / CIRCLE / TEXT /
MTEXT / INSERT / DIMENSION entities from the ENTITIES section, computes
lengths, angles, bounding boxes and closed-outline flags, and reuses the
pattern-feature detection in geometry.py. Splines are approximated with
their fit/control points (labelled approximate in properties).
"""
import math

from geometry import _finalize, _primitive, _r4


def _pairs(text):
    lines = text.splitlines()
    out = []
    for i in range(0, len(lines) - 1, 2):
        out.append((lines[i].strip(), lines[i + 1].strip()))
    return out


def _entities(pairs):
    """Group code/value pairs into entities starting at code 0."""
    entities = []
    current = None
    section = ""
    for code, val in pairs:
        if code == "0" and val == "SECTION":
            current = None
            continue
        if code == "2" and current is None:
            section = val
            continue
        if code == "0":
            current = {"type": val, "section": section, "groups": []}
            entities.append(current)
            continue
        if current is not None:
            current["groups"].append((code, val))
    return entities


def _first(groups, code, default=None):
    for c, v in groups:
        if c == code:
            return v
    return default


def _float(groups, code, default=0.0):
    v = _first(groups, code)
    try:
        return float(v) if v is not None else default
    except ValueError:
        return default


def _points_seq(groups, xcode="10", ycode="20"):
    pts = []
    pending_x = None
    for c, v in groups:
        if c == xcode:
            pending_x = v
        elif c == ycode and pending_x is not None:
            try:
                pts.append((float(pending_x), float(v)))
            except ValueError:
                pass
            pending_x = None
    return pts


def _sample_arc(cx, cy, r, start_deg, end_deg, n=36):
    start = math.radians(start_deg)
    end = math.radians(end_deg)
    while end < start:
        end += 2 * math.pi
    return [(cx + r * math.cos(start + (end - start) * k / n),
             cy + r * math.sin(start + (end - start) * k / n)) for k in range(n + 1)]


def parse_dxf_geometry(data: bytes):
    """Return (geometry, metrics) for DXF bytes."""
    text = data.decode("utf-8", errors="replace")
    pairs = _pairs(text)

    units_code = ""
    for idx, (code, val) in enumerate(pairs):
        if code == "9" and val == "$INSUNITS" and idx + 1 < len(pairs):
            units_code = pairs[idx + 1][1]
            break
    units = {"1": "in", "2": "ft", "4": "mm", "5": "cm", "6": "m"}.get(
        units_code, "unitless/unknown")

    primitives, labels = [], []
    pending_polyline = None  # POLYLINE awaiting VERTEX entities

    for ent in _entities(pairs):
        if ent["section"] not in ("ENTITIES", "BLOCKS"):
            continue
        etype = ent["type"]
        groups = ent["groups"]
        layer = _first(groups, "8", "") or ""
        if etype in ("ENDSEC", "SEQEND"):
            pending_polyline = None
            continue
        if etype == "LINE":
            pts = [(_float(groups, "10"), _float(groups, "20")),
                   (_float(groups, "11"), _float(groups, "21"))]
            primitives.append(_primitive("line", pts, False, layer))
        elif etype == "LWPOLYLINE":
            pts = _points_seq(groups)
            closed = bool(int(_float(groups, "70", 0)) & 1)
            if len(pts) >= 2:
                primitives.append(_primitive("lwpolyline", pts, closed, layer))
        elif etype == "POLYLINE":
            pending_polyline = {"layer": layer, "points": [],
                                "closed": bool(int(_float(groups, "70", 0)) & 1)}
        elif etype == "VERTEX" and pending_polyline is not None:
            pending_polyline["points"].append(
                (_float(groups, "10"), _float(groups, "20")))
        elif etype == "SPLINE":
            fit = _points_seq(groups, "11", "21")
            ctrl = _points_seq(groups, "10", "20")
            pts = fit or ctrl
            if len(pts) >= 2:
                primitives.append(_primitive(
                    "spline", pts, bool(int(_float(groups, "70", 0)) & 1), layer,
                    props={"approximate": "fit/control points" if fit else "control points",
                           "control_point_count": len(ctrl),
                           "fit_point_count": len(fit)}))
        elif etype == "ARC":
            pts = _sample_arc(_float(groups, "10"), _float(groups, "20"),
                              _float(groups, "40"),
                              _float(groups, "50"), _float(groups, "51"))
            primitives.append(_primitive("arc", pts, False, layer))
        elif etype == "CIRCLE":
            cx, cy, r = _float(groups, "10"), _float(groups, "20"), _float(groups, "40")
            pts = [(cx + r * math.cos(2 * math.pi * k / 72),
                    cy + r * math.sin(2 * math.pi * k / 72)) for k in range(72)]
            primitives.append(_primitive("circle", pts, True, layer))
        elif etype in ("TEXT", "MTEXT"):
            txt = ((_first(groups, "3", "") or "") + (_first(groups, "1", "") or "")).strip()
            x, y = _float(groups, "10"), _float(groups, "20")
            if txt:
                labels.append({"text": txt, "x": _r4(x), "y": _r4(y), "layer": layer})
                primitives.append(_primitive(
                    "text", [(x, y)], False, layer, label=txt))
        elif etype == "INSERT":
            block = _first(groups, "2", "") or ""
            primitives.append(_primitive(
                "insert", [(_float(groups, "10"), _float(groups, "20"))],
                False, layer, label=block, props={"block": block}))
        elif etype == "DIMENSION":
            txt = _first(groups, "1", "") or ""
            meas = _first(groups, "42", "")
            pts = [(_float(groups, "10"), _float(groups, "20")),
                   (_float(groups, "13"), _float(groups, "23"))]
            if len(pts) == 2 and pts[0] != pts[1]:
                primitives.append(_primitive(
                    "dimension", pts, False, layer, label=txt,
                    props={"measurement": meas}))
            if txt:
                labels.append({"text": txt, "x": _r4(pts[0][0]), "y": _r4(pts[0][1]),
                               "layer": layer})
        if etype == "SEQEND" and pending_polyline is not None:
            pending_polyline = None

    # Flush a trailing POLYLINE with no SEQEND (defensive).
    if pending_polyline and len(pending_polyline["points"]) >= 2:
        primitives.append(_primitive("polyline", pending_polyline["points"],
                                     pending_polyline["closed"],
                                     pending_polyline["layer"]))

    geometry, metrics = _finalize(primitives, labels, units, "dxf",
                                  {"insunits_code": units_code})
    return geometry, metrics
