#!/usr/bin/env python3
"""Fit exact anthropometric dimensions onto a parametric female base (Anny / MPFB 2).

Run in Blender 4.x on a COPY of a generated base avatar (never the XP rig):
  1. In Blender, generate an adult-female base with Anny (Blender 4.0 OK) or
     MPFB 2 (needs Blender 4.2+), in A-pose, ~1.6 m tall, and save it as its
     own .blend (e.g. EdnaBase_Female.blend). Do NOT overwrite the XP rig.
  2. blender --background EdnaBase_Female.blend --python anthropometric_fit.py -- \
        --out EdnaBase_Female_FITTED.blend
  3. Read the verification table (printed + <out>-verification.json), inspect
     the fitted blend visually, then run the normal audit -> bone-mapping ->
     export pipeline on the FITTED blend.

What it does (metric, 1 BU = 1 m):
  * Globally scales mesh + armature so floor-to-crown height == target
    (default 1.524 m) with feet at Z = 0; object scales are left at (1,1,1)
    semantics (transforms are baked into mesh/armature data, notobject scale).
  * Reshapes bust / waist / hip bands by smooth proportional radial scaling
    (cosine falloff in Z, radial falloff so arms/hair are untouched),
    iterated against measured cross-section perimeters until convergence.
  * Verifies with horizontal cross-section slices (per-face plane crossings
    chained into loops): circumference perimeters at bust/waist/hip heights
    plus the overall bounding box in A-pose.

Primary targets are HARD OVERRIDES from the task spec. Secondary values are
standard adult-female anthropometric REFERENCE estimates scaled to a
152.4 cm stature (tagged as such in every output; they are approximations
from stature-ratio tables, NOT citations — verify against ANSUR II /
ISO 7250 before production use). No citations are fabricated.

Plausibility warning (also printed at runtime): waist 50.8 cm with hip
66.04 cm at 152.4 cm stature is an extreme percentile combination (very
small hip for the stature; bust-hip difference 15.4 cm). It is applied as
specified, but check the result visually — band factors far from 1.0 can
crease skin even with smooth falloff.

The input .blend is NEVER saved: output goes only to --out (must differ).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

try:  # pure helpers below stay importable/testable without Blender
    import bpy  # noqa: PLC0415
    from mathutils import Matrix, Vector  # noqa: PLC0415
except ImportError:  # pragma: no cover
    bpy = None  # type: ignore[assignment]

# --- Primary hard targets (task spec) ---------------------------------------
PRIMARY = {  # key -> (label, target_cm)
    "height": ("Height (floor-to-crown)", 152.4),
    "bust": ("Bust circumference", 91.44),
    "waist": ("Waist circumference", 50.8),
    "hip": ("Hip circumference", 66.04),
}
# Band centre heights as fractions of stature (anthropometric reference:
# bust apex ~0.80H, natural waist ~0.617H, fullest hip ~0.52H).
BAND_FRACTIONS = {"bust": 0.80, "waist": 0.617, "hip": 0.52}
BAND_HALF_WIDTHS = {"bust": 0.07, "waist": 0.05, "hip": 0.07}  # metres

# --- Secondary reference values (cm, 152.4 cm adult female) ------------------
# Standard-table approximations scaled by stature ratios; ±~5%. Tagged
# "anthropometric reference" everywhere; verify against ANSUR II / ISO 7250
# before any production use. Never presented as measured or cited values.
SECONDARY_REFERENCE_CM = {
    "shoulder_biacromial_breadth": 33.0,
    "neck_circumference": 32.0,
    "head_height": 20.3,            # 152.4 / 7.5 heads
    "back_length_nape_to_waist": 38.5,
    "inseam": 68.6,
    "outseam": 90.0,                # rough: inseam + rise
    "upper_arm_length": 27.0,       # acromion -> elbow
    "forearm_length": 23.5,         # elbow -> wrist
    "sleeve_length_long": 52.0,     # shoulder -> wrist + cuff allowance
    "wrist_circumference": 14.5,
    "thigh_circumference": 48.0,
    "calf_circumference": 32.0,
    "ankle_circumference": 20.5,
    "foot_length": 23.0,
}


# --- Pure helpers (2D loops, no Blender types) -------------------------------
def chain_loops(segments, eps=1e-4):
    """Chain (p, q) 2D segments into ordered loops by shared endpoints."""
    def key(p):
        return (round(p[0] / eps), round(p[1] / eps))

    pts, adj, edges = {}, {}, []
    for a, b in segments:
        ka, kb = key(a), key(b)
        if ka == kb:
            continue
        pts[ka], pts[kb] = a, b
        ei = len(edges)
        edges.append((ka, kb))
        adj.setdefault(ka, []).append(ei)
        adj.setdefault(kb, []).append(ei)
    used = [False] * len(edges)
    loops = []
    for ei, (ka, kb) in enumerate(edges):
        if used[ei]:
            continue
        used[ei] = True
        loop_keys = [ka, kb]
        cur = kb
        while cur != ka:
            nxt = next((ej for ej in adj.get(cur, []) if not used[ej]), None)
            if nxt is None:
                break
            used[nxt] = True
            a2, b2 = edges[nxt]
            cur = b2 if a2 == cur else a2
            loop_keys.append(cur)
        if len(loop_keys) > 2:
            keys = loop_keys[:-1] if loop_keys[-1] == loop_keys[0] else loop_keys
            loops.append([pts[k] for k in keys])
    return loops


def loop_perimeter(loop):
    if len(loop) < 3:
        return 0.0
    total = 0.0
    for i in range(len(loop)):
        x1, y1 = loop[i]
        x2, y2 = loop[(i + 1) % len(loop)]
        total += math.hypot(x2 - x1, y2 - y1)
    return total


def loop_centroid(loop):
    n = max(1, len(loop))
    return (sum(p[0] for p in loop) / n, sum(p[1] for p in loop) / n)


def band_weight(z, center, half):
    """Smooth cosine bump: 1 at centre, 0 at ±half."""
    d = abs(z - center) / half if half > 0 else 9.9
    return 0.0 if d >= 1.0 else 0.5 + 0.5 * math.cos(math.pi * d)


def smoothstep(a, b, x):
    t = min(1.0, max(0.0, (x - a) / (b - a))) if b > a else 1.0
    return t * t * (3.0 - 2.0 * t)


# --- Blender-side measuring ---------------------------------------------------
def mask_excluded_faces(obj):
    """Polygon indices hidden by the object's MASK modifier (or empty set).

    Blender semantics (approx.): a face is hidden when all its vertices are
    in the mask vertex group (inverted when mod.invert). MPFB uses this to
    hide helper geometry; the base mesh itself is what we reshape/measure.
    """
    mod = next((m for m in obj.modifiers if m.type == 'MASK'), None)
    if mod is None or not mod.vertex_group:
        return set()
    vg = obj.vertex_groups.get(mod.vertex_group)
    if vg is None:
        return set()
    masked = set()
    for v in obj.data.vertices:
        for g in v.groups:
            if g.group == vg.index and g.weight > 0.0:
                masked.add(v.index)
                break
    excluded = set()
    for p in obj.data.polygons:
        inside = sum(1 for i in p.vertices if i in masked)
        hidden = (inside == 0) if mod.invert else (inside == len(p.vertices))
        if hidden:
            excluded.add(p.index)
    return excluded


def evaluated_world_verts(obj, depsgraph=None):
    """Base-mesh vertices/polygons in world space (MASK-filtered faces).

    Deliberately NOT the depsgraph evaluated copy: in background mode the
    COW evaluated mesh did not reflect direct vertex edits made by
    global_scale_to_height/reshape_band (measurements stayed frozen at the
    pre-fit values). At rest pose the Armature modifier is the identity, so
    base mesh (what we edit) is the correct thing to measure.
    """
    me = obj.data
    mw = obj.matrix_world
    verts = [mw @ v.co for v in me.vertices]
    excluded = mask_excluded_faces(obj)
    polys = [[verts[i] for i in p.vertices] for p in me.polygons if p.index not in excluded]
    return verts, polys


def slice_loops(obj, depsgraph, z):
    """Horizontal cross-section loops (2D XY, world space) at height z."""
    verts, polys = evaluated_world_verts(obj, depsgraph)
    segments = []
    for pts in polys:
        crossings = []
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            if (a.z - z) * (b.z - z) < 0:
                t = (z - a.z) / (b.z - a.z)
                crossings.append((a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t))
        for i in range(0, len(crossings) - 1, 2):
            segments.append((crossings[i], crossings[i + 1]))
    axis = axis_at(verts, z)
    return chain_loops(segments), axis, verts


def axis_at(verts, z, tol=0.04):
    xs = sorted(v.x for v in verts if abs(v.z - z) < tol)
    ys = sorted(v.y for v in verts if abs(v.z - z) < tol)
    if not xs:
        xs = sorted(v.x for v in verts)
        ys = sorted(v.y for v in verts)
    return (xs[len(xs) // 2], ys[len(ys) // 2])


def angular_torso_perimeter(loop, axis, bins=72):
    """Perimeter of the min-radius-per-angle reconstruction of a loop.

    At bust height in A-pose the plane section merges torso + arm roots
    into one loop whose raw perimeter is inflated by the arm excursions.
    Taking the smallest radius in each angular bin around the body axis
    reconstructs the torso outline (arm excursions lie farther out).
    """
    per_bin = {}
    for (x, y) in loop:
        dx, dy = x - axis[0], y - axis[1]
        r = math.hypot(dx, dy)
        if r <= 1e-9:
            continue
        b = int(((math.atan2(dy, dx) + math.pi) / (2 * math.pi)) * bins) % bins
        if b not in per_bin or r < per_bin[b][0]:
            per_bin[b] = (r, (x, y))
    pts = [per_bin[b][1] for b in sorted(per_bin)]
    if len(pts) < 8:
        return loop_perimeter(loop)
    return loop_perimeter(pts)


def torso_perimeter(loop, axis):
    """True loop perimeter, unless the loop bulges past torso radius
    (merged arm roots), in which case the angular reconstruction."""
    max_r = max((math.hypot(x - axis[0], y - axis[1]) for x, y in loop), default=0.0)
    if max_r <= 0.30:
        return loop_perimeter(loop)
    return angular_torso_perimeter(loop, axis)


def torso_loop(loops, axis, max_dist=0.25):
    """Largest-perimeter loop whose centroid is near the body axis (drops arm loops)."""
    best = None
    for loop in loops:
        c = loop_centroid(loop)
        if math.hypot(c[0] - axis[0], c[1] - axis[1]) > max_dist:
            continue
        p = torso_perimeter(loop, axis)
        if best is None or p > best[0]:
            best = (p, loop, c)
    return best  # (perimeter_m, loop, centroid) or None


def circumference_at(obj, depsgraph, z):
    loops, axis, _ = slice_loops(obj, depsgraph, z)
    hit = torso_loop(loops, axis)
    return hit  # None or (perimeter_m, loop, centroid)


def limb_circumference_at(obj, depsgraph, z, target_xy):
    loops, _, _ = slice_loops(obj, depsgraph, z)
    best = None
    for loop in loops:
        c = loop_centroid(loop)
        d = math.hypot(c[0] - target_xy[0], c[1] - target_xy[1])
        if best is None or d < best[0]:
            best = (d, loop_perimeter(loop))
    return best[1] if best and best[0] < 0.15 else None


def bbox_world(obj, depsgraph):
    verts, _ = evaluated_world_verts(obj, depsgraph)
    mins = [min(v[i] for v in verts) for i in range(3)]
    maxs = [max(v[i] for v in verts) for i in range(3)]
    return mins, maxs, [maxs[i] - mins[i] for i in range(3)]  # X width, Y depth, Z height


def bone_world_head(arm, name):
    b = arm.data.bones.get(name)
    if b is None:
        return None
    return arm.matrix_world @ b.head_local


def find_bone(arm, substrings):
    low = {b.name.lower(): b.name for b in arm.data.bones}
    for sub in substrings:
        for name_low, name in low.items():
            if all(s in name_low for s in sub):
                return name
    return None


def joint_distance(arm, a, b):
    pa, pb = bone_world_head(arm, a), bone_world_head(arm, b)
    return None if pa is None or pb is None else (pa - pb).length


# --- Blender-side reshaping ---------------------------------------------------
def global_scale_to_height(obj, arm, target_h, depsgraph):
    mins, _, spans = bbox_world(obj, depsgraph)
    h = spans[2]
    if h <= 0:
        raise RuntimeError("degenerate mesh height")
    s = target_h / h
    m = Matrix.Translation((0, 0, -mins[2] * s)) @ Matrix.Diagonal((s, s, s, 1.0))
    # Mesh vertices (world-space transform, written back in local space).
    mw = obj.matrix_world
    inv = mw.inverted()
    for v in obj.data.vertices:
        v.co = inv @ (m @ (mw @ v.co))
    obj.data.update()
    # Armature bones (snapshot first: heads/tails move together).
    if arm is not None:
        amw = arm.matrix_world
        ainv = amw.inverted()
        snapshot = {b.name: (b.head_local.copy(), b.tail_local.copy()) for b in arm.data.bones}
        bpy.context.view_layer.objects.active = arm
        arm.select_set(True)
        bpy.ops.object.mode_set(mode='EDIT')
        try:
            for name, (head, tail) in snapshot.items():
                eb = arm.data.edit_bones[name]
                eb.head = ainv @ (m @ (amw @ head))
                eb.tail = ainv @ (m @ (amw @ tail))
        finally:
            bpy.ops.object.mode_set(mode='OBJECT')
            arm.select_set(False)
    bpy.context.view_layer.update()
    print(f"[fit] global scale x{s:.4f} -> height {target_h:.4f} m, feet at Z=0")
    return s


def reshape_band(obj, depsgraph, zc, half, target_c_m):
    """One proportional-circumference iteration at one band. Returns (current_m, factor)."""
    hit = circumference_at(obj, depsgraph, zc)
    if hit is None:
        print(f"[fit] WARNING no torso loop at z={zc:.3f} m — band skipped")
        return None, None
    cur, _loop, (cx, cy) = hit
    if cur <= 0:
        return None, None
    f = target_c_m / cur
    radius = cur / (2 * math.pi)
    mw = obj.matrix_world
    inv = mw.inverted()
    moved = 0
    for v in obj.data.vertices:
        w = mw @ v.co
        bw = band_weight(w.z, zc, half)
        if bw <= 0:
            continue
        dx, dy = w.x - cx, w.y - cy
        r = math.hypot(dx, dy)
        rw = 1.0 - smoothstep(1.35 * radius, 1.9 * radius, r)  # leave arms/hair alone
        if rw <= 0:
            continue
        k = 1.0 + (f - 1.0) * bw * rw
        if abs(k - 1.0) < 1e-6:
            continue
        v.co = inv @ Vector((cx + dx * k, cy + dy * k, w.z))
        moved += 1
    obj.data.update()
    print(f"[fit] band z={zc:.3f}: circumference {cur * 100:.2f} cm -> target {target_c_m * 100:.2f} cm "
          f"(factor {f:.3f}, {moved} verts moved)")
    if abs(f - 1.0) > 0.35:
        print(f"[fit] WARNING band factor {f:.2f} is extreme — expect visible distortion despite smooth falloff")
    return cur, f


# --- Verification -------------------------------------------------------------
def status_for(delta_cm):
    d = abs(delta_cm)
    return "PASS" if d <= 1.0 else ("MARGINAL" if d <= 2.0 else "FAIL")


def build_report(obj, arm, depsgraph, targets_cm):
    H = targets_cm["height"] / 100.0
    mins, maxs, spans = bbox_world(obj, depsgraph)
    width_x, depth_y, height_z = spans
    rows = []

    def add(metric, target_cm, actual_cm, tag="primary"):
        if actual_cm is None:
            rows.append({"metric": metric, "tag": tag, "target_cm": target_cm,
                         "actual_cm": None, "delta_cm": None, "status": "REFERENCE ONLY"})
            return
        delta = actual_cm - target_cm
        rows.append({"metric": metric, "tag": tag, "target_cm": round(target_cm, 2),
                     "actual_cm": round(actual_cm, 2), "delta_cm": round(delta, 2),
                     "status": status_for(delta) if tag == "primary" else "REFERENCE"})

    rows.append({"metric": "Bounding box W x D x H (m)", "tag": "info",
                 "value": [round(width_x, 4), round(depth_y, 4), round(height_z, 4)],
                 "note": "X=side-to-side width, Y=front-to-back depth, Z=floor-to-crown (A-pose)"})
    add("Height (floor-to-crown)", targets_cm["height"], height_z * 100)
    for key in ("bust", "waist", "hip"):
        z = BAND_FRACTIONS[key] * H
        hit = circumference_at(obj, depsgraph, z)
        add(PRIMARY[key][0], targets_cm[key], hit[0] * 100 if hit else None)
    # Secondary: measured where a loop/bone chain is identifiable, else reference-only.
    neck_hit = circumference_at(obj, depsgraph, 0.90 * H)
    add("Neck circumference (ref)", SECONDARY_REFERENCE_CM["neck_circumference"],
        neck_hit[0] * 100 if neck_hit else None, tag="secondary")
    if arm is not None:
        def jd(a_subs, b_subs):
            a, b = find_bone(arm, a_subs), find_bone(arm, b_subs)
            return joint_distance(arm, a, b) * 100 if a and b else None

        def jd_valid(a_subs, b_subs, lo_cm, hi_cm):
            """Distance only if in a plausible range — a wrong bone pair
            (e.g. clavicle heads ~4 cm apart) must read REFERENCE ONLY,
            never a fabricated-looking number."""
            v = jd(a_subs, b_subs)
            return v if (v is not None and lo_cm <= v <= hi_cm) else None

        # Biacromial ≈ distance between upper-arm (shoulder joint) heads.
        add("Shoulder width, biacromial (ref)", SECONDARY_REFERENCE_CM["shoulder_biacromial_breadth"],
            jd_valid([["upperarm", "l"]], [["upperarm", "r"]], 20, 45)
            or jd_valid([["acromion", "l"]], [["acromion", "r"]], 20, 45),
            tag="secondary")
        add("Upper arm length (ref)", SECONDARY_REFERENCE_CM["upper_arm_length"],
            jd_valid([["upperarm", "l"]], [["forearm", "l"]], 18, 38)
            or jd_valid([["upper_arm", "l"]], [["forearm", "l"]], 18, 38), tag="secondary")
        add("Forearm length (ref)", SECONDARY_REFERENCE_CM["forearm_length"],
            jd_valid([["forearm", "l"]], [["wrist", "l"]], 15, 35), tag="secondary")
        thigh = jd_valid([["thigh", "l"]], [["shin", "l"]], 30, 55)
        shin = (jd_valid([["shin", "l"]], [["ankle", "l"]], 25, 50)
                or jd_valid([["shin", "l"]], [["foot", "l"]], 25, 50))
        if thigh and shin and 55 <= thigh + shin <= 85:
            add("Inseam, joint-chain approx (ref)", SECONDARY_REFERENCE_CM["inseam"],
                thigh + shin, tag="secondary")
        else:
            add("Inseam, joint-chain approx (ref)", SECONDARY_REFERENCE_CM["inseam"], None, tag="secondary")
    for key, label in [("head_height", "Head height (ref)"), ("back_length_nape_to_waist", "Back length, nape->waist (ref)"),
                       ("outseam", "Outseam (ref)"), ("sleeve_length_long", "Sleeve length, long (ref)"),
                       ("wrist_circumference", "Wrist circumference (ref)"), ("thigh_circumference", "Thigh circumference (ref)"),
                       ("calf_circumference", "Calf circumference (ref)"), ("ankle_circumference", "Ankle circumference (ref)"),
                       ("foot_length", "Foot length (ref)")]:
        add(label, SECONDARY_REFERENCE_CM[key], None, tag="secondary")
    return {"bbox_m": {"width_x": round(width_x, 4), "depth_y": round(depth_y, 4), "height_z": round(height_z, 4)},
            "rows": rows}


def print_table(report):
    print("\n[fit] === VERIFICATION TABLE ===")
    print(f"{'Metric':52s} {'Target(in)':>10s} {'Target(cm)':>10s} {'Actual(cm)':>11s} {'Delta(cm)':>9s}  Status")
    for r in report["rows"]:
        if r["tag"] == "info":
            print(f"{r['metric']:52s} W x D x H = {r['value'][0]:.4f} x {r['value'][1]:.4f} x {r['value'][2]:.4f} m")
            continue
        t_cm = r["target_cm"]
        t_in = (t_cm / 2.54) if t_cm else None
        a = f"{r['actual_cm']:.2f}" if r["actual_cm"] is not None else "—"
        d = f"{r['delta_cm']:+.2f}" if r["delta_cm"] is not None else "—"
        print(f"{r['metric']:52s} {(f'{t_in:.2f}' if t_in else '—'):>10s} {t_cm:>10.2f} {a:>11s} {d:>9s}  {r['status']}")
    print("[fit] secondary rows are anthropometric REFERENCE estimates (stature-scaled), not citations.")


# --- Main ---------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("blend", nargs="?", default=None, help="path to a COPY of the generated base .blend")
    ap.add_argument("--target", default=None, help="mesh object name (default: active mesh / first mesh with an Armature modifier)")
    ap.add_argument("--armature", default=None, help="armature object name (default: target's Armature modifier / parent)")
    ap.add_argument("--out", required=True, help="output .blend (must differ from input — originals are never overwritten)")
    ap.add_argument("--json-out", default=None, help="verification JSON path (default: <out stem>-verification.json)")
    ap.add_argument("--height-cm", type=float, default=PRIMARY["height"][1])
    ap.add_argument("--bust-cm", type=float, default=PRIMARY["bust"][1])
    ap.add_argument("--waist-cm", type=float, default=PRIMARY["waist"][1])
    ap.add_argument("--hip-cm", type=float, default=PRIMARY["hip"][1])
    ap.add_argument("--iterations", type=int, default=3)
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    args = ap.parse_args(argv)

    if bpy is None:
        print("error: bpy not available. Run inside Blender 4.x with Anny/MPFB 2 available on a base copy.", file=sys.stderr)
        return 2
    if args.blend:
        bpy.ops.wm.open_mainfile(filepath=str(Path(args.blend).expanduser().resolve()))

    out_path = Path(args.out).expanduser().resolve()
    in_path = Path(bpy.data.filepath).resolve() if bpy.data.filepath else None
    if in_path is not None and out_path == in_path:
        print(f"error: --out must differ from the input blend ({in_path}). Work on a copy; originals are never overwritten.", file=sys.stderr)
        return 3

    # Metric units, 1 BU = 1 m (on the loaded copy only; saved to --out).
    us = bpy.context.scene.unit_settings
    us.system = 'METRIC'
    us.scale_length = 1.0

    obj = bpy.data.objects.get(args.target) if args.target else None
    if obj is None:
        active = bpy.context.view_layer.objects.active
        if active is not None and active.type == 'MESH':
            obj = active
    if obj is None:
        obj = next((o for o in bpy.data.objects if o.type == 'MESH' and any(m.type == 'ARMATURE' for m in o.modifiers)), None)
    if obj is None:
        print("error: no target mesh found (pass --target <object name>).", file=sys.stderr)
        return 3
    arm = bpy.data.objects.get(args.armature) if args.armature else None
    if arm is None:
        arm = next((m.object for m in obj.modifiers if m.type == 'ARMATURE' and m.object), None) or (
            obj.parent if obj.parent and obj.parent.type == 'ARMATURE' else None)
    print(f"[fit] target={obj.name!r} armature={arm.name if arm else None!r} unit_scale={us.scale_length}")
    if any(m.type != 'ARMATURE' for m in obj.modifiers):
        print(f"[fit] NOTE target has non-Armature modifiers {[m.type for m in obj.modifiers]}: "
              "measurements read the base mesh directly (rest pose; MASK-filtered faces excluded), "
              "which is exactly the data being reshaped.")

    # Plausibility flags on the primary spec itself.
    H = args.height_cm
    whr = args.waist_cm / args.hip_cm if args.hip_cm else 0
    print(f"[fit] spec: H={H:.1f} cm bust={args.bust_cm:.2f} waist={args.waist_cm:.2f} hip={args.hip_cm:.2f} cm; waist/hip={whr:.2f}")
    if args.waist_cm < 55 or abs(args.bust_cm - args.hip_cm) > 12:
        print("[fit] WARNING plausibility: waist/hip/bust combination is an extreme percentile for this stature — "
              "applied as specified, but inspect the result visually for distortion.")

    depsgraph = bpy.context.evaluated_depsgraph_get()
    mins, _, spans = bbox_world(obj, depsgraph)
    print(f"[fit] before: bbox W x D x H = {spans[0]:.3f} x {spans[1]:.3f} x {spans[2]:.3f} m (min z {mins[2]:.3f}) — generate the base in A-pose for meaningful slices")

    global_scale_to_height(obj, arm, H / 100.0, depsgraph)
    targets = {"height": args.height_cm, "bust": args.bust_cm, "waist": args.waist_cm, "hip": args.hip_cm}
    for it in range(max(1, args.iterations)):
        print(f"[fit] reshape iteration {it + 1}")
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for key in ("bust", "waist", "hip"):
            reshape_band(obj, depsgraph, BAND_FRACTIONS[key] * H / 100.0,
                         BAND_HALF_WIDTHS[key], targets[key] / 100.0)
            bpy.context.view_layer.update()
            depsgraph = bpy.context.evaluated_depsgraph_get()

    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    report = build_report(obj, arm, depsgraph, targets)
    print_table(report)

    json_out = Path(args.json_out).expanduser().resolve() if args.json_out else out_path.with_name(out_path.stem + "-verification.json")
    payload = {"targets_cm": targets, "secondary_reference_cm": SECONDARY_REFERENCE_CM,
               "secondary_reference_note": "Standard adult-female anthropometric reference estimates scaled to 152.4 cm stature (~±5%); NOT citations. Verify against ANSUR II / ISO 7250 before production use.",
               "report": report}
    json_out.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"[fit] verification JSON -> {json_out}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_path))
    print(f"[fit] saved fitted copy -> {out_path}")
    if in_path is not None:
        print(f"[fit] input blend {in_path} was NOT modified.")
    fails = [r for r in report["rows"] if r.get("status") == "FAIL"]
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
